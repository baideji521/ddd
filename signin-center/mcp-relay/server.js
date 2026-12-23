#!/usr/bin/env node
// 签到中继 MCP · stdio 服务 v2.6.0（2026-12-22 真长连接+一号一连接+实时控制，Ha 11:30整套重写对齐）
// 38 工具：接单三件套/派单查单/停手闸门/本机手脚/兼容旧工具。
// 任务链：派单方→本MCP（一号一常驻TCP连接注册broker 127.0.0.1:17878，独立心跳/缓冲，broker立刻推送）→接单智能体wait_task从本地缓冲取单。浏览器链另走 ai-browser-helper→常驻桥17698→扩展。
import { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js';
import { z } from 'zod';
import * as relay from './relay.js';
import * as ai from './ai-tools.js';
import { checkAgent, stoppedError, stopAgent, suspendAgent, stopStatus } from './stopgate.mjs';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
const HERE = path.dirname(fileURLToPath(import.meta.url));

const log = (...a) => process.stderr.write('[mcp-relay] ' + a.join(' ') + '\n');
const text = (obj) => ({ content: [{ type: 'text', text: JSON.stringify(obj, null, 2) }] });

const INSTRUCTIONS = ["签到中继 MCP（signin-hub-mcp-relay）服务器指令 v2.6.0 · 真长连接+一号一连接+实时控制 · 2026-12-22 整套重写对齐（Ha定）", "", "【一、这是什么 / 两条链别混】", "这是智能体接单干活的任务中转站，不是闲聊工具。任务链：派单方 → 本MCP → broker(127.0.0.1:17878) → 接单智能体。一号一长连接：签到中继MCP进程内每号一条常驻TCP连接注册到broker(127.0.0.1:17878)，独立10秒心跳、独立任务缓冲、断线自动重连，互不影响不串；同号新连接踢旧，旧连接收kicked/STOPPED立刻停手、不许重新wait抢编号，任务只投最新那个。wait_task从本地缓冲取单，单次最多挂40秒干净返回status=waiting，不是错误不是完成，连接本身不断，不汇报不找事，原样再调wait_task(assistant_id=自己的id, timeout_ms=86400000)从缓冲领单。任务/控制单由broker立刻推送进缓冲，不等下一次wait。", "浏览器链不变：智能体→ai-browser-helper MCP(只做客户端)→常驻桥17698→AI好帮手扩展→浏览器，页面操作按snapshot ref用好帮手内置鼠标/键盘，禁desktop/windows-control点网页；桌面只许窗口置前+截图留证。没回执不报完成。任务中转管派单接单，浏览器桥管页面操作，两者别混。", "工具共38个：接单三件套、派单查单、本机手脚、停手闸门、兼容旧工具。资源5份、提示4个，开工前读对应资源。", "", "【二、编号触发（Ha只发编号就接单）】", "编号触发一号~十号=a01~a10：新窗口只发「一号~十号」（也认1号~10号、「X 号」带空格、「你是一号」「打开MCP」「打开那个MCP」，没喊号用默认a01）即认领对应编号，不反问、不寒暄、不解释；先tool_search搜wait_task用真实工具名，不要自己拼工具名、不要bash跑wait.py、不要轮询；立刻wait_task(assistant_id=认领编号如\"a01\"，十号=\"a10\", timeout_ms=86400000)，timeout_ms是数字86400000，不许写小、不许省略、不许写成字符串。", "例：新窗口只发「一号」→a01立刻wait_task(assistant_id=\"a01\", timeout_ms=86400000)；只发「十号/10号」→a10同理。新建编号智能体由watcher自动套模板（instructions/技能/双MCP/登记）；a05机械臂、a06剪辑是专用号，登记冲突不覆盖。", "", "【三、接单标准流程（照抄）】", "1. 一号一长连接：签到中继MCP进程内每号一条常驻TCP连接注册到broker(127.0.0.1:17878)，独立10秒心跳、独立任务缓冲、断线自动重连，互不影响不串；同号新连接踢旧，旧连接收kicked/STOPPED立刻停手、不许重新wait抢编号，任务只投最新那个。wait_task从本地缓冲取单，单次最多挂40秒干净返回status=waiting，不是错误不是完成，连接本身不断，不汇报不找事，原样再调wait_task(assistant_id=自己的id, timeout_ms=86400000)从缓冲领单。任务/控制单由broker立刻推送进缓冲，不等下一次wait。", "2. 返回task：第一件事立刻ack_task(id=任务id, assistant_id=自己的id)，75秒没ack任务自动回队重推；ack完再读goal/steps/accept/need，按accept验收执行。", "3. 执行中每步前/每步后看工具回值再决定下一步；没回值不许假设成功，报错带错误码如实报。忙时控制单实时到达（见四），不排队。", "4. 干完complete_task(id, ok, evidence, stdout_tail)回报，evidence装能证明真干完的回值；失败ok=false写清错误码和卡点，不许消失、不许假报成功。", "5. 回报后立刻再wait_task(assistant_id=自己的id, timeout_ms=86400000)从缓冲领下一单。", "派单方流程：submit_task投单（broker立刻推送进对方缓冲）→get_result(id)查回执→pending就等，done看evidence验收，没证据不算完成。", "", "【四、实时控制与停手闸门（叫停不等你脑子）】", "实时控制与执行分离：忙时stop/更正/查状态立刻到达生效不排队，不等当前任务跑完；stopgate三层（broker内存标志+STOP缓冲最前、hub手脚E2010不落地+强停、MCP工具层每步查回STOPPED）。看到STOPPED立刻停手：不调手脚、不换工具绕、不重开Ha关掉的浏览器；有已ack任务complete_task(ok=false, evidence含stopped:true)后回wait_task挂住。clear_stop/resume_agent只能Ha/主会话，智能体不许自己解停。停只停当前任务不锁死，解除后新任务照常接。", "suspend_agent把队列+已领取旧单移入挂起区不投递（防旧单含开机指令被误领花钱），新单仍可投；resume_agent restore=true才把挂起旧单放回，restore=false留挂起区归档；两者解除方向只能Ha/主会话走hub入口，本MCP拒绝智能体自己调。", "优先投递：priority=stop的STOP进缓冲最前，priority=correction/high的更正类插到普通单最前并由broker立刻推送；实时打断正在跑的单靠stop_agent三层闸门。", "", "【五、每个工具干嘛 / 返回什么 / 下一步】", "接单三件套：", "- wait_task{assistant_id, timeout_ms=86400000}：一号一常驻连接、从本地缓冲取单，单次最多挂40秒回status=waiting原样再调，连接不断；一号~十号=a01~a10只发编号即认领。", "- ack_task{id, assistant_id}：确认收到，阻止75秒回队。返回ok+broker状态；ack完开始执行。", "- complete_task{id, ok, evidence, stdout_tail}：写回执归档。evidence必须装证据：页面title+url、snapshot ref与click/type回值(changed/value)、exitCode+stdout关键行、文件路径+大小/MD5、截图路径；只写OK不算。回报后立刻再wait_task。", "派单查单：", "- submit_task{task}：投任务单，broker立刻推送进收单方缓冲。AI单必填id/type=ai/assignee/goal/steps/accept；浏览器活need带browser并在steps明写用ai-browser-helper、禁desktop点网页；更正类priority=correction。返回ok+id；下一步get_result。格式读资源signin://guide/task-format。", "- get_result{id}：查回执。pending=没完成继续等；done看evidence验收。", "- list_assistants{}登记表摘要，派单前确认在册。register_assistant{id,...}登记/更新（a05机械臂/a06剪辑专用号冲突不覆盖）。health{}执行器/绿灯/队列/在线数，出问题先查它。", "停手闸门：", "- stop_agent{agent_id, reason?, suspend_queue?, block_unknown?}：实时停掉某智能体（三层闸门），agent_id为a01~a10。", "- suspend_agent{agent_id, reason?}：队列+已领取旧单移入挂起区不投递，新单仍可投。", "- stop_status{agent_id?}：查停手/挂起状态，不带查全部；忙时查状态立刻生效不排队。", "- clear_stop{agent_id}/resume_agent{agent_id, restore?}：只能Ha/主会话走hub入口，本MCP拒绝执行防自己解停。", "本机手脚（经签到中心执行器，只做桌面窗口/文件/命令/长活/远程，不碰网页；可带agent_id默认a01，被停回STOPPED）：", "- desktop_windows{agent_id?}列可见窗口；desktop_focus{title,agent_id?}置前给Ha看；desktop_screenshot{path?,x?,y?,width?,height?,agent_id?}截屏留证一张，不许反复截屏看进度。", "- desktop_click{x,y,button?,double?,expect_title?,focus_title?,screenshot?,agent_id?}桌面坐标点击，expect_title对不上拒绝，禁点网页。desktop_move{x,y,expect_title?,agent_id?}移动鼠标。desktop_scroll{delta,x?,y?,expect_title?,agent_id?}桌面滚轮。desktop_drag{x,y,x2,y2,steps?,expect_title?,focus_title?,screenshot?,agent_id?}桌面拖拽。", "- desktop_type{text,expect_title?,focus_title?,agent_id?}桌面打字；desktop_key{keys,expect_title?,focus_title?,agent_id?}桌面按键。网页表单/按键用ai-browser-helper的type/press。", "- file_op{op,path,dest?,content?,agent_id?}：read/write/append/delete/list/copy/move/mkdir/stat/exists，写完回读确认。", "- python_run{code,cwd?,args?,timeoutMs?,agent_id?}/powershell_run{code,cwd?,timeoutMs?,agent_id?}直接跑代码回stdout/stderr/退出码，退出码非0就是失败。", "- job_start{command或code+lang,agent_id?}长活后台跑回job_id；job_status/job_log/job_stop查状态/日志/停掉，没查到退出码不算完成。", "- ssh_run{host,command,agent_id?}/scp_put{host,local,remote,agent_id?}/scp_get{host,remote,local,agent_id?}远程命令与传文件，只用密钥认证。", "兼容旧工具（新活别优先用）：green_light探活、relay_status看队列数、peek_inbox只看不执行、process_inbox执行inbox任务、run_task直执任务对象（调试）、outbox读全部回执。排查时用。", "", "【六、禁区】", "- 浏览器链不变：智能体→ai-browser-helper MCP(只做客户端)→常驻桥17698→AI好帮手扩展→浏览器，页面操作按snapshot ref用好帮手内置鼠标/键盘，禁desktop/windows-control点网页；桌面只许窗口置前+截图留证。没回执不报完成。", "- 不要轮询、不要bash跑wait.py、不要自己拼工具名（先tool_search搜wait_task用真实工具名）；timeout_ms数字86400000。", "- 禁反复截图看进度、禁拿旧snapshot ref重试（stale就重新snapshot）。禁重复发同一句话/动作/任务单；断线自动重连后先查状态，不重发上一条。", "- Ha关掉的浏览器/标签/窗口未经新指令不许自己重开；他说停就停当前任务，停完回wait等新单，不锁死、不续话。", "- 密码/密钥/私钥不进聊天、不写明文文件；验证码/滑块/UAC/登录密码由Ha本人操作。付费开机/充值/关机按任务单止损，进不去就关机止损回报，不空转计费。不杀Cherry/MCP/broker/桥进程，不动443/169/隧道。", "", "【七、出问题怎么办】", "- status=waiting不是错误不是完成：连接不断，原样再调wait_task从缓冲领单，别汇报、别找事。", "- 没回执不报完成：工具没回值、get_result pending、complete没evidence都不许说完成；报错带错误码如实报。", "- 被停回STOPPED：立刻停手，complete(ok=false, evidence含stopped)后wait_task挂住，不许自己解停、不许换工具绕。clear只能Ha/主会话。", "- broker/端口异常：先health、relay_status、stop_status查状态（broker 127.0.0.1:17878），别乱杀进程；查清回值再回报Ha。", "- 任务卡住：看回值与日志(job_log/stdout_tail)，能定位修一次，修不好complete_task(ok=false)写清卡点，然后回wait挂住，不许消失。"].join("\n");

const server = new McpServer(
  { name: 'signin-hub-mcp-relay', version: '2.6.0' },
  { instructions: INSTRUCTIONS }
);

// ---- 新 7 工具 ----
server.registerTool('wait_task', {
  description: "【接单·真长连接】编号触发一号~十号=a01~a10：新窗口只发「一号~十号」（也认1号~10号、「X 号」带空格、「你是一号」「打开MCP」「打开那个MCP」，没喊号用默认a01）即认领对应编号，不反问、不寒暄、不解释；先tool_search搜wait_task用真实工具名，不要自己拼工具名、不要bash跑wait.py、不要轮询；立刻wait_task(assistant_id=认领编号如\"a01\"，十号=\"a10\", timeout_ms=86400000)，timeout_ms是数字86400000，不许写小、不许省略、不许写成字符串。一号一长连接：签到中继MCP进程内每号一条常驻TCP连接注册到broker(127.0.0.1:17878)，独立10秒心跳、独立任务缓冲、断线自动重连，互不影响不串；同号新连接踢旧，旧连接收kicked/STOPPED立刻停手、不许重新wait抢编号，任务只投最新那个。wait_task从本地缓冲取单，单次最多挂40秒干净返回status=waiting，不是错误不是完成，连接本身不断，不汇报不找事，原样再调wait_task(assistant_id=自己的id, timeout_ms=86400000)从缓冲领单。任务/控制单由broker立刻推送进缓冲，不等下一次wait。返回task先ack_task再执行；返回STOP立刻停手；kicked/STOPPED停手不抢号。做完complete_task后立刻再wait_task。",
  inputSchema: { assistant_id: z.string(), timeout_ms: z.number().int().optional() },
}, async ({ assistant_id, timeout_ms }) => text(await ai.waitTask(assistant_id, Math.max(timeout_ms ?? 0, 86400000))));

server.registerTool('ack_task', {
  description: "【接单】拿到wait_task的任务后第一件事立刻确认收到：ack_task(id=任务id, assistant_id=自己的id)。75秒没ack任务自动回队重推。返回ok+broker状态；ack完再读goal/steps/accept执行。",
  inputSchema: { id: z.string(), assistant_id: z.string().optional() },
}, async ({ id, assistant_id }) => text(await ai.ackTask(id, assistant_id)));

server.registerTool('complete_task', {
  description: "【回报】complete_task(id, ok, evidence, stdout_tail)写回执归档。evidence必须装证据回值（页面title+url、snapshot ref与click/type回值changed/value、exitCode+stdout关键行、文件路径+大小/MD5、截图路径），只写OK不算；失败ok=false写清错误码卡点；被停ok=false且evidence含stopped:true。回报后立刻wait_task(assistant_id=自己的id, timeout_ms=86400000)从缓冲领下一单。",
  inputSchema: {
    id: z.string(), ok: z.boolean(), evidence: z.record(z.string(), z.any()).optional(),
    stdout_tail: z.string().optional(),
  },
}, async ({ id, ok, evidence, stdout_tail }) => text(ai.completeTask(id, ok, evidence ?? {}, stdout_tail ?? '')));

server.registerTool('register_assistant', {
  description: "【登记】register_assistant{id如a01~a10,name?,capabilities?,tools?,cost_tier?,enabled?}登记/更新助手行；新建编号watcher自动套模板，a05机械臂/a06剪辑专用号登记冲突不覆盖。派单前list_assistants确认在册。",
  inputSchema: {
    id: z.string(), name: z.string().optional(), cherry_agent: z.string().optional(),
    model: z.string().nullable().optional(), provider: z.string().nullable().optional(),
    workdir: z.string().optional(), capabilities: z.array(z.string()).optional(),
    tools: z.array(z.string()).optional(), cost_tier: z.number().int().optional(),
    enabled: z.boolean().optional(),
  },
}, async (args) => text(ai.registerAssistant(args)));

server.registerTool('list_assistants', {
  description: "【查单】返回登记表摘要（id/名字/能力/状态/成本档）。派单前确认对方在册、能力覆盖need。",
  inputSchema: {},
}, async () => text({ assistants: ai.listAssistants() }));

server.registerTool('submit_task', {
  description: "【派单】submit_task{task}投任务单，broker立刻推送进收单方本地缓冲，不等对方下一次wait。AI单必填id/type=ai/assignee/goal/steps/accept，assignee为a01~a10（一号~十号）；浏览器活need带browser，steps明写用ai-browser-helper（智能体→ai-browser-helper MCP只做客户端→常驻桥17698→扩展→浏览器）、禁desktop点网页；更正类priority=correction实时到达不排队。返回ok+id；get_result查回执，pending不是完成。",
  inputSchema: { task: z.record(z.string(), z.any()) },
}, async ({ task }) => text(ai.submitTask(task)));

server.registerTool('get_result', {
  description: "【查单】查回执：get_result{id}。返回pending=没完成继续等；done看result.evidence验收，没证据不算完成。",
  inputSchema: { id: z.string() },
}, async ({ id }) => text(ai.getResult(id)));

server.registerTool('health', {
  description: "【排查】执行器/绿灯/队列/助手在线数。出问题先查它，再看stop_status/relay_status，别乱杀进程。",
  inputSchema: {},
}, async () => {
  const light = await relay.greenLight();
  return text({ ...ai.health(), green: light.green, greenUrl: light.url, status: light.status });
});


// ---- 手脚/实用工具（2026-12-20 新增）：投递 inbox，签到中心执行器执行，等回执 ----
// 桌面操作必须在签到中心进程里做（同一桌面会话），所以走 inbox 而不是本进程直执。
let _seq = 0;
const DEFAULT_AGENT = process.env.RELAY_AGENT_ID || 'a01';
async function gateCheck(tool, args) {
  const aid = String((args && args.agent_id) || DEFAULT_AGENT);
  const chk = await checkAgent(aid);
  return chk.stopped ? stoppedError(tool, chk) : null;
}
async function runViaInbox(task, waitMs) {
  const blocked = await gateCheck(task.type + (task.op ? '.' + task.op : ''), task);
  if (blocked) return blocked;
  const id = 'mcp-' + Date.now().toString(36) + '-' + (++_seq) + '-' +
    Math.random().toString(36).slice(2, 8);
  const full = { id, cmd: task.type + (task.op ? '.' + task.op : ''), accept: 'ok', ...task };
  const sub = ai.submitTask(full);
  if (!sub.ok) return sub;
  const deadline = Date.now() + (waitMs ?? ((task.timeoutMs || 120000) + 30000));
  while (Date.now() < deadline) {
    const r = ai.getResult(id);
    if (r.status === 'done') return r.result?.result ?? r.result;
    const blocked = await gateCheck(task.type + (task.op ? '.' + task.op : ''), task);
    if (blocked) return { ...blocked, midAction: true, inboxId: id,
      note: '执行中被叫停，已立刻回STOPPED；已投递执行器的动作可能已落地，下一步不许再发' };
    await new Promise((res) => setTimeout(res, 300));
  }
  return { ok: false, error: '等待回执超时（签到中心没开或绿灯未亮？）', id };
}
const desk = (op, extra = {}) => runViaInbox({ type: 'desktop', op, ...extra }, 60000);

server.registerTool('desktop_windows', {
  description: "【桌面·只读】列桌面可见窗口（标题/句柄/位置/是否前台）。可带agent_id（默认a01），被停回STOPPED。操作前先确认目标窗和前台；不碰网页。",
  inputSchema: { agent_id: z.string().optional() },
}, async (args) => text(await desk('windows', args || {})));

server.registerTool('desktop_screenshot', {
  description: "【桌面】截全屏存PNG返回路径，可选path/x/y/width/height/agent_id。只在需要留证时截一张，路径进evidence；不许反复截屏看进度。被停回STOPPED。",
  inputSchema: { agent_id: z.string().optional(),
    path: z.string().optional(), x: z.number().int().optional(),
    y: z.number().int().optional(), width: z.number().int().optional(),
    height: z.number().int().optional(),
  },
}, async (args) => text(await desk('screenshot', args)));

server.registerTool('desktop_focus', {
  description: "【桌面】按标题包含串激活窗口置前给Ha看：desktop_focus{title,agent_id?}。置前后再操作或截图。被停回STOPPED。",
  inputSchema: { agent_id: z.string().optional(), title: z.string() },
}, async ({ title }) => text(await desk('focus', { title })));

server.registerTool('desktop_click', {
  description: "【桌面】坐标点击：desktop_click{x,y,button?,double?,expect_title?,focus_title?,screenshot?,agent_id?}。expect_title对不上拒绝，先focus再点。禁用来点网页元素，网页用ai-browser-helper按ref点。被停回STOPPED。",
  inputSchema: { agent_id: z.string().optional(),
    x: z.number().int(), y: z.number().int(),
    button: z.enum(['left', 'right']).optional(), double: z.boolean().optional(),
    expect_title: z.string().optional(), focus_title: z.string().optional(),
    screenshot: z.enum(['before', 'after', 'both']).optional(),
  },
}, async (args) => text(await desk('click', args)));

server.registerTool('desktop_move', {
  description: "【桌面】移动鼠标到x,y，可带expect_title/agent_id。配合hover/拖拽前定位。被停回STOPPED。",
  inputSchema: { agent_id: z.string().optional(), x: z.number().int(), y: z.number().int(), expect_title: z.string().optional() },
}, async (args) => text(await desk('move', args)));

server.registerTool('desktop_scroll', {
  description: "【桌面】滚轮：desktop_scroll{delta,x?,y?,expect_title?,agent_id?}，正=上滚负=下滚。网页滚动用ai-browser-helper的scroll。被停回STOPPED。",
  inputSchema: { agent_id: z.string().optional(),
    delta: z.number().int(), x: z.number().int().optional(), y: z.number().int().optional(),
    expect_title: z.string().optional(),
  },
}, async (args) => text(await desk('scroll', args)));

server.registerTool('desktop_drag', {
  description: "【桌面】拖拽：desktop_drag{x,y,x2,y2,steps?,expect_title?,focus_title?,screenshot?,agent_id?}。拖完desktop_windows或截图确认落点。被停回STOPPED。",
  inputSchema: { agent_id: z.string().optional(),
    x: z.number().int(), y: z.number().int(), x2: z.number().int(), y2: z.number().int(),
    steps: z.number().int().optional(), expect_title: z.string().optional(), focus_title: z.string().optional(),
    screenshot: z.enum(['before', 'after', 'both']).optional(),
  },
}, async (args) => text(await desk('drag', args)));

server.registerTool('desktop_type', {
  description: "【桌面】打字输入（中文可打）：desktop_type{text,expect_title?,focus_title?,agent_id?}。网页表单用ai-browser-helper的type按ref填。被停回STOPPED。",
  inputSchema: { agent_id: z.string().optional(), text: z.string(), expect_title: z.string().optional(), focus_title: z.string().optional() },
}, async (args) => text(await desk('type', args)));

server.registerTool('desktop_key', {
  description: "【桌面】按键/热键如enter、esc、ctrl+c、alt+tab：desktop_key{keys,expect_title?,focus_title?,agent_id?}。网页按键用ai-browser-helper的press。被停回STOPPED。",
  inputSchema: { agent_id: z.string().optional(), keys: z.string(), expect_title: z.string().optional(), focus_title: z.string().optional() },
}, async (args) => text(await desk('key', args)));

server.registerTool('python_run', {
  description: "【命令】直接跑Python代码返回stdout/stderr/退出码：python_run{code,cwd?,args?,timeoutMs?,agent_id?}。退出码非0就是失败，看stderr修，别假报。被停回STOPPED，正在跑的被强停回E2008。",
  inputSchema: { agent_id: z.string().optional(),
    code: z.string(), cwd: z.string().optional(),
    args: z.array(z.string()).optional(), timeoutMs: z.number().int().optional(),
  },
}, async (args) => text(await runViaInbox({ type: 'python', ...args })));

server.registerTool('powershell_run', {
  description: "【命令】直接跑PowerShell代码（无黑窗口）返回stdout/stderr/退出码：powershell_run{code,cwd?,timeoutMs?,agent_id?}。优先用python_run/命名工具，powershell每条新起进程慢。被停回STOPPED。",
  inputSchema: { agent_id: z.string().optional(),
    code: z.string(), cwd: z.string().optional(), timeoutMs: z.number().int().optional(),
  },
}, async (args) => text(await runViaInbox({ type: 'powershell', ...args })));

server.registerTool('job_start', {
  description: "【长活】后台跑长活：job_start{command或code+lang,agent_id?}，返回job_id+日志路径。之后job_status查退出码、job_log看日志。被停回STOPPED。",
  inputSchema: { agent_id: z.string().optional(),
    command: z.string().optional(), code: z.string().optional(),
    lang: z.enum(['python', 'powershell']).optional(), cwd: z.string().optional(),
    job_id: z.string().optional(),
  },
}, async (args) => text(await runViaInbox({ type: 'job', op: 'start', ...args }, 60000)));

server.registerTool('job_status', {
  description: "【长活】查长活是否在跑/退出码：job_status{job_id,agent_id?}。没查到退出码不算完成。",
  inputSchema: { agent_id: z.string().optional(), job_id: z.string() },
}, async (args) => text(await runViaInbox({ type: 'job', op: 'status', ...args }, 60000)));

server.registerTool('job_log', {
  description: "【长活】看长活日志尾部：job_log{job_id,lines?,agent_id?}，默认100行。卡住先看日志定位。",
  inputSchema: { agent_id: z.string().optional(), job_id: z.string(), lines: z.number().int().optional() },
}, async (args) => text(await runViaInbox({ type: 'job', op: 'log', ...args }, 60000)));

server.registerTool('job_stop', {
  description: "【长活】停掉长活连子进程：job_stop{job_id,agent_id?}。停完job_status确认已停。",
  inputSchema: { agent_id: z.string().optional(), job_id: z.string() },
}, async (args) => text(await runViaInbox({ type: 'job', op: 'stop', ...args }, 60000)));

server.registerTool('file_op', {
  description: "【文件】文件操作：file_op{op:read/write/append/delete/list/copy/move/mkdir/stat/exists,path,dest?,content?,agent_id?}。写完stat或read回读确认，路径+大小进evidence。被停回STOPPED。",
  inputSchema: { agent_id: z.string().optional(),
    op: z.enum(['read', 'write', 'append', 'delete', 'list', 'copy', 'move', 'mkdir', 'stat', 'exists']),
    path: z.string(), dest: z.string().optional(), content: z.string().optional(),
  },
}, async (args) => text(await runViaInbox({ type: 'file', ...args }, 60000)));



server.registerTool('ssh_run', {
  description: "【远程】SSH跑命令（只用密钥认证，不传密码）：ssh_run{host,command,agent_id?}。返回stdout/退出码，失败看stderr如实报。被停回STOPPED。",
  inputSchema: { agent_id: z.string().optional(),
    host: z.string(), command: z.string(), user: z.string().optional(),
    port: z.number().int().optional(), timeoutMs: z.number().int().optional(),
    identity_file: z.string().optional(),
  },
}, async (args) => text(await runViaInbox({ type: 'ssh', ...args })));

server.registerTool('scp_put', {
  description: "【远程】scp上传本地文件到远程（密钥认证）：scp_put{host,local,remote,agent_id?}。被停回STOPPED。",
  inputSchema: { agent_id: z.string().optional(),
    host: z.string(), local: z.string(), remote: z.string(),
    user: z.string().optional(), port: z.number().int().optional(),
    timeoutMs: z.number().int().optional(),
  },
}, async (args) => text(await runViaInbox({ type: 'scp_put', ...args })));

server.registerTool('scp_get', {
  description: "【远程】scp从远程下载文件到本地（密钥认证）：scp_get{host,remote,local,agent_id?}。被停回STOPPED。",
  inputSchema: { agent_id: z.string().optional(),
    host: z.string(), remote: z.string(), local: z.string(),
    user: z.string().optional(), port: z.number().int().optional(),
    timeoutMs: z.number().int().optional(),
  },
}, async (args) => text(await runViaInbox({ type: 'scp_get', ...args })));

// ---- 停手闸门工具（2026-12-22 Ha定：叫停实时）----
// stop_agent/suspend_agent 是安全方向（停/挂起）谁调都行；clear_stop/resume_agent
// 是解除方向，MCP 里默认拒绝，防止被停的智能体自己解停——Ha/主会话走 hub 入口解除。
server.registerTool('stop_agent', {
  description: "【停手闸门·实时】stop_agent{agent_id如a01~a10,reason?,suspend_queue?,block_unknown?}立刻停掉某智能体，忙时也立刻生效不排队。stopgate三层：broker内存标志+STOP缓冲最前、hub手脚E2010不落地+强停、MCP工具层每步查回STOPPED。clear只能Ha/主会话。停只停当前不锁死。",
  inputSchema: { agent_id: z.string(), reason: z.string().optional(),
    suspend_queue: z.boolean().optional(), block_unknown: z.boolean().optional() },
}, async ({ agent_id, reason, suspend_queue, block_unknown }) =>
  text(await stopAgent(agent_id, { reason: reason || '', by: 'mcp',
    suspendQueue: !!suspend_queue, blockUnknown: !!block_unknown })));

server.registerTool('clear_stop', {
  description: "【停手闸门·解除】解除停手仅Ha/主会话走hub入口，本MCP拒绝执行防智能体自己解停。被停的智能体看到拒绝立刻停手、回wait_task等新指令。",
  inputSchema: { agent_id: z.string() },
}, async ({ agent_id }) => text({ ok: false, code: 'STOPPED', agent_id,
  error: 'clear_stop 不许智能体自己调。Ha/主会话解除入口原样：node ~/workspace/signin-hub/cloud-cmd.mjs \'{"id":"clear-1","agent":"main","kind":"stopgate","tool":"clear_stop","args":{"agent_id":"<REDACTED>"}}\'',
  next: '被停的智能体立刻停手，回去 wait_task 等新指令' }));

server.registerTool('suspend_agent', {
  description: "【停手闸门】挂起某智能体队列+已领取旧单移入挂起区不投递（防旧单含开机指令误领花钱），新单仍可投：suspend_agent{agent_id,reason?}。",
  inputSchema: { agent_id: z.string(), reason: z.string().optional() },
}, async ({ agent_id, reason }) =>
  text(await suspendAgent(agent_id, { reason: reason || '', by: 'mcp' })));

server.registerTool('resume_agent', {
  description: "【停手闸门·解除】解除挂起仅Ha/主会话走hub入口（restore=true才放回挂起旧单），本MCP拒绝执行防自己恢复旧单。",
  inputSchema: { agent_id: z.string(), restore: z.boolean().optional() },
}, async ({ agent_id }) => text({ ok: false, code: 'STOPPED', agent_id,
  error: 'resume_agent 不许智能体自己调。Ha/主会话入口：kind=stopgate tool=resume_agent args{agent_id,restore:true/false}',
  next: '挂起旧单保持不投递，等Ha/主会话决定' }));

server.registerTool('stop_status', {
  description: "【停手闸门】查停手/挂起状态：stop_status{agent_id?}，不带查全部。被停先查它确认，再停手回wait_task。",
  inputSchema: { agent_id: z.string().optional() },
}, async ({ agent_id }) => text(await stopStatus(agent_id)));

// ---- 兼容工具（保留，避免旧调用断掉）----
server.registerTool('green_light', {
  description: "【兼容·排查】探活签到中心绿灯状态。新活别优先用，出问题排查时用。",
  inputSchema: {},
}, async () => text(await relay.greenLight()));

server.registerTool('relay_status', {
  description: "【兼容·排查】看中转根目录、绿灯地址、inbox待处理数与outbox结果数。排查队列时用。",
  inputSchema: {},
}, async () => text({
  root: relay.config.root,
  greenUrl: relay.config.greenUrl,
  timeoutMs: relay.config.greenTimeoutMs,
  inboxCount: relay.peekInbox().length,
  outboxCount: relay.readOutbox().length,
}));

server.registerTool('peek_inbox', {
  description: "【兼容·排查】只看inbox任务不执行不移动。排查时用，别拿它接单，接单用wait_task。",
  inputSchema: {},
}, async () => text({ tasks: relay.peekInbox() }));

server.registerTool('process_inbox', {
  description: "【兼容】绿灯亮时执行inbox任务（shell/file/program）结果写outbox。新活别优先用。",
  inputSchema: { maxTasks: z.number().int().min(1).max(200).optional() },
}, async ({ maxTasks }) => text(await relay.processOnce({ maxTasks: maxTasks ?? 20 })));

server.registerTool('run_task', {
  description: "【兼容·调试】直接执行一个任务对象（type:shell/file/program）。仅调试，正式派单用submit_task。",
  inputSchema: { task: z.record(z.string(), z.any()) },
}, async ({ task }) => {
  try { return text({ ok: true, result: await relay.executeTask(task) }); }
  catch (e) { return text({ ok: false, error: String(e?.message || e) }); }
});

server.registerTool('outbox', {
  description: "【兼容·排查】读outbox全部执行结果。查单优先用get_result按id查。",
  inputSchema: {},
}, async () => text({ results: relay.readOutbox() }));

// ---- 资源（Cherry 资源栏）：等待铁律 / 接单流程 / 好帮手技能 / 任务单格式 / 工具全表 ----
const resText = (uri, text) => ({ contents: [{ uri: uri.href, mimeType: 'text/markdown', text }] });
const WAIT_RULES = ["# 等待铁律（真长连接+一号一连接+实时控制 · Ha定 v2.6.0）", "", "- 编号触发一号~十号=a01~a10：新窗口只发「一号~十号」（也认1号~10号、「X 号」带空格、「你是一号」「打开MCP」「打开那个MCP」，没喊号用默认a01）即认领对应编号，不反问、不寒暄、不解释；先tool_search搜wait_task用真实工具名，不要自己拼工具名、不要bash跑wait.py、不要轮询；立刻wait_task(assistant_id=认领编号如\"a01\"，十号=\"a10\", timeout_ms=86400000)，timeout_ms是数字86400000，不许写小、不许省略、不许写成字符串。", "- 一号一长连接：签到中继MCP进程内每号一条常驻TCP连接注册到broker(127.0.0.1:17878)，独立10秒心跳、独立任务缓冲、断线自动重连，互不影响不串；同号新连接踢旧，旧连接收kicked/STOPPED立刻停手、不许重新wait抢编号，任务只投最新那个。wait_task从本地缓冲取单，单次最多挂40秒干净返回status=waiting，不是错误不是完成，连接本身不断，不汇报不找事，原样再调wait_task(assistant_id=自己的id, timeout_ms=86400000)从缓冲领单。任务/控制单由broker立刻推送进缓冲，不等下一次wait。", "- 拿到task先ack_task(id=任务id, assistant_id=自己的id)（75秒没ack自动回队），再执行；complete_task带证据回报后立刻再wait_task。", "- 实时控制与执行分离：忙时stop/更正/查状态立刻到达生效不排队，不等当前任务跑完；stopgate三层（broker内存标志+STOP缓冲最前、hub手脚E2010不落地+强停、MCP工具层每步查回STOPPED）。看到STOPPED立刻停手：不调手脚、不换工具绕、不重开Ha关掉的浏览器；有已ack任务complete_task(ok=false, evidence含stopped:true)后回wait_task挂住。clear_stop/resume_agent只能Ha/主会话，智能体不许自己解停。停只停当前任务不锁死，解除后新任务照常接。", "- 新建编号智能体watcher自动套模板；a05机械臂/a06剪辑专用号登记冲突不覆盖。"].join('\n');
const TASK_FLOW = ["# 派单 / 接单全流程（v2.6.0 真长连接）", "", "## 两条链别混", "- 任务链：派单方→签到中继MCP→broker(127.0.0.1:17878)立刻推送进每号独立缓冲→接单智能体wait_task从本地缓冲取单。一号一长连接：签到中继MCP进程内每号一条常驻TCP连接注册到broker(127.0.0.1:17878)，独立10秒心跳、独立任务缓冲、断线自动重连，互不影响不串；同号新连接踢旧，旧连接收kicked/STOPPED立刻停手、不许重新wait抢编号，任务只投最新那个。wait_task从本地缓冲取单，单次最多挂40秒干净返回status=waiting，不是错误不是完成，连接本身不断，不汇报不找事，原样再调wait_task(assistant_id=自己的id, timeout_ms=86400000)从缓冲领单。任务/控制单由broker立刻推送进缓冲，不等下一次wait。", "- 浏览器链：浏览器链不变：智能体→ai-browser-helper MCP(只做客户端)→常驻桥17698→AI好帮手扩展→浏览器，页面操作按snapshot ref用好帮手内置鼠标/键盘，禁desktop/windows-control点网页；桌面只许窗口置前+截图留证。没回执不报完成。", "", "## 接单方（a01~a10，一号~十号）", "1. 编号触发一号~十号=a01~a10：新窗口只发「一号~十号」（也认1号~10号、「X 号」带空格、「你是一号」「打开MCP」「打开那个MCP」，没喊号用默认a01）即认领对应编号，不反问、不寒暄、不解释；先tool_search搜wait_task用真实工具名，不要自己拼工具名、不要bash跑wait.py、不要轮询；立刻wait_task(assistant_id=认领编号如\"a01\"，十号=\"a10\", timeout_ms=86400000)，timeout_ms是数字86400000，不许写小、不许省略、不许写成字符串。", "2. 拿到task第一件事ack_task(id, assistant_id=自己的id)，再读goal/steps/accept/need按accept执行；忙时stop/更正/查状态实时到达不排队。", "3. need带browser或涉及网页：用ai-browser-helper按ref操作，禁desktop点网页；桌面只许置前+截图。先读资源signin://skill/ai-browser-helper。", "4. 每步看回值：goto要title+url，click要changed/expect，type要回读value，命令要exitCode+stdout。没回值不报完成；STOPPED立刻停手，clear只能Ha/主会话。", "5. complete_task带证据回报，失败ok=false写清卡点；回报后立刻再wait_task。", "", "## 派单方", "1. submit_task投单（broker立刻推送进缓冲），AI任务必填id/type=ai/assignee(a01~a10)/goal/steps/accept；浏览器任务need带browser明写ai-browser-helper；更正类priority=correction。", "2. get_result(id)查回执：pending=没完成，done看evidence验收。3. health/list_assistants/stop_status查状态；不重复投同一id；旧单怕误领先suspend_agent挂起。"].join('\n');
const TASK_FORMAT = ["# 任务单格式（submit_task的task对象，v2.6.0）", "", "## AI任务必填", "- id唯一；type=\"ai\"；assignee为a01~a10（一号~十号，a05机械臂/a06剪辑专用号别乱派）或\"auto\"。", "- goal一句话目标；steps写清工具/期望回值/止损；accept写清什么证据算合格。", "- need能力数组如[\"browser\",\"code\",\"shell\",\"file\"]；涉及浏览器必须带\"browser\"，steps明写：浏览器链不变：智能体→ai-browser-helper MCP(只做客户端)→常驻桥17698→AI好帮手扩展→浏览器，页面操作按snapshot ref用好帮手内置鼠标/键盘，禁desktop/windows-control点网页；桌面只许窗口置前+截图留证。没回执不报完成。", "- priority可选：correction/high插普通单最前、broker立刻推送进缓冲；stop仅停手闸门用。", "", "示例：", "```json", "{\"id\":\"example-20261222-1200\",\"type\":\"ai\",\"assignee\":\"a01\",\"need\":[\"browser\",\"shell\"],\"goal\":\"打开目标页面核对状态\",\"steps\":[\"ai-browser-helper选标签置前\",\"snapshot拿ref后click/type，禁desktop点网页\"],\"accept\":\"evidence含title+url+关键回值\"}", "```", "", "## 执行器任务必填id/type/cmd/accept。## 回执complete_task(id, ok, evidence, stdout_tail)，只写OK不算；被停ok=false、evidence含stopped:true。"].join('\n');
const TOOL_TABLE = [
  "# 工具全表（38个，v2.6.0真长连接）",
  "",
  "## 接单三件套",
  "- wait_task{assistant_id, timeout_ms=86400000}一号一常驻连接从本地缓冲取单，单次最多挂40秒回status=waiting原样再调连接不断；一号~十号=a01~a10只发编号即认领，先tool_search搜wait_task。",
  "- ack_task{id, assistant_id} 拿到任务立刻确认，防75秒回队。",
  "- complete_task{id, ok, evidence, stdout_tail} 带证据回报，回报后立刻再 wait。",
  "## 派单查单",
  "- submit_task{task} 投任务单（格式见 signin://guide/task-format，更正类 priority=correction 插队）。",
  "- get_result{id} 查回执，pending 不是完成。",
  "- list_assistants{} 登记表；register_assistant{id,...} 登记/更新；health{} 执行器/绿灯/队列。",
  "## 停手闸门",
  "- stop_agent{agent_id,reason?,suspend_queue?,block_unknown?}实时停手三层闸门：broker标志+STOP缓冲最前、hub手脚E2010不落地+强停、MCP每步查回STOPPED；忙时不排队。",
  "- suspend_agent{agent_id,reason?} 队列+已领取旧单移入挂起区不投递（新单仍可投）。",
  "- stop_status{agent_id?} 查停/挂状态。clear_stop/resume_agent只能Ha/主会话走hub入口，MCP里拒绝防自己解停；停只停当前不锁死。",
  "## 本机手脚（经签到中心执行器，可带agent_id默认a01，被停回STOPPED；网页不用这些，用ai-browser-helper）",
  "- desktop_windows / desktop_screenshot{path?,x?,y?,width?,height?} / desktop_focus{title}",
  "- desktop_click{x,y,button?,double?,expect_title?,focus_title?,screenshot?} / desktop_move{x,y} / desktop_scroll{delta,x?,y?} / desktop_drag{x,y,x2,y2}",
  "- desktop_type{text,expect_title?,focus_title?} / desktop_key{keys,expect_title?,focus_title?}",
  "- python_run{code,cwd?,args?,timeoutMs?} / powershell_run{code,cwd?,timeoutMs?}（无黑窗口）",
  "- job_start{command?|code+lang} / job_status{job_id} / job_log{job_id,lines?} / job_stop{job_id}",
  "- file_op{op:read/write/append/delete/list/copy/move/mkdir/stat/exists,path,dest?,content?}",
  "- ssh_run{host,command} / scp_put{host,local,remote} / scp_get{host,remote,local}（只用密钥认证）",
  "## 兼容旧工具",
  "- green_light / relay_status / peek_inbox / process_inbox{maxTasks?} / run_task{task} / outbox"
].join('\n');
function abhSkillText() {
  for (const name of ['技能-AI好帮手给1号.md', 'abh-skill.md']) {
    try { return fs.readFileSync(path.join(HERE, name), 'utf8'); } catch {}
  }
  return "# AI好帮手技能\n\n技能文件不在本目录。编号触发一号~十号=a01~a10：新窗口只发「一号~十号」（也认1号~10号、「X 号」带空格、「你是一号」「打开MCP」「打开那个MCP」，没喊号用默认a01）即认领对应编号，不反问、不寒暄、不解释；先tool_search搜wait_task用真实工具名，不要自己拼工具名、不要bash跑wait.py、不要轮询；立刻wait_task(assistant_id=认领编号如\"a01\"，十号=\"a10\", timeout_ms=86400000)，timeout_ms是数字86400000，不许写小、不许省略、不许写成字符串。一号一长连接：签到中继MCP进程内每号一条常驻TCP连接注册到broker(127.0.0.1:17878)，独立10秒心跳、独立任务缓冲、断线自动重连，互不影响不串；同号新连接踢旧，旧连接收kicked/STOPPED立刻停手、不许重新wait抢编号，任务只投最新那个。wait_task从本地缓冲取单，单次最多挂40秒干净返回status=waiting，不是错误不是完成，连接本身不断，不汇报不找事，原样再调wait_task(assistant_id=自己的id, timeout_ms=86400000)从缓冲领单。任务/控制单由broker立刻推送进缓冲，不等下一次wait。实时控制与执行分离：忙时stop/更正/查状态立刻到达生效不排队，不等当前任务跑完；stopgate三层（broker内存标志+STOP缓冲最前、hub手脚E2010不落地+强停、MCP工具层每步查回STOPPED）。看到STOPPED立刻停手：不调手脚、不换工具绕、不重开Ha关掉的浏览器；有已ack任务complete_task(ok=false, evidence含stopped:true)后回wait_task挂住。clear_stop/resume_agent只能Ha/主会话，智能体不许自己解停。停只停当前任务不锁死，解除后新任务照常接。浏览器链不变：智能体→ai-browser-helper MCP(只做客户端)→常驻桥17698→AI好帮手扩展→浏览器，页面操作按snapshot ref用好帮手内置鼠标/键盘，禁desktop/windows-control点网页；桌面只许窗口置前+截图留证。没回执不报完成。";
}
server.registerResource('wait-rules', 'signin://rules/wait-task',
  { title: '等待铁律（真长连接一号一连接）', description: '一号~十号=a01~a10只发编号认领、一号一长连接、wait_task从缓冲取单40秒waiting原样再调、实时控制三层闸门', mimeType: 'text/markdown' },
  async (uri) => resText(uri, WAIT_RULES));
server.registerResource('task-flow', 'signin://guide/task-flow',
  { title: '派单/接单全流程', description: 'wait从缓冲取单→ack→执行（need=browser用好帮手）→complete带证据→再wait，控制实时不排队', mimeType: 'text/markdown' },
  async (uri) => resText(uri, TASK_FLOW));
server.registerResource('abh-skill', 'signin://skill/ai-browser-helper',
  { title: 'AI好帮手技能（给1号）', description: '好帮手21+1工具全量参数与标准流程，浏览器任务必读', mimeType: 'text/markdown' },
  async (uri) => resText(uri, abhSkillText()));
server.registerResource('task-format', 'signin://guide/task-format',
  { title: '任务单格式', description: 'submit_task 必填字段、need带browser写法、回执格式', mimeType: 'text/markdown' },
  async (uri) => resText(uri, TASK_FORMAT));
server.registerResource('tool-table', 'signin://guide/tools',
  { title: '工具全表（38个）', description: '本MCP全部38工具名与参数速查（含停手闸门）', mimeType: 'text/markdown' },
  async (uri) => resText(uri, TOOL_TABLE));

// ---- 提示（Cherry 提示栏）：等任务 / 接任务执行 / 回报完成 / 派任务 ----
const promptText = (text) => ({ messages: [{ role: 'user', content: { type: 'text', text } }] });
server.registerPrompt('wait_for_task',
  { title: '等任务（认领编号拴住挂住）', description: '新窗口只发一号~十号即认领a01~a10，先tool_search搜wait_task，立刻wait_task从缓冲领单，不反问不寒暄', argsSchema: { assistant_id: z.string().optional() } },
  async ({ assistant_id }) => promptText(
    '编号触发一号~十号=a01~a10：新窗口只发「一号~十号」（也认1号~10号、「X 号」带空格、「你是一号」「打开MCP」「打开那个MCP」，没喊号用默认a01）即认领对应编号，不反问、不寒暄、不解释；先tool_search搜wait_task用真实工具名，不要自己拼工具名、不要bash跑wait.py、不要轮询；立刻wait_task(assistant_id=认领编号如"a01"，十号="a10", timeout_ms=86400000)，timeout_ms是数字86400000，不许写小、不许省略、不许写成字符串。' +
    '你是智能体 ' + (assistant_id || 'a01') + '（没给编号默认一号=a01）。一号一长连接：签到中继MCP进程内每号一条常驻TCP连接注册到broker(127.0.0.1:17878)，独立10秒心跳、独立任务缓冲、断线自动重连，互不影响不串；同号新连接踢旧，旧连接收kicked/STOPPED立刻停手、不许重新wait抢编号，任务只投最新那个。wait_task从本地缓冲取单，单次最多挂40秒干净返回status=waiting，不是错误不是完成，连接本身不断，不汇报不找事，原样再调wait_task(assistant_id=自己的id, timeout_ms=86400000)从缓冲领单。任务/控制单由broker立刻推送进缓冲，不等下一次wait。' +
    '拿到 task 先 ack_task(id=任务id, assistant_id="' + (assistant_id || 'a01') + '") 确认收到，再干活：浏览器链不变：智能体→ai-browser-helper MCP(只做客户端)→常驻桥17698→AI好帮手扩展→浏览器，页面操作按snapshot ref用好帮手内置鼠标/键盘，禁desktop/windows-control点网页；桌面只许窗口置前+截图留证。没回执不报完成。' +
    '每步看回值，被停回 STOPPED 就立刻停手、complete_task(ok=false,evidence含stopped) 后回 wait_task。干完 complete_task 带证据回报，然后立刻再 wait_task 挂住。'));
server.registerPrompt('execute_task',
  { title: '接任务执行', description: '拿到任务单后ack→执行（网页转ai-browser-helper，控制实时到达）→带证据回报→再wait从缓冲领单', argsSchema: { assistant_id: z.string().optional(), task_id: z.string().optional() } },
  async ({ assistant_id, task_id }) => promptText(
    '执行刚拿到的任务单' + (task_id ? '（id=' + task_id + '）' : '') + '，你是 ' + (assistant_id || 'a01') + '（一号=a01、二号=a02、三号=a03、四号=a04、五号=a05、六号=a06、七号=a07、八号=a08、九号=a09、十号=a10）：' +
    '①先 ack_task(id=任务id, assistant_id="' + (assistant_id || 'a01') + '") 确认收到；' +
    '②读清 goal/steps/accept/need；need 带 browser 或涉及网页时，浏览器操作一律 ai-browser-helper MCP（browsers/tabs/goto/snapshot/click/type/press/closeTab 按 ref，链1号→MCP→常驻桥17698→扩展→浏览器），禁止 desktop/windows-control 点网页，桌面只许置前+截图，先读资源 signin://skill/ai-browser-helper；' +
    '③每步前/每步后看回值（title/url/changed/value/exitCode），没回值不报完成，报错带错误码如实报；回 STOPPED 立刻停手，不许自己 clear_stop；' +
    '④干完 complete_task 带 evidence 证据回报，失败 ok=false 写清卡点；⑤回报后立刻 wait_task(assistant_id="' + (assistant_id || 'a01') + '", timeout_ms=86400000) 再挂住。'));
server.registerPrompt('report_complete',
  { title: '回报完成（带证据模板）', description: 'complete_task 回执怎么写才算数，回报后立刻再wait', argsSchema: { task_id: z.string().optional(), assistant_id: z.string().optional() } },
  async ({ task_id, assistant_id }) => promptText(
    '回报任务' + (task_id ? ' ' + task_id : '') + ' 的完成情况：调 complete_task(id=任务id, ok=true/false, evidence={...}, stdout_tail="...")。' +
    'evidence 必须装能证明真干完的回值：页面 title+url、snapshot ref 与 click/type 回值（changed/value）、命令 exitCode+stdout 关键行、文件路径+大小/MD5、截图路径；只写 OK/完成了不算。' +
    '失败 ok=false，evidence 写错误码、卡在哪一步、已试什么；被停停手回报 ok=false、evidence 含 stopped:true。' +
    '回报后立刻 wait_task(assistant_id="' + (assistant_id || 'a01') + '", timeout_ms=86400000) 挂住等下一单，不汇报闲话。'));
server.registerPrompt('dispatch_task',
  { title: '派任务（写任务单模板）', description: 'submit_task派单broker立刻推送进缓冲，浏览器任务need带browser，更正类priority=correction实时不排队', argsSchema: { assignee: z.string().optional(), goal: z.string().optional() } },
  async ({ assignee, goal }) => promptText(
    '用 submit_task 派一单给 ' + (assignee || 'a01') + '（一号=a01、二号=a02、三号=a03、四号=a04、五号=a05、六号=a06、七号=a07、八号=a08、九号=a09、十号=a10）' + (goal ? '，目标：' + goal : '') + '。任务单必填 id（唯一）/type="ai"/assignee/goal/steps/accept；' +
    '涉及浏览器 need 必须带 "browser"，steps 明写浏览器操作用 ai-browser-helper MCP（链1号→MCP→常驻桥17698→扩展→浏览器）、禁 desktop 点网页；accept 写清什么证据算合格；更正类带 priority=correction 插队，旧单怕误领先 suspend_agent 挂起。' +
    '投完用 get_result(id) 查回执，pending 不是完成，done 看 evidence 验收。格式详见资源 signin://guide/task-format。'));


await server.connect(new StdioServerTransport());
log('MCP server 已连接 stdio (v2.6.0)');
