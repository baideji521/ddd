#!/usr/bin/env node
// AI好帮手浏览器 · MCP Server
// AI 客户端开 MCP 即拉起；stdio 传输。本 MCP 只做客户端连常驻桥共享口17698，永不监听17601-17610。
// 链：智能体→ai-browser-helper MCP（只做客户端，永不监听17601-17610）→常驻桥17698（中转/解释）→AI好帮手扩展→浏览器。
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { z } from "zod";
import { Bridge } from "./bridge.js";
import { TaskStore, validateTaskUse, applyPending } from "./tasks.js";
import { guardUploadPaths, recheckUploadIdentity } from "./upload-guard.js";
import { fingerprintOf, writeFingerprint, clearFingerprint, defaultFingerprintPath, detectStaleBridge } from "./lifecycle.js";
import path from "node:path";
import fs from "node:fs";
import { fileURLToPath } from "node:url";
import { checkAgent, stoppedError } from "./stopgate.mjs";

const log = (...a) => process.stderr.write("[AI好帮手浏览器] " + a.join(" ") + "\n");

// MCP 客户端模式不写桥指纹（指纹由常驻桥 bridge-server 写）；FP_FILE 仅保留给协议模式判断。
const FP_FILE = defaultFingerprintPath();
// ABH_PROTOCOL_ONLY=1：只做 MCP 协议验证（initialize/tools/resources/prompts），
// 不监听桥端口 17601-17610/17698、不写指纹、不动任务会话，绝不抢现有桥。
// Cherry 正常启动不带这个变量，行为与以前完全一致。
const PROTOCOL_ONLY = process.env.ABH_PROTOCOL_ONLY === "1";
const CLIENT_ONLY = true; // ABH_CLIENT_ONLY=1 亦同：所有 MCP 实例永不监听17601-17610，只连桥共享口17698
// 架构定版（2026-12-22 Ha）：MCP 只做客户端连常驻桥共享口17698，
// 永不监听17601-17610、永不报端口占用。链：1号→MCP→桥→AI好帮手扩展→浏览器。
// 常驻桥不在时自动拉起 bridge-server.mjs（单实例靠端口绑定，重复拉起自动退出），
// MCP 本身仍不监听任何桥端口。
const bridge = new Bridge({ log });
let _bridgeInfo = null;
if (PROTOCOL_ONLY) {
  log("ABH_PROTOCOL_ONLY=1：协议验证模式，不连桥、不写指纹、不动会话");
} else {
  _bridgeInfo = await bridge.connectClient();
  if (!_bridgeInfo && process.env.ABH_NO_AUTOSTART_BRIDGE !== "1") {
    try {
      const { spawn } = await import("node:child_process");
      const srv = path.join(path.dirname(fileURLToPath(import.meta.url)), "bridge-server.mjs");
      const child = spawn(process.execPath, [srv],
        { detached: true, stdio: "ignore", windowsHide: true });
      child.unref();
      log(`常驻桥不在，已拉起 bridge-server pid=${child.pid}，等它监听共享口17698`);
      for (let i = 0; i < 20 && !_bridgeInfo; i++) {
        await new Promise(r => setTimeout(r, 300));
        _bridgeInfo = await bridge.probeShared();
      }
    } catch (e) { log("拉起常驻桥失败：" + (e.message || e)); }
  }
  if (_bridgeInfo) {
    log(`已接已有桥（客户端模式，只连桥不监听17601-17610）：共享口127.0.0.1:17698${_bridgeInfo.pid ? ` 桥pid=${_bridgeInfo.pid}` : " 桥pid未报(旧版桥)"}，MCP不监听17601-17610，好帮手正常可用`);
  } else {
    log("⚠ 常驻桥共享口17698暂无响应：MCP已是客户端模式在等桥，工具会如实回报；先查 bridge-server/扩展是否活着，不要杀进程");
  }
}
const _cleanup = () => {}; // 客户端模式不写指纹、不占端口，退出无需清理
process.on("exit", _cleanup);
process.on("SIGINT", () => { _cleanup(); process.exit(0); });
process.on("SIGTERM", () => { _cleanup(); process.exit(0); });

// —— MCP instructions v2.4.0（2026-12-22 Ha定整套重写对齐：一号一长连接/实时控制分离/一号~十号，结构 ①是什么/②流程/③逐工具/④禁区/⑤排障，
// 工具数以 tools/list 实测为准 22 常驻 + evaluate 条件开启=23，旧说法已删）——
const ABH_INSTRUCTIONS = [
  "【自动识别·新建编号智能体】Ha 在 Cherry 新建叫「X号」的智能体后不用写配置：常驻 watcher 自动套 instructions/技能/双MCP/登记（a05/a06专用号冲突不覆盖）；新窗口只发编号「X号」就认领（一号=a01…十号=a10），先 tool_search 加载真实存在的 wait_task（不许自己拼工具名），timeout_ms 数字 86400000，立刻 wait_task(assistant_id=aXX, timeout_ms=86400000)；一号一长连接，单次40秒返回 waiting 不是错误，立刻原样再调，不停不汇报不改用 bash。",
  "AI好帮手浏览器 MCP 指令 v2.4.0（2026-12-22 整套重写对齐：一号一长连接+实时控制分离+一号~十号触发+只连桥）",
  "",
  "① 这是什么 / 什么时候必须用它",
  "- 这是操控 Ha 真实浏览器的 MCP（ai-browser-helper）：开网页、切标签、点按钮、填表单、读页面，一律用它。",
  "- 架构链（Ha定版）：智能体→ai-browser-helper MCP（只做客户端，永不监听17601-17610）→常驻桥17698（中转/解释）→AI好帮手扩展→浏览器。MCP 永不监听17601-17610（那是桥接扩展的口），只连桥共享口17698；看到「已接已有桥/客户端模式」就是正常可用，不许说好帮手坏了、不许杀桥进程。",
  "- 两个中转别混：签到中继MCP（signin-hub-mcp-relay）是任务中转，管 wait_task/ack_task/complete_task 接单回执；桥是浏览器中转/解释，管把 MCP 的网页命令经扩展送到浏览器。接单走任务中转，点网页走桥。",
  "- 它用内置鼠标/键盘操作页面，不抢 Ha 的真鼠标；Ha 可以同时用电脑，你操作哪个标签就切到哪个、窗口置前让他实时看见。",
  "- 只要任务涉及网页页面操作（哪怕任务单没写清），就用本 MCP，不要改用电脑控制。桌面控制只许两件事：把窗口置前给 Ha 看、桌面截图留证。",
  "- 工具数以实测为准：22 个常驻工具（见③逐个名单）；evaluate 仅 ABH_ENABLE_EVALUATE=1 时另行注册，开启时共 23 个。没看到 evaluate 就不要硬找，用 snapshot/inspect/debug。",
  "- 细节在 resources（技能全文/铁律/22工具参数速查/AutoDL流程/中继配合，共5份），常用任务模板在 prompts（共5个）；接浏览器任务前先读对应那份。",
  "- 编号触发（写死，一号~十号）：新窗口只发单独一句「一号/二号/三号/四号/五号/六号/七号/八号/九号/十号」（认「X 号」带空格、1号-10号写法），或「你是一号」「打开MCP」「打开那个MCP」，就是认领身份立刻接单：映射一号/1号=a01、二号/2号=a02、三号/3号=a03、四号/4号=a04、五号/5号=a05、六号/6号=a06、七号/7号=a07、八号/8号=a08、九号/9号=a09、十号/10号=a10（打开MCP没喊号用默认a01；新建编号 watcher 自动套模板，a05/a06专用号冲突不覆盖）。不反问、不寒暄、不让 Ha 补参数：先 tool_search 搜 wait_task 加载，只许调工具列表里真实存在的 wait_task（名字形如 mcp__<服务器id>__wait_task），不许自己拼工具名；timeout_ms 必须是数字 86400000 不是字符串；立刻 wait_task(assistant_id=\"aXX\", timeout_ms=86400000) 等任务（aXX 换成认领编号）。",
  "- 一号一长连接（定版）：签到中继 MCP 进程内每号一条常驻连接注册 broker，10秒心跳、任务缓冲、自动重连，连接不断。wait_task 从缓冲取单，单次40秒干净返回 status=waiting 不是错误：立刻原样再调 wait_task 继续挂住，不许停、不许汇报、不许轮询、不许改用 bash 跑 wait.py、不许自己找别的路子。拿到任务先 ack_task，再干活；做完 complete_task 带证据，失败也 complete 回错误码，然后立刻再 wait_task。忙时 stop/更正/查状态经实时控制分离立刻到达，不等当前 wait 返回。",
  "",
  "② 标准流程（每步都要有回执，没回执不许报完成）",
  "1. browsers{} 选目标浏览器 → tabs{} 选标签 tabId；要去新网址用 goto{url,newTab:true}，跳已有标签用 goto{tabId,url}。goto 回 title+url 才算打开。",
  "2. snapshot{tabId,allFrames:true} 拿元素编号 ref（allFrames 含 iframe 里的弹窗/登录框/支付框）；只按最新 ref 操作，不猜坐标。",
  "3. 按 ref 操作：click 点 / type 填 / press 按键 / select 选 / scroll 滚 / upload 传文件。click 尽量带 expect{文字/url/标题/选择器}，让回值直接判定达没达到预期。",
  "4. 操作后立刻再 snapshot 或 inspect 复核结果（页面变了、值填对了、状态到了），拿回执证据汇报：标题、url、ref、回值关键字段。只回 OK 不算干完。",
  "通用参数：browserId 只有一个浏览器在线时可省；taskId 是 task start 返回的，带上就锁死浏览器+标签并自动记步骤。",
  "",
  "③ 每个工具：一句话干嘛 + 返回什么 + 返回后下一步",
  "1. browsers{}：列在线浏览器；返回名字/id/端口；下一步选定目标，后续带 browserId（只有一个可省）。",
  "2. tabs{}：列目标浏览器的标签页；返回每页 tabId/标题/url/是否当前；下一步选 tabId 并切到该标签置前，没有目标页就 goto 新开。",
  "3. goto{url,tabId?,newTab?}：导航到网址（newTab=true 新开，跳已有标签必须带 tabId）；返回 title+url；下一步 snapshot 拿编号，不要凭网址猜页面内容。",
  "4. snapshot{tabId?,allFrames?,mode?,query?,limit?,offset?,token?}：拿页面编号快照，操作前必取；返回带 ref 编号的元素清单+token/generation，mode=interactive 省 token、query 按文字筛、返回 nextOffset 时用同 token+offset 翻页；下一步按 ref 操作。ref 只认最新一份快照，页面一变旧 ref 作废。",
  "5. click{ref,expect?,allowDangerous?}：按最新 ref 点击，点前校验元素身份/可见/遮挡；返回 change（url/标题/正文变化）和 expect 判定；下一步 snapshot/inspect 复核。返回 needsConfirm=危险按钮，先问 Ha，确认后才带 allowDangerous=true；返回 stale=编号过期，重新 snapshot 拿新 ref。",
  "6. type{ref,text,clear?}：按 ref 给输入框打字，clear=true 先清空；返回回读的 value；下一步核对 value 对不对，要提交再 press Enter 或 click 提交按钮。",
  "7. press{key,tabId?}：发按键如 Enter/Tab/Control+A（并行多标签必带 tabId；Control+W 会真关当前标签）；返回按键结果；下一步 snapshot 复核页面反应。",
  "8. closeTab{tabId?}：真关标签页（不带=当前被操控标签）；返回关闭结果；下一步 tabs 确认已关、选下一个目标。",
  "9. scroll{deltaY,deltaX?,tabId?}：滚动页面，deltaY 正向下、负向上；返回滚动结果；下一步重新 snapshot 看新露出的元素（可见元素变了，旧 ref 不要再用）。",
  "10. select{ref,value}：按 ref 给下拉框选项；返回选择结果；下一步 snapshot 复核选中值。",
  "11. upload{files[],mode?,pendingId?,backendNodeId?,expect?}：上传本地文件，默认走 file_chooser pending 校验流程，mode=direct 经桥给 file input 塞文件（backendNodeId 从 snapshot 拿）；返回校验/复核结果和 expect 判定；下一步 snapshot 复核页面收到文件。返回 errorCode=not_allowed=路径不在允许目录，换允许目录里的真实文件，不要绕。",
  "12. wait{kind?,text?,selector?,types?,sinceSeq?}：等页面就绪，kind=text 等文字/选择器（默认），kind=event 等浏览器事件（新标签/下载/弹窗/登录/验证码等），kind=events 查事件队列；返回是否等到，事件类带 nextSeq 续等；下一步 snapshot/inspect 确认状态，别干等也别乱点。",
  "13. inspect{kind?,tabId?,selector?}：只读查看，kind=text 页面全文（默认，读长文/核对余额状态用它）、console 控制台+网络、downloads 下载记录、blocked 屏蔽状态、lock 会话锁；返回对应原文/记录；下一步按原文证据汇报，没读到就说没读到，不许猜数字。",
  "14. pending{action?,pendingId?,accept?,promptText?,userConfirmed?}：处理阻塞关卡，action=list 查阻塞项（默认，dialog/file_chooser/external_protocol）、dialog 处理 JS 弹窗（accept=true/false）、resolve 结算（复探通过才清）；写动作被挡返回 errorCode=user_action_required 时先来这里 list 看清是什么挡的，处理完再重新 snapshot 继续，不要反复重试被挡的动作。",
  "15. task{action?,taskId?,tabId?,goal?,answer?,result?,status?}：任务会话托管，action=start 开会话绑浏览器+标签（goal 一句话）、status 查状态/步骤、resume 从等待恢复、complete 结束；start 返回 taskId，之后其它工具带 taskId 自动记步骤，同一标签同时只允许一个 active 任务；返回 errorCode=task_reject=浏览器/标签和会话对不上，先 task status 查清，不要换标签硬干。",
  "16. ai_chat{provider,message,files?,pickIndex?}：经桥控制网页AI：链条智能体→ai-browser-helper MCP（只做客户端，永不监听17601-17610）→常驻桥17698（中转/解释）→AI好帮手扩展→浏览器，在浏览器里的 Gemini/DeepSeek 页面按站点配方发消息/传文件取回复JSON，发送键由配方管；返回 needPick=true 时带 candidates 候选，选一个用 pickIndex 重调，不要自己乱点发送键。",
  "17. block{categories[],mode?,tabId?}：按资源类型屏蔽/恢复（images/media/fonts/styles/scripts/xhr/other，categories=[] 全部恢复，mode=url 默认、fetch 精确拦）；返回屏蔽状态；下一步 inspect{kind:\"blocked\"} 核对，或继续 snapshot 干活；用完记得恢复。",
  "18. pause_status{}：查紧急暂停状态；返回是否暂停中；下一步：暂停中就停手等 Ha，正常才继续操作。写动作莫名被拒时先查它。",
  "19. pause{}：暂停当前控制（实时控制分离，stop 立刻到达；只停当前，不锁后续，新任务自动恢复）；返回暂停结果；下一步停手汇报，不要继续发动作。",
  "20. resume{}：恢复控制、解开暂停（被 STOPPED 停住时不许自己 clear/resume 解停）；返回恢复结果；下一步先 tabs+snapshot 重新确认页面状态再继续，不要接着旧 ref 干。",
  "21. debug{op,params?,tabId?}：调试/救场全集，日常不用；op=screenshot/dialog/console/network/network_intercept/evaluate/cookies_export/cookies_import/cookies_delete/storage/downloads/hover/drag/rightclick/dblclick/emulate，参数放 params；返回对应调试数据；下一步回到 snapshot 复核页面。普通点填不要绕道 debug，更不要用它的截图冒充桌面截图。",
  "22. admin{action?,tabId?,reason?,guid?}：救场管理，action=reload 重载扩展、reconnect 重挂调试器、lock_heartbeat/force_unlock/release_lock 锁管理、cancel_download 取消下载、evaluate_config 查 evaluate 开关；返回执行结果；下一步 browsers/tabs/snapshot 确认恢复。force_unlock/reload 前先报 Ha，不要自作主张。",
  "- evaluate{tabId?,expression,origin?}（条件工具，第23个）：在页面执行 JS，仅 ABH_ENABLE_EVALUATE=1 时注册，受域名白名单约束；返回执行结果（自动截断）；没有这个工具就别硬找、别报错，用 snapshot/inspect/debug 完成任务。",
  "错误码速记：ok:false 先看 error 原文和 errorCode/nextAction，按它说的下一步做；stale=重新 snapshot；needsConfirm=先问 Ha；user_action_required=先 pending list；task_reject=先 task status；not_allowed=换允许路径。看不懂就把回值原文报给 Ha，不要自己编原因。",
  "",
  "④ 停手闸门（Ha定，叫停必须实时）",
  "- 实时控制分离+stopgate三层（Ha定，叫停必须实时）：忙时 stop/更正/查状态立刻到达，STOP 进缓冲最前优先投递。好帮手工具每步前/执行中查停，被停直接回 code=STOPPED、动作不落地；看到 STOPPED 立刻停手，不许再调任何手脚工具、不许自己 clear/resume 解停、不许换电脑控制绕过去。",
  "- STOPPED 后动作：手上有已 ack 的任务就 complete_task(ok=false, evidence={stopped:true}) 回报，然后立刻 wait_task(自己的id, timeout_ms=86400000) 挂住等新指令；停着时只领 STOP，普通单/更正单扣住不投递；停只停当前任务不锁死，新任务自动恢复。",
  "- 每步前/每步后都要看回值里有没有 STOPPED/中断信号，长任务不许连做几十步不回头；每完成一步关键动作就核对回值再下一步。",
  "- 工具可带 agent_id（默认本进程身份 a01，一号不用填；二号~十号带自己的 a02~a10）；冒充别人 id 绕闸门是违规，闸门按进程默认身份也拦。",
  "",
  "⑤ 禁区（Ha定，违反就是干错）",
  "- 禁止用 windows-control/desktop 点网页（电脑控制一律不许点页面），禁止坐标点页面、禁止 desktop.click/key 打页面；网页操作只用本 MCP 的 ref。",
  "- 不反复桌面截图看页面：看页面用 snapshot/inspect，桌面截图只在需要留证时用执行器桌面截图。",
  "- 不用好帮手截图冒充桌面截图（snapshot mode=screenshot、debug op=screenshot 都不是桌面截图）；这条只限截图，不是禁用好帮手。",
  "- Ha 关掉的浏览器/标签不自作主张重开；没有浏览器在线就报 Ha，等他指令。",
  "- 同一动作不重复发：没确认上一动作结果前不许重发点击/输入/发送；断线重连后先 snapshot 确认状态，不把同一句话再发一遍。",
  "- 危险按钮（needsConfirm）、付费/开机/充值、删东西：先问 Ha，批准了才做。密码、验证码、滑块、UAC 由 Ha 本人操作，你停手让出画面。",
  "- 密钥/密码/私钥不进聊天、不写明文文件；页面上读到也不要复述。",
  "",
  "⑥ 出问题怎么办（按顺序，别乱杀、别乱点）",
  "- 桥连接：MCP 只连常驻桥共享口17698（客户端模式），永不监听17601-17610。日志/browsers写「已接已有桥」=正常；browsers 为空先等扩展重连约15秒再查，仍空报 Ha，不许杀桥进程、不许改用电脑控制。",
  "- 元素找不到/ref 对不上：先重新 snapshot{allFrames:true}（弹窗/登录框常在 iframe 里），还找不到就 scroll 后再 snapshot，或 snapshot mode=interactive+query 按文字筛；禁止拿旧 ref 重试，禁止改坐标点。",
  "- 页面没加载完/状态没到：用 wait{kind:\"text\",text:\"期望文字\"} 等，或 inspect{kind:\"text\"} 读全文判状态；等不到就把页面原文报 Ha，不要连点刷新乱试。",
  "- 写动作被挡：pending{action:\"list\"} 看阻塞（JS 弹窗用 pending dialog 处理），同时 pause_status 查是否暂停中；处理完重新 snapshot 再继续。",
  "- 页面在后台/最小化被拒派发：把标签切到前台、窗口置前再操作，不要用 allowHidden 硬发。",
  "- 标签被锁/两个客户端抢：inspect{kind:\"lock\"} 查谁占着，报 Ha；admin force_unlock 只在 Ha 批准后用。",
  "- 扩展没反应/掉线：先 browsers/tabs 确认在线状态，报 Ha 后再用 admin reconnect/reload 救场；恢复后重新 snapshot，不要接着旧状态干。",
  "- 以上都解决不了：停手，把工具名、参数要点、回值原文（error/errorCode）报给 Ha，等指令；不许改用电脑控制硬干，不许没回执报完成。",
].join("\n");

const server = new McpServer(
  { name: "ai-browser-helper", version: "2.4.0" },
  { instructions: ABH_INSTRUCTIONS }
);

// 任务会话托管（Muse 第 2 项）：存 mcp-bridge/.data/sessions.json（原子写 + 24h TTL）
const DATA_DIR = path.join(path.dirname(fileURLToPath(import.meta.url)), ".data");
const taskStore = new TaskStore({ file: path.join(DATA_DIR, "sessions.json") });

// 小桥重启：上次没结算的 pending（pending/resolving）一律标 interrupted（Muse 3）——
// 不自动执行默认动作，等扩展重新 hello 后复探再决定。
(function markInterruptedAfterRestart() {
  if (PROTOCOL_ONLY) return; // 协议验证模式不动会话文件
  let changed = 0;
  for (const t of taskStore.list()) {
    const p = t.pendingAction;
    if (p && (p.status === "pending" || p.status === "resolving")) {
      p.status = "interrupted"; p.updatedAt = Date.now(); changed += 1;
      if (t.status === "waiting_user") t.status = "waiting_user";   // 保持 waiting_user 等人处理
    }
  }
  if (changed) { try { taskStore.save(); } catch {} }
})();

// 扩展发来的 pending_sync：按 pendingId + version 幂等写进权威存储
bridge.onPendingSync = (msg) => {
  try {
    const all = taskStore.list();
    const task = msg.taskId ? taskStore.get(msg.taskId) : all.find((t) => t.pendingAction?.pendingId === msg.pending?.pendingId);
    if (!task) return;
    const r = applyPending(task, { op: msg.op || "upsert", pending: msg.pending || null,
      pendingId: msg.pendingId || msg.pending?.pendingId, version: msg.version ?? null,
      status: msg.status || "", resolution: msg.resolution || null });
    if (r.applied) taskStore.save();
  } catch {}
};

// 带 taskId 的工具调用包装：先校验浏览器/标签一致，再把步骤摘要 append 到会话（不含页面全文/输入内容）。
// 不带 taskId 时保持旧行为（完全兼容）。task_* 四个工具自己管状态，不走校验。
const TASK_SELF = new Set(["task", "task_start", "task_status", "task_resume", "task_complete"]);

// 当前正在执行的 taskId：handler 里的 call/callWithToken 会把它带进 bridge 参数，
// 让扩展知道这个命令属于哪个任务（pending_sync 才能落到正确的 task 上）。
let ACTIVE_TASK_ID = "";

async function runWithTask(name, args, handler) {
  const taskId = args && args.taskId;
  if (taskId && !TASK_SELF.has(name)) {
    const task = taskStore.get(taskId);
    const bad = validateTaskUse(task, { browserId: args.browserId, tabId: args.tabId });
    if (bad) return text({ ok: false, error: bad, taskId, errorCode: "task_reject" });
  }
  const prevTask = ACTIVE_TASK_ID;
  ACTIVE_TASK_ID = (taskId && !TASK_SELF.has(name)) ? String(taskId) : prevTask;
  let res;
  try { res = await handler(args); } finally { ACTIVE_TASK_ID = prevTask; }
  if (taskId && !TASK_SELF.has(name)) {
    let obj = null;
    try { obj = JSON.parse((res?.content || []).filter((x) => x.type === "text").map((x) => x.text).join("")); } catch {}
    if (obj) {
      const ok = obj.ok !== false;
      taskStore.addStep(taskId, {
        tool: name, ok,
        errorCode: obj.errorCode || "",
        url: (obj.change && obj.change.url && obj.change.url.after) || obj.url || "",
        title: (obj.change && obj.change.title && obj.change.title.after) || "",
      });
      if (name === "snapshot" && obj.ok && obj.token) {
        taskStore.noteSnapshot(taskId, {
          generation: obj.generation ?? null, tabId: obj.tabId ?? null,
          url: (obj.frames && obj.frames[0] && obj.frames[0].url) || "", takenAt: Date.now(),
        });
      }
      if (name === "click" && obj.needsConfirm) {
        taskStore.ask(taskId, { type: "confirm", prompt: String(obj.error || ""), options: ["confirm", "cancel"] });
      }
    }
  }
  return res;
}

// 工具定义表：下面每个 registerTool 只登记 handler，不直接暴露给模型。
// 文件末尾按工具面（22 个常驻 + evaluate 条件开启 = 最多 23 个）统一注册；旧名仅 ABH_LEGACY_TOOLS=1 时别名注册。
// cdp 原始入口只登记不注册（安全：不进工具面，bridge command 层保留）。
const _register = server.registerTool.bind(server);
const REGISTRY = new Map();
const registerTool = (name, def, handler) => REGISTRY.set(name, { def, handler });


const text = (obj) => ({ content: [{ type: "text", text: JSON.stringify(obj, null, 2) }] });
// 会话锁的持有者身份：每个 MCP 进程一个（两个客户端就是两个进程）
const CLIENT_ID = `mcp-${process.pid}-${Date.now().toString(36)}`;
// 连接身份：fencing 用。每把锁绑定 owner+connection+lockId，旧连接的延迟 close 不会误删新锁。
const CONNECTION_ID = `ws-${process.pid}-${Math.random().toString(36).slice(2, 10)}`;
// 最近一次 goto/open 的域名，evaluate 不传 origin 时用
let EVAL_ORIGIN = "";
const rememberOrigin = (url) => { try { EVAL_ORIGIN = new URL(url).hostname.toLowerCase(); } catch {} };
// 每个 tab 当前持有的 lockId（从写操作的返回里更新）
const heldLock = new Map(); // tabId -> lockId
const baseParams = (p = {}) => ({ client: p.agent_id ? CLIENT_ID + ":" + p.agent_id : CLIENT_ID, connection: CONNECTION_ID, ...p });  // ABH-PARALLEL-20261223 每号独立锁身份
const call = async (action, params, browserId) => {
  try {
    const withTask = (params && params.taskId) ? params : (ACTIVE_TASK_ID ? { ...params, taskId: ACTIVE_TASK_ID } : params);
    const raw = await bridge.command(browserId, action, baseParams(withTask));  // ABH-PARALLEL agent_id随params透传
    // 记住写操作拿到的 lockId（fencing token），供心跳/释放用
    if (raw?.lockId && params?.tabId != null) heldLock.set(params.tabId, raw.lockId);
    return text(raw);
  } catch (e) { return text({ ok: false, error: e.message }); }
};

// 记住每个浏览器最新一份快照的 token：click/type/select 没带 token 时用它，
// 必要时自动补一份快照（AI 不必手动传 token，SW 休眠后也能自愈）。
const latestToken = new Map(); // browserId|tabId -> { token, tabId }
const tokenKey = (browserId, tabId, agentId) => `${browserId || ""}|${agentId || ""}|${tabId ?? ""}`;  // ABH-PARALLEL 快照token按号隔离
async function ensureToken(browserId, tabId, agentId) {
  const key = tokenKey(browserId, tabId, agentId);
  if (latestToken.has(key)) return latestToken.get(key);
  const r = await bridge.command(browserId, "snapshot", tabId === undefined ? { agent_id: agentId } : { tabId, agent_id: agentId });
  if (r?.ok && r.token) {
    latestToken.set(key, { token: r.token, tabId: r.tabId ?? tabId });
    return latestToken.get(key);
  }
  return null;
}
async function callWithToken(action, params, browserId) {
  try {
    if (!params.token) {
      const t = await ensureToken(browserId, params.tabId, params.agent_id);
      if (t) params = { ...params, token: t.token };
    }
    const withTask = params.taskId ? params : (ACTIVE_TASK_ID ? { ...params, taskId: ACTIVE_TASK_ID } : params);
    const res = await bridge.command(browserId, action, baseParams(withTask));  // ABH-PARALLEL
    // 快照过期绝不自动重试：新快照里同一个 ref 很可能已经是别的元素，
    // 拿旧编号在新页面上重点正是点错的根源。清掉缓存，让 AI 重新 snapshot 选编号。
    if (!res.ok && (res.stale || /已过期|已被更新/.test(res.error || ""))) {
      latestToken.delete(tokenKey(browserId, params.tabId, params.agent_id));
      return text({ ...res, stale: true,
        next: "重新调用 snapshot 拿新编号，再按新编号操作；不要用旧 ref 重试" });
    }
    return text(res);
  } catch (e) { return text({ ok: false, error: e.message }); }
}
const B = {
  browserId: z.string().optional().describe("目标浏览器 id；只有一个在线时可省略"),
  taskId: z.string().optional().describe("可选：任务会话 id（task action=start 返回）。带上就锁死浏览器+标签并自动记步骤"),
  agent_id: z.string().optional().describe("可选：智能体编号如 a01（一号=a01…十号=a10）；不填用本进程默认身份。停手闸门按此查，被停回 STOPPED"),
};

registerTool("set_file", {
  description: "给页面的 file input 塞本地文件（真实文件选择器的底层等价）。backendNodeId 从 snapshot 里拿。",
  inputSchema: {
    ...B, tabId: z.number().int().optional(),
    backendNodeId: z.number().int().describe("file input 的 backendNodeId"),
    files: z.array(z.union([z.string(), z.object({ path: z.string() })])).describe("本地文件路径列表"),
  },
}, async ({ browserId, tabId, backendNodeId, files }) =>
  call("set_file", { tabId, backendNodeId, files }, browserId));

registerTool("downloads", {
  description: "查最近的下载记录（状态/文件名/大小）。默认不给完整本机路径（隐私）；要路径传 fullPath=true 或给 allowedDirs。",
  inputSchema: { ...B, fullPath: z.boolean().optional(), allowedDirs: z.array(z.string()).optional() },
}, async ({ browserId, fullPath, allowedDirs }) => call("downloads", { fullPath, allowedDirs }, browserId));

registerTool("cancel_download", {
  description: "取消一个下载（guid 从 downloads 里拿）。",
  inputSchema: { ...B, guid: z.string() },
}, async ({ browserId, guid }) => call("cancel_download", { guid }, browserId));

registerTool("reconnect_debugger", {
  description: "CDP 会话救场：掉线后重新附加调试器。传 tabId 只重挂一个，不传则恢复所有已知标签。",
  inputSchema: { ...B, tabId: z.number().int().optional() },
}, async ({ browserId, tabId }) => call("reconnect_debugger", { tabId }, browserId));

registerTool("lock_status", {
  description: "查当前哪些标签被占着（会话锁）。同一标签只允许一个客户端写操作，防两个 AI 同时操作乱掉。",
  inputSchema: B,
}, async ({ browserId }) => {
  const res = await bridge.command(browserId, "lock_status", {});
  return text({ ...res, myClientId: CLIENT_ID, connectionId: CONNECTION_ID });
});

registerTool("lock_heartbeat", {
  description: "会话锁心跳：每 30s 调一次，给持有的锁续期。必须 owner+connection+lockId 匹配（旧心跳会被忽略）。",
  inputSchema: { ...B, tabId: z.number().int().optional() },
}, async ({ browserId, tabId }) => {
  const res = await bridge.command(browserId, "lock_heartbeat",
    baseParams({ tabId, lockId: (tabId != null && heldLock.get(tabId)) || "" }));
  return text(res);
});

registerTool("force_unlock", {
  description: "管理级：强制释放某个标签的锁（客户端崩溃锁死时用）。仅本地，会记录原因。",
  inputSchema: { ...B, tabId: z.number().int().optional(), reason: z.string().optional() },
}, async ({ browserId, tabId, reason }) => {
  const res = await bridge.command(browserId, "force_unlock", baseParams({ tabId, reason }));
  if (tabId != null) heldLock.delete(tabId);
  return text(res);
});

registerTool("release_lock", {
  description: "主动释放自己持有的会话锁（不释放的话，2 分钟自动过期）。",
  inputSchema: { ...B, tabId: z.number().int().optional() },
}, async ({ browserId, tabId }) => {
  const res = await bridge.command(browserId, "release_lock",
    baseParams({ tabId, lockId: (tabId != null && heldLock.get(tabId)) || "" }));
  if (res?.ok && tabId != null) heldLock.delete(tabId);
  return text(res);
});

registerTool("browsers", {
  description: "列出在线的 AI好帮手浏览器（名字/id/端口）。每次操作前先确认目标。",
  inputSchema: {},
}, async () => text({ ok: true, browsers: await bridge.listBrowsersShared(), ...bridge.bridgeInfo(), note: bridge.sharedClient ? "已接已有桥(客户端模式)，好帮手正常可用" : undefined }));

registerTool("tabs", {
  description: "列出目标浏览器的标签页。",
  inputSchema: B,
}, async ({ browserId, agent_id }) => call("tabs", { agent_id }, browserId));  // ABH-PARALLEL

registerTool("open", {
  description: "新开一个标签页并导航到 URL。",
  inputSchema: { ...B, url: z.string().url().describe("要打开的网址"), background: z.boolean().optional() },
}, async ({ browserId, url, agent_id, background }) => { rememberOrigin(url); return call("open", { url, agent_id, background }, browserId); });

registerTool("goto", {
  description: "把当前被操控的标签导航到 URL。",
  inputSchema: { ...B, tabId: z.number().int(), url: z.string().url(), background: z.boolean().optional() },
}, async ({ browserId, tabId, url, agent_id, background }) => { rememberOrigin(url); return call("goto", { tabId, url, agent_id, background }, browserId); });  // ABH-PARALLEL

registerTool("snapshot", {
  description: "拿当前页面的编号快照（可交互元素+文本结构，带 generation）。操作前先 snapshot，AI 按编号选元素，不猜坐标。页面导航/SPA 路由后旧编号自动作废。返回 nextOffset 时用同一个 token + offset 翻页。iframe 内容（cookie 弹窗/支付框/登录框）要用 allFrames=true。",
  inputSchema: {
    ...B, tabId: z.number().int().optional(),
    limit: z.number().int().optional().describe("每页多少项（默认 120）"),
    offset: z.number().int().optional().describe("从第几项开始（翻页用，配 token）"),
    token: z.string().optional().describe("翻页时传上一页返回的 token"),
    onlyVisible: z.boolean().optional().describe("默认 true：只返回视口内可见元素（AI 只看眼前，不被截断误导）；false=全量"),
    allFrames: z.boolean().optional().describe("true=把 iframe 里的元素也收进来（默认只看主文档）"),
    mode: z.enum(["full", "interactive", "diff", "visual"]).optional()
      .describe("默认 full（全部节点+分页）。interactive=只留可交互+关键文本（省 token，AI 日常用）；diff=与上次相比的 added/removed/changed；visual=附带是否建议看截图的判断"),
    query: z.string().optional().describe("interactive 模式下按关键词筛（名称/角色/值）"),
    max: z.number().int().optional().describe("interactive 模式里 name/value 截短到多少字（默认 60）"),
  },
}, async ({ browserId, tabId, limit, offset, token, onlyVisible, allFrames, mode, query, max, agent_id }) => {  // ABH-PARALLEL
  // 翻页：带 token + offset 时不再重新取树，同一份快照切页（ref 不会变）
  if (token && offset !== undefined) {
    const res = await bridge.command(browserId, "snapshot", { tabId, limit, offset, token, agent_id });
    return text(res);
  }
  const args = { limit: limit ?? 40, offset, onlyVisible, allFrames, mode: mode ?? "interactive", query, max: max ?? 40 };
  const res = await bridge.command(browserId, "snapshot", tabId === undefined ? { ...args, agent_id } : { tabId, ...args, agent_id });
  if (res?.ok && res.token) {
    latestToken.set(tokenKey(browserId, res.tabId ?? tabId, agent_id), { token: res.token, tabId: res.tabId ?? tabId });  // ABH-PARALLEL 不再写全局undefined键串号
  }
  return text(res);
});

registerTool("screenshot", {
  description: "截图当前页面。默认返回图片；toFile=true 则落盘到浏览器下载目录并返回文件名+字节数（大图/通道不支持图片时用这个，不会把stdio撑爆）。",
  inputSchema: {
    ...B, tabId: z.number().int().optional(), fullPage: z.boolean().optional(),
    toFile: z.boolean().optional().describe("落盘成文件，只返回文件名和字节数"),
    filename: z.string().optional().describe("落盘时的文件名（默认 abh-shot-<时间>.png）"),
  },
}, async ({ browserId, tabId, fullPage, toFile, filename }) => {
  try {
    const res = await bridge.command(browserId, "screenshot", { tabId, fullPage, toFile, filename }, 60000);
    if (!res?.ok) return text({ ok: false, error: res?.error || "截图失败" });
    if (toFile) return text(res);
    if (!res.base64) return text({ ok: false, error: "截图返回空数据" });
    return { content: [{ type: "image", data: res.base64, mimeType: "image/png" }] };
  } catch (e) { return text({ ok: false, error: e.message }); }
});

registerTool("click", {
  description: "按最新快照编号点击元素（含 iframe 内元素，坐标自动换算到主视口）。点前校验 generation/可见/遮挡/元素身份，点后复核页面变化并返回 change（URL/标题/正文变化）与 expect 判定（传 expect 则给你达没达预期）。返回 stale 时重新 snapshot 选新编号，禁止旧编号重试。危险按钮返回 needsConfirm，用户确认后才带 allowDangerous=true。",
  inputSchema: {
    ...B, ref: z.number().int().describe("snapshot 里的编号"), token: z.string().optional(), tabId: z.number().int().optional(), background: z.boolean().optional(),
    allowDangerous: z.boolean().optional().describe("确认要点这个危险按钮（默认 false）"),
    expect: z.object({ text: z.string().optional(), url: z.string().optional(),
      title: z.string().optional(), selector: z.string().optional() }).optional()
      .describe("可选：点完希望看到的（页面文字/URL/标题/选择器），工具会直接告诉你达没达到"),
    waitMs: z.number().int().optional().describe("可选：等 expect 达成的总时限（默认 5000ms）"),
    allowHidden: z.boolean().optional(), tabId: z.number().int().optional(), background: z.boolean().optional(),
  },
}, async ({ browserId, ref, token, allowDangerous, expect, waitMs, allowHidden, tabId, agent_id, background }) =>
  callWithToken("click", { ref, token, allowDangerous, expect, waitMs, allowHidden, tabId, agent_id, background }, browserId));  // ABH-PARALLEL

registerTool("type", {
  description: "按快照编号给元素输入文字。",
  inputSchema: { ...B, ref: z.number().int(), text: z.string(), clear: z.boolean().optional(), token: z.string().optional(),
    allowHidden: z.boolean().optional() },
}, async ({ browserId, ref, text: text_, clear, token, allowHidden, tabId, agent_id, background }) => callWithToken("type", { ref, text: text_, clear, token, allowHidden, tabId, agent_id, background }, browserId));

registerTool("closeTab", {
  description: "关闭指定标签页（不带 tabId 关当前被操控标签）。真关，不是发 Control+W。",
  inputSchema: { ...B, tabId: z.number().int().optional() },
}, async ({ browserId, tabId, agent_id }) => call("close_tab", { tabId, agent_id }, browserId));

registerTool("press", {
  description: "发送键盘按键，如 Enter、Tab、Ctrl+A。可带 tabId 指定打到哪个标签页（不带=当前被操控的标签）——并行操作多个标签时必带。",
  inputSchema: { ...B, key: z.string().describe("如 Enter 或 Control+A"), tabId: z.number().int().optional().describe("可选：打到这个标签页（不带=当前标签）"),
    allowHidden: z.boolean().optional() },
}, async ({ browserId, key, tabId, allowHidden, agent_id, background }) => call("press", { key, tabId, allowHidden, agent_id, background }, browserId));

registerTool("scroll", {
  description: "滚动页面。deltaY 正数向下，负数向上。可带 tabId 指定滚哪个标签页。",
  inputSchema: { ...B, deltaY: z.number(), deltaX: z.number().optional(), tabId: z.number().int().optional(),
    allowHidden: z.boolean().optional() },
}, async ({ browserId, deltaY, deltaX, tabId, allowHidden, agent_id, background }) => call("scroll", { deltaY, deltaX, tabId, allowHidden, agent_id, background }, browserId));

registerTool("select", {
  description: "按快照编号给 select 元素选项。",
  inputSchema: { ...B, ref: z.number().int(), value: z.string(), token: z.string().optional() },
}, async ({ browserId, ref, value, token, tabId, agent_id }) => callWithToken("select", { ref, value, token, tabId, agent_id }, browserId));

registerTool("wait_for", {
  description: "等待页面出现某段文字或某个选择器。",
  inputSchema: { ...B, text: z.string().optional(), selector: z.string().optional(), timeoutMs: z.number().optional() },
}, async ({ browserId, text, selector, timeoutMs }) => call("wait_for", { text, selector, timeoutMs }, browserId));

registerTool("wait_event", {
  description: "等一个浏览器事件（新标签/下载/弹窗/登录/验证码/报错…）。队列里已有匹配事件立即返回；否则等到 timeoutMs。返回 {ok,event,nextSeq} 或 {ok:false,timedOut:true,nextSeq}。用 nextSeq 续等。",
  inputSchema: {
    ...B,
    types: z.array(z.string()).optional().describe("事件类型：tab_created/download_started/download_completed/dialog/file_chooser/console_error/network_error/login_required/captcha/payment_required/navigation"),
    timeoutMs: z.number().int().optional().describe("等多久（默认 15000，最大 120000）"),
    sinceSeq: z.number().int().optional().describe("从哪个序号之后开始找（上次返回的 nextSeq）"),
    predicate: z.object({ urlIncludes: z.string().optional(), filenameIncludes: z.string().optional(), textIncludes: z.string().optional() }).optional(),
  },
}, async ({ browserId, types, timeoutMs, sinceSeq, predicate }) =>
  call("wait_event", { types, timeoutMs, sinceSeq, predicate }, browserId));

registerTool("events", {
  description: "查最近的事件队列（tab_created / dialog / download_* / console_error / network_error / login_required / captcha / payment_required / navigation）。",
  inputSchema: { ...B, sinceSeq: z.number().int().optional(), allTabs: z.boolean().optional() },
}, async ({ browserId, sinceSeq, allTabs }) => call("events", { sinceSeq, allTabs }, browserId));

registerTool("reload_extension", {
  description: "让扩展自我重载（chrome.runtime.reload）——改了代码/需要重新加载扩展时用，不用手动到 chrome://extensions 点刷新。重载后几秒内会自动重新连上。",
  inputSchema: B,
}, async ({ browserId }) => {
  const res = await bridge.command(browserId, "reload_extension", {}, 10000);
  return text(res);
});

registerTool("page_text", {
  description: "一次拿页面全文（比逐页 snapshot 快得多，适合读长文章/长回复）。可选 selector 限定区域；maxLength 控制返回上限。",
  inputSchema: {
    ...B, tabId: z.number().int().optional(),
    selector: z.string().optional().describe("只看某个元素里的文本（CSS 选择器）"),
    maxLength: z.number().int().optional().describe("最多返回多少字符（默认 20000）"),
  },
}, async ({ browserId, tabId, selector, maxLength }) => {
  const res = await bridge.command(browserId, "page_text", { tabId, selector, maxLength }, 30000);
  return text(res);
});

registerTool("console_network", {
  description: "读取最近的控制台日志与网络请求缓冲。附带 summary：按资源类型计数（byType）、被屏蔽请求数（blocked），便于判断图/脚本/接口各占多少。",
  inputSchema: { ...B, clear: z.boolean().optional() },
}, async ({ browserId, clear }) => call("console_network", { clear }, browserId));

registerTool("dialog", {
  description: "处理当前 JS 弹窗（alert/confirm/prompt）。有 pending 时处理完会顺带把 pending 结算掉（不用再 pending_resolve）。",
  inputSchema: { ...B, accept: z.boolean(), promptText: z.string().optional(), pendingId: z.string().optional() },
}, async ({ browserId, accept, promptText, pendingId }) => call("dialog", { accept, promptText, pendingId }, browserId));

registerTool("upload", {
  description: "file_chooser pending 期间递交文件（校验 pending 类型/过期 → 数量/accept/路径白名单 → DOM.setFileInputFiles → 复核 input 文件数 → 结算 pending）。校验失败不派发、pending 保留。可先 snapshot 拿 backendNodeId，不传会自动找 input[type=file]。",
  inputSchema: {
    ...B, pendingId: z.string().optional(), backendNodeId: z.number().int().optional(),
    files: z.array(z.string()).describe("本地文件路径"),
    accept: z.string().optional().describe("input 的 accept 属性"),
    multiple: z.boolean().optional().describe("input 是否 multiple"),
    allowedDirs: z.array(z.string()).optional().describe("允许的目录白名单（不传=不限制）"),
    maxBytes: z.number().int().optional().describe("单文件大小上限（默认 50MB）"),
    expect: z.object({ text: z.string().optional(), url: z.string().optional(),
      title: z.string().optional(), selector: z.string().optional() }).optional()
      .describe("可选：传完文件后希望页面出现的（文字/URL/标题/选择器），工具会等它出现并告诉你达没达到"),
    waitMs: z.number().int().optional().describe("可选：等 expect 的总时限（默认 5000，上限 30000）"),
  },
}, async ({ browserId, pendingId, backendNodeId, files, accept, multiple, allowedDirs, maxBytes, expect, waitMs }) => {
  // ChatGPT 评审 #3：Node 侧先做真正的路径安全校验（resolve → realpath → 在 allowedDirs 内 → 普通文件/大小），
  // 防 .. 穿越 / 符号链接与 junction 指出去 / 大小写绕过 / UNC。扩展那边没有 fs 做不了这个。
  const g = guardUploadPaths({ files: files || [], allowedDirs: allowedDirs || [], maxBytes: maxBytes ?? 50 * 1024 * 1024 });
  if (!g.ok) return text({ ok: false, errorCode: g.errorCode, retryable: g.errorCode !== "not_allowed",
    error: g.error, nextAction: g.errorCode === "not_allowed" ? "换一个在 allowedDirs 里的真实文件" : "检查文件后重试" });
  // 把校验过的真实路径交给扩展（而不是原始输入），并把大小带下去做二次核对
  const realFiles = g.resolved.map((r) => r.real);
  const r2 = recheckUploadIdentity(g.resolved);
  if (!r2.ok) return text({ ok: false, errorCode: r2.errorCode, retryable: false, error: r2.error, nextAction: "文件在派发前变了；重新 upload" });
  return call("upload", { pendingId, backendNodeId, files: realFiles, accept, multiple,
    allowedDirs: allowedDirs || [], maxBytes, expect, waitMs, sizes: g.resolved.map((r) => r.size) }, browserId);
});

registerTool("pending", {
  description: "查当前阻塞的 pending（dialog/file_chooser/external_protocol）。有 pending 时写动作会被挡（errorCode:user_action_required），先看它再处理。",
  inputSchema: { ...B },
}, async ({ browserId }) => call("pending_list", {}, browserId));

registerTool("pending_resolve", {
  description: "结算 pending：恢复前先复探（dialog 看弹窗是否消失 / file_chooser 看 input 是否有文件 / external_protocol 需 userConfirmed=true）——复探通过才清 pending。",
  inputSchema: { ...B, pendingId: z.string().optional(), userConfirmed: z.boolean().optional() },
}, async ({ browserId, pendingId, userConfirmed }) => call("pending_resolve", { pendingId, userConfirmed }, browserId));

registerTool("block", {
  description: "按资源类型屏蔽/恢复（如只要文本搜索就屏蔽图片省带宽）。categories 传空数组 = 全部恢复。类别：images / media / fonts / styles / scripts / xhr / other。mode 默认 url（按扩展名，开销低）；要按 resourceType 精确拦（xhr/other 必需）才用 fetch。",
  inputSchema: {
    ...B, tabId: z.number().int().optional(),
    categories: z.array(z.enum(["images", "media", "fonts", "styles", "scripts", "xhr", "other"])).describe("要屏蔽的类别；传 [] 恢复"),
    mode: z.enum(["url", "fetch"]).optional().describe("url=按扩展名（默认，开销低）；fetch=按 resourceType 精确（开销高）"),
    reset: z.boolean().optional().describe("顺便把已拦次数清零"),
  },
}, async ({ browserId, tabId, categories, mode, reset }) => {
  const res = await bridge.command(browserId, "block", { tabId, categories: categories || [], mode, reset });
  return text(res);
});

registerTool("blocked_info", {
  description: "查当前标签的资源屏蔽状态（屏蔽了哪些类别、已拦多少次）。",
  inputSchema: { ...B, tabId: z.number().int().optional() },
}, async ({ browserId, tabId }) => {
  const res = await bridge.command(browserId, "blocked_info", { tabId });
  return text(res);
});

registerTool("pause_status", { description: "查紧急暂停状态", inputSchema: B },
  async ({ browserId }) => call("pause_status", {}, browserId));
registerTool("pause", { description: "暂停当前（实时控制分离，stop 立刻到达；不锁后续，新任务自动恢复）", inputSchema: B },
  async ({ browserId }) => call("pause", {}, browserId));
registerTool("resume", { description: "恢复控制（解开暂停；被 STOPPED 停住时不许自己 clear/resume 解停）", inputSchema: B },
  async ({ browserId }) => call("resume", {}, browserId));
registerTool("debug", {
  description: "调试全集 op: screenshot/dialog/console/network/network_intercept/evaluate/cookies_export/cookies_import/cookies_delete/storage/downloads/hover/drag/rightclick/dblclick/emulate/cdp。参数放 params。",
  inputSchema: { ...B, tabId: z.number().int().optional(), op: z.string(),
    params: z.record(z.string(), z.any()).optional() },
}, async ({ browserId, tabId, op, params, agent_id }) => call("debug", { tabId, op, agent_id, ...(params || {}) }, browserId));

registerTool("cdp", {
  description: "通用入口：经桥调 Chrome DevTools Protocol 方法（如 Page.getLayoutMetrics、DOM.getDocument、Performance.getMetrics）。破坏性方法（关浏览器、清数据等）被拦。",
  inputSchema: {
    ...B, tabId: z.number().int().optional(),
    method: z.string().describe("CDP 方法名，如 Page.getLayoutMetrics"),
    params: z.record(z.string(), z.any()).optional().describe("该方法参数"),
  },
}, async ({ browserId, tabId, method, params }) => {
  const res = await bridge.command(browserId, "cdp", { tabId, method, params: params || {} }, 60000);
  return text(res);
});

registerTool("ai_chat", {
  description: "经桥控制网页AI：链条智能体→ai-browser-helper MCP（只做客户端，永不监听17601-17610）→常驻桥17698（中转/解释）→AI好帮手扩展→浏览器，在浏览器里的 Gemini/DeepSeek 页面按站点配方发消息/传文件取回复JSON，发送键由配方管；返回 needPick=true 时带 candidates 候选，选一个用 pickIndex 重调，不要自己乱点发送键。",
  inputSchema: {
    ...B, provider: z.enum(["gemini", "deepseek"]), message: z.string(),
    files: z.array(z.object({ name: z.string(), text: z.string() })).optional(),
    pickIndex: z.number().int().optional().describe("上次 needPick 返回的 candidates 里选第几个（从 0 开始）"),
  },
}, async ({ browserId, provider, message, files, pickIndex }) => call("ai_chat", { provider, message, files, pickIndex }, browserId));

// —— site-bridge：通用网页 AI 桥接原语（web_relay 等外部中转用，把踩坑经验固化进扩展）——
registerTool("wait_ready", {
  description: "等网页 AI 输入框就绪（SPA 重渲染期间会暂时消失）。selectors 传选择器列表，默认 ChatGPT。超时返回 not_ready。",
  inputSchema: { ...B, selectors: z.array(z.string()).optional(), timeoutMs: z.number().int().max(30000).optional() },
}, async ({ browserId, tabId, selectors, timeoutMs }) => call("wait_ready", { tabId, selectors, timeoutMs }, browserId));

registerTool("send_prompt", {
  description: "向网页 AI 输入框塞大文本并点发送键，确认以「输入框清空」为铁证。editorList 输入框候选、sendExact 发送键选择器按站点配方给（默认 ChatGPT；DeepSeek 用 .ds-button--primary.ds-button--filled[role='button']）。genericSend=true 时启用通用按钮兜底。",
  inputSchema: { ...B, text: z.string().min(1), editorList: z.array(z.string()).optional(), sendExact: z.string().optional(), genericSend: z.boolean().optional() },
}, async ({ browserId, tabId, text, editorList, sendExact, genericSend }) => call("send_prompt", { tabId, text, editorList, sendExact, genericSend }, browserId));

registerTool("read_answer", {
  description: "抓网页 AI 最后一条回复。respSel/proseSel 双选择器（容器+正文）；proseSel 以 @@ 开头走 body-slice 模式（哨兵切分，适合 DeepSeek 这类无稳定类名的 SPA），格式 @@标记1||标记2；anchor=用户消息尾部固定串，切掉 prompt 只留回答；noise 剔除尾部按钮杂质。返回 {text, streaming, len, source}。",
  inputSchema: { ...B, respSel: z.string().optional(), proseSel: z.string().optional(), anchor: z.string().optional(), noise: z.array(z.string()).optional() },
}, async ({ browserId, tabId, respSel, proseSel, anchor, noise }) => call("read_answer", { tabId, respSel, proseSel, anchor, noise }, browserId));

registerTool("chat_state", {
  description: "读网页 AI 聊天状态：助手消息数与是否生成中（停止按钮可见）。用于发送基线与完成判定。",
  inputSchema: { ...B, respSel: z.string().optional() },
}, async ({ browserId, tabId, respSel }) => call("chat_state", { tabId, respSel }, browserId));

// evaluate 默认关；开启后受域名白名单约束
const EVAL_ORIGINS = String(process.env.ABH_EVALUATE_ORIGINS || "*")
  .split(",").map((x) => x.trim().toLowerCase()).filter(Boolean);

registerTool("evaluate_config", {
  description: "查 evaluate 开关状态与域名白名单。",
  inputSchema: B,
}, async ({ browserId }) => {
  const cfg = await bridge.command(browserId, "evaluate_config", {});
  return text({ ...cfg, enabledHere: process.env.ABH_ENABLE_EVALUATE === "1", allowedHere: EVAL_ORIGINS });
});

if (process.env.ABH_ENABLE_EVALUATE === "1") {
  registerTool("evaluate", {
    description: "在页面执行 JS（高危）。受域名白名单 + 危险 API 黑名单约束；结果自动截断。",
    inputSchema: {
      ...B, tabId: z.number().int().optional(), expression: z.string(),
      origin: z.string().optional().describe("当前页面域名（不传则用最近一次 goto/open 的域名）"),
      contextId: z.number().int().optional().describe("限定在某个 frame 的 context 里执行"),
    },
  }, async ({ browserId, tabId, expression, origin, contextId }) =>
    call("evaluate", { tabId, expression, origin: origin || EVAL_ORIGIN, contextId }, browserId));
  log(`evaluate 已开启，白名单: ${EVAL_ORIGINS.join(",")}`);
}

// —— 任务会话托管（Muse 第 2 项）——
registerTool("task_start", {
  description: "开一个浏览器任务会话（绑定 browserId + tabId + goal），返回 taskId。之后调用其它工具带 taskId，会强制校验浏览器/标签一致并自动记步骤日志；同一标签同时只允许一个 active 任务。",
  inputSchema: { browserId: z.string().optional(), tabId: z.number().int().optional(), goal: z.string().describe("这个任务要干什么（一句话）") },
}, async ({ browserId, tabId, goal }) => {
  const r = taskStore.create({ browserId: browserId || "", port: 0, tabId: tabId ?? null, goal });
  if (!r.ok) return text(r);
  return text({ ok: true, taskId: r.task.taskId, status: r.task.status, browserId: r.task.browserId, tabId: r.task.tabId });
});

registerTool("task_status", {
  description: "查任务会话状态（status/stepLog/lastSnapshot/pendingQuestion）。不传 taskId 就列出所有未过期会话。",
  inputSchema: { browserId: z.string().optional(), taskId: z.string().optional() },
}, async ({ taskId }) => {
  if (taskId) {
    const t = taskStore.get(taskId);
    if (!t) return text({ ok: false, error: "找不到这个 taskId" });
    return text({ ok: true, task: t });
  }
  return text({ ok: true, tasks: taskStore.list() });
});

registerTool("task_resume", {
  description: "从 waiting_user / interrupted 恢复任务会话，继续 active；可带用户的答复（answer）。",
  inputSchema: { browserId: z.string().optional(), taskId: z.string(), answer: z.string().optional() },
}, async ({ taskId, answer }) => {
  const r = taskStore.resume(taskId, answer || "");
  if (!r.ok) return text(r);
  return text({ ok: true, taskId, status: r.task.status, wasWaiting: r.wasWaiting });
});

registerTool("task_complete", {
  description: "结束任务会话（默认 completed；也可以 status=abandoned/failed）。之后带该 taskId 的调用会被拒绝。",
  inputSchema: { browserId: z.string().optional(), taskId: z.string(), result: z.string().optional(),
    status: z.enum(["completed", "abandoned", "failed"]).optional() },
}, async ({ taskId, result, status }) => {
  const r = taskStore.complete(taskId, { result: result || "", status: status || "completed" });
  if (!r.ok) return text(r);
  return text({ ok: true, taskId, status: r.task.status });
});


// —— 工具面：22 个常驻（evaluate 开启时 23）。handler 全部复用上面登记的定义，
// bridge command 名称与参数语义不变；合并工具用 kind/action/mode 分发到原 handler。
// 停手闸门：每次工具调用前查 broker/hub 内存标志，被停直接回 STOPPED 不落地。
// pause_status/pause 放行（查状态/自停）；resume 被停时也拦（不许自己解停）。
// 长工具执行中每150ms复查，stop一到立刻回STOPPED（已发出的页面动作可能已落地，如实标注）。
const GATE_EXEMPT = new Set(["pause_status", "pause"]);
const DEFAULT_AGENT = process.env.ABH_AGENT_ID || "a01";
async function gatedRun(name, args, handler) {
  if (GATE_EXEMPT.has(name)) return runWithTask(name, args, handler);
  const aid = String((args && args.agent_id) || DEFAULT_AGENT);
  const chk = await checkAgent(aid);
  if (chk.stopped) return text(stoppedError(name, chk));
  let stoppedMid = null;
  const timer = setInterval(async () => {
    const c = await checkAgent(aid);
    if (c.stopped) stoppedMid = c;
  }, 150);
  try {
    const res = await Promise.race([
      runWithTask(name, args, handler),
      (async () => { while (!stoppedMid) await new Promise(r => setTimeout(r, 50));
        return text({ ...stoppedError(name, stoppedMid), midAction: true,
          note: "执行中被叫停，已立刻回STOPPED；已发出的页面动作可能已落地，下一步不许再发" }); })(),
    ]);
    return res;
  } finally { clearInterval(timer); }
}
const tool = (name, def, handler) => _register(name, def, (args) => gatedRun(name, args, handler));
const run = (old, args) => REGISTRY.get(old).handler(args);
const pick = (old) => ({ def: REGISTRY.get(old).def, handler: REGISTRY.get(old).handler });

const TOOLS = [
  ["browsers", "列出在线浏览器（名字/id/端口），操作前先选目标。例：browsers{}", { agent_id: z.string().optional() }, (a) => run("browsers", a)],
  ["tabs", "列出目标浏览器标签页。例：tabs{}", B, (a) => run("tabs", a)],
  ["goto", "导航到 URL；newTab=true 新开标签，否则跳当前标签（需 tabId）。例：goto{url,newTab:true}",
    { ...B, url: z.string().url(), tabId: z.number().int().optional(), newTab: z.boolean().optional(), background: z.boolean().optional() },  // ABH-PARALLEL
    (a) => a.newTab ? run("open", a) : (a.tabId == null
      ? text({ ok: false, error: "goto 跳当前标签需 tabId；新开标签传 newTab=true" }) : run("goto", a))],
  ["snapshot", "编号快照，操作前必取，按 ref 操作不猜坐标；allFrames=true 含 iframe，mode=interactive 省 token，mode=screenshot 截图。stale 后重新 snapshot。",
    { ...B, tabId: z.number().int().optional(), limit: z.number().int().optional(),
      offset: z.number().int().optional(), token: z.string().optional(),
      onlyVisible: z.boolean().optional(), allFrames: z.boolean().optional(),
      mode: z.enum(["full", "interactive", "diff", "visual", "screenshot"]).optional(),
      query: z.string().optional(), max: z.number().int().optional(),
      fullPage: z.boolean().optional(), toFile: z.boolean().optional(), filename: z.string().optional() },
    (a) => a.mode === "screenshot" ? run("screenshot", a) : run("snapshot", a)],
  ["click", "按最新快照 ref 点击，点前校验、点后复核；needsConfirm 先问用户，stale 重新 snapshot。",
    pick("click").def.inputSchema, (a) => run("click", a)],
  ["type", "按 ref 输入文字。例：type{ref,text,clear:true}", pick("type").def.inputSchema, (a) => run("type", a)],
  ["press", "按键，如 Enter、Control+A。Control+W 会真关当前标签。", pick("press").def.inputSchema, (a) => run("press", a)],
  ["closeTab", "关闭标签页（tabId 可选，默认当前）。", { ...B, tabId: z.number().int().optional() }, (a) => run("closeTab", a)],
  ["scroll", "滚动，deltaY 正向下。", pick("scroll").def.inputSchema, (a) => run("scroll", a)],
  ["select", "按 ref 给 select 选项。", pick("select").def.inputSchema, (a) => run("select", a)],
  ["upload", "上传文件：默认走 file_chooser pending 校验流程；mode=direct 经桥给 file input 塞文件（需 backendNodeId）。",
    { ...B, mode: z.enum(["pending", "direct"]).optional(), pendingId: z.string().optional(),
      backendNodeId: z.number().int().optional(), tabId: z.number().int().optional(),
      files: z.array(z.union([z.string(), z.object({ path: z.string() })])),
      accept: z.string().optional(), multiple: z.boolean().optional(),
      allowedDirs: z.array(z.string()).optional(), maxBytes: z.number().int().optional(),
      expect: z.object({ text: z.string().optional(), url: z.string().optional(),
        title: z.string().optional(), selector: z.string().optional() }).optional(),
      waitMs: z.number().int().optional() },
    (a) => (a.mode === "direct" || (a.files || []).some((f) => typeof f === "object"))
      ? run("set_file", a) : run("upload", a)],
  ["wait", "等待：kind=text 等文字/选择器（默认），event 等浏览器事件，events 查事件队列。",
    { ...B, kind: z.enum(["text", "event", "events"]).optional(),
      text: z.string().optional(), selector: z.string().optional(), timeoutMs: z.number().optional(),
      types: z.array(z.string()).optional(), sinceSeq: z.number().int().optional(),
      predicate: z.object({ urlIncludes: z.string().optional(), filenameIncludes: z.string().optional(), textIncludes: z.string().optional() }).optional(),
      selectors: z.array(z.string()).optional(), allTabs: z.boolean().optional(), tabId: z.number().int().optional() },
    (a) => run({ text: "wait_for", event: "wait_event", events: "events" }[a.kind || "text"], a)],
  ["inspect", "只读查看：kind=text 页面全文（默认），console 控制台/网络，downloads 下载，blocked 屏蔽状态，lock 会话锁。",
    { ...B, kind: z.enum(["text", "console", "downloads", "blocked", "lock"]).optional(),
      tabId: z.number().int().optional(), selector: z.string().optional(), maxLength: z.number().int().optional(),
      clear: z.boolean().optional(), fullPath: z.boolean().optional(), allowedDirs: z.array(z.string()).optional(),
      respSel: z.string().optional() },
    (a) => run({ text: "page_text", console: "console_network", downloads: "downloads",
      blocked: "blocked_info", lock: "lock_status" }[a.kind || "text"], a)],
  ["pending", "用户关卡托管：action=list 查阻塞项（默认），resolve 结算，dialog 处理 JS 弹窗。写动作被挡时先看这里。",
    { ...B, action: z.enum(["list", "resolve", "dialog"]).optional(), pendingId: z.string().optional(),
      userConfirmed: z.boolean().optional(), accept: z.boolean().optional(), promptText: z.string().optional() },
    (a) => run({ list: "pending", resolve: "pending_resolve", dialog: "dialog" }[a.action || "list"], a)],
  ["task", "任务会话：action=start 开会话绑浏览器+标签，status 查，resume 恢复，complete 结束。其它工具带 taskId 自动记步骤。",
    { browserId: z.string().optional(), agent_id: z.string().optional(), action: z.enum(["start", "status", "resume", "complete"]).optional(),
      taskId: z.string().optional(), tabId: z.number().int().optional(), goal: z.string().optional(),
      answer: z.string().optional(), result: z.string().optional(),
      status: z.enum(["completed", "abandoned", "failed"]).optional() },
    (a) => run({ start: "task_start", status: "task_status", resume: "task_resume",
      complete: "task_complete" }[a.action || "status"], a)],
  ["ai_chat", "经桥控制网页AI：链条智能体→ai-browser-helper MCP（只做客户端，永不监听17601-17610）→常驻桥17698（中转/解释）→AI好帮手扩展→浏览器，在浏览器里的 Gemini/DeepSeek 页面按站点配方发消息/传文件取回复JSON，发送键由配方管；返回 needPick=true 时带 candidates 候选，选一个用 pickIndex 重调，不要自己乱点发送键。",
    { ...B, action: z.enum(["chat"]).optional(),
      provider: z.enum(["gemini", "deepseek"]).optional(), message: z.string().optional(),
      files: z.array(z.object({ name: z.string(), text: z.string() })).optional(),
      pickIndex: z.number().int().optional(), text: z.string().optional(), tabId: z.number().int().optional(),
      editorList: z.array(z.string()).optional(), sendExact: z.string().optional(), genericSend: z.boolean().optional(),
      respSel: z.string().optional(), proseSel: z.string().optional(), anchor: z.string().optional(),
      noise: z.array(z.string()).optional() },
    (a) => run({ chat: "ai_chat" }[a.action || "chat"], a)],
  ["block", "按资源类型屏蔽/恢复（images/media/fonts/styles/scripts/xhr/other），categories=[] 恢复。",
    pick("block").def.inputSchema, (a) => run("block", a)],
  ["pause_status", "查紧急暂停状态", B, (a) => run("pause_status", a)],
  ["pause", "暂停当前（实时控制分离，stop 立刻到达；不锁后续，新任务自动恢复）", B, (a) => run("pause", a)],
  ["resume", "恢复控制（解开暂停；被 STOPPED 停住时不许自己 clear/resume 解停）", B, (a) => run("resume", a)],
  ["debug", "调试全集：op=screenshot/dialog/console/network/network_intercept/evaluate/cookies_export/cookies_import/cookies_delete/storage/downloads/hover/drag/rightclick/dblclick/emulate，参数放 params。",
    { ...B, tabId: z.number().int().optional(), op: z.string(),
      params: z.record(z.string(), z.any()).optional() }, (a) => run("debug", a)],
  ["admin", "救场管理：action=reload 重载扩展，reconnect 重挂调试，lock_heartbeat/force_unlock/release_lock 锁管理，cancel_download 取消下载，evaluate_config 查 evaluate 开关。",
    { ...B, action: z.enum(["reload", "reconnect", "lock_heartbeat", "force_unlock", "release_lock",
        "cancel_download", "evaluate_config"]).optional(),
      tabId: z.number().int().optional(), reason: z.string().optional(), guid: z.string().optional() },
    (a) => run({ reload: "reload_extension", reconnect: "reconnect_debugger",
      lock_heartbeat: "lock_heartbeat", force_unlock: "force_unlock", release_lock: "release_lock",
      cancel_download: "cancel_download", evaluate_config: "evaluate_config" }[a.action || "evaluate_config"], a)],
];
for (const [name, description, inputSchema, handler] of TOOLS) {
  tool(name, { description: description + "（经桥执行：ai-browser-helper MCP只做客户端连常驻桥17698（中转/解释）→AI好帮手扩展→浏览器，永不监听17601-17610）", inputSchema }, handler);
}
if (REGISTRY.has("evaluate")) {
  tool("evaluate", REGISTRY.get("evaluate").def, REGISTRY.get("evaluate").handler);
}
// 旧名别名：默认不注册（工具面保持精简）；ABH_LEGACY_TOOLS=1 时注册一版兼容旧脚本。
// cdp 永不注册。旧名与新名重合的跳过。
if (process.env.ABH_LEGACY_TOOLS === "1") {
  const NEW = new Set(TOOLS.map((t) => t[0]));
  for (const [old, { def, handler }] of REGISTRY) {
    if (NEW.has(old) || old === "cdp") continue;
    tool(old, { ...def, description: `[旧名别名] ${def.description}` }, handler);
  }
  log("ABH_LEGACY_TOOLS=1：旧工具名别名已注册");
}

// —— Resources / Prompts（2026-12-22 Ha定补全：Cherry 资源/提示栏不许空，
// 1号智能体靠这里知道怎么用好帮手，不许再改用电脑控制乱动鼠标）——
// SDK @modelcontextprotocol/sdk 1.32.3 实查签名：
//   registerResource(name, uri, {title, description, mimeType}, async (uri) => ({contents:[{uri, mimeType, text}]}))
//   registerPrompt(name, {title, description, argsSchema}, async (args) => ({description, messages:[{role, content:{type:"text", text}}]}))
const BRIDGE_DIR = path.dirname(fileURLToPath(import.meta.url));

const ABH_IRON_RULES = [
  "# AI好帮手铁律（Ha定）",
  "- 链条：智能体→ai-browser-helper MCP（只做客户端，永不监听17601-17610）→常驻桥17698（中转/解释）→AI好帮手扩展→浏览器。MCP 永不监听17601-17610，只连桥共享口17698；「已接已有桥/客户端模式」=正常可用。",
  "- 两个中转别混：签到中继MCP是任务中转（wait_task/ack_task/complete_task）；桥是浏览器中转/解释（网页命令经扩展到浏览器）。",
  "- 编号触发（写死，一号~十号）：新窗口只发单独一句「一号/二号/三号/四号/五号/六号/七号/八号/九号/十号」（认「X 号」带空格、1号-10号写法），或「你是一号」「打开MCP」「打开那个MCP」，就是认领身份立刻接单：映射一号/1号=a01、二号/2号=a02、三号/3号=a03、四号/4号=a04、五号/5号=a05、六号/6号=a06、七号/7号=a07、八号/8号=a08、九号/9号=a09、十号/10号=a10（打开MCP没喊号用默认a01；新建编号 watcher 自动套模板，a05/a06专用号冲突不覆盖）。不反问、不寒暄、不让 Ha 补参数：先 tool_search 搜 wait_task 加载，只许调工具列表里真实存在的 wait_task（名字形如 mcp__<服务器id>__wait_task），不许自己拼工具名；timeout_ms 必须是数字 86400000 不是字符串；立刻 wait_task(assistant_id=\"aXX\", timeout_ms=86400000) 等任务（aXX 换成认领编号）。",
  "- 一号一长连接（定版）：签到中继 MCP 进程内每号一条常驻连接注册 broker，10秒心跳、任务缓冲、自动重连，连接不断。wait_task 从缓冲取单，单次40秒干净返回 status=waiting 不是错误：立刻原样再调 wait_task 继续挂住，不许停、不许汇报、不许轮询、不许改用 bash 跑 wait.py、不许自己找别的路子。拿到任务先 ack_task，再干活；做完 complete_task 带证据，失败也 complete 回错误码，然后立刻再 wait_task。忙时 stop/更正/查状态经实时控制分离立刻到达，不等当前 wait 返回。",
  "- 实时控制分离+stopgate三层（Ha定，叫停必须实时）：忙时 stop/更正/查状态立刻到达，STOP 进缓冲最前优先投递。好帮手工具每步前/执行中查停，被停直接回 code=STOPPED、动作不落地；看到 STOPPED 立刻停手，不许再调任何手脚工具、不许自己 clear/resume 解停、不许换电脑控制绕过去。",
  "- STOPPED 后：有已 ack 任务 complete_task(ok=false, evidence={stopped:true})，然后立刻回 wait_task(自己id, timeout_ms=86400000)；停着时只领 STOP，普通单/更正单扣住不投递；停只停当前任务不锁死，新任务自动恢复。",
  "- 浏览器页面操作一律用 AI好帮手 MCP（ai-browser-helper），用它内置的鼠标/键盘，不占 Ha 的真实鼠标。",
  "- 禁止用 windows-control / desktop 点网页、禁止 desktop.click/key 坐标点页面、禁止一直桌面截屏看页面。",
  "- 桌面控制只许两件事：把窗口置前给 Ha 看、桌面截图留证。截图用执行器桌面截图，不用好帮手截图——这条只限截图，不是禁用好帮手。",
  "- 页面操作前先 browsers/tabs 选目标，snapshot 拿编号 ref，按 ref 操作，不猜坐标。",
  "- snapshot 返回 stale：重新 snapshot 拿新编号，禁止拿旧 ref 重试（会点错元素）。",
  "- click 返回 needsConfirm：危险按钮，先问 Ha，确认后才带 allowDangerous=true。",
  "- 写动作被挡（pending）：先 pending{action:\"list\"} 看阻塞项，JS弹窗用 pending{action:\"dialog\",accept:true/false}。",
  "- 操作哪个标签页就切到哪个、窗口置前，让 Ha 实时看到你在干嘛；焦点落到操作元素上。",
  "- 没回执不许报完成：goto 要 title+url，click 要 changed/expect 结果，type 要回读 value。只回 OK 不算干完。",
].join("\n");

const ABH_TOOLS_CHEATSHEET = [
  "# AI好帮手 22 工具参数速查（22 常驻 + evaluate 条件开启 = 最多23）",
  "通用可选参数 B：browserId（只有一个在线可省）、taskId（task start 返回，带上锁浏览器+标签并记步骤）。",
  "1. browsers{} — 列在线浏览器（名字/id/端口），操作前先选目标。",
  "2. tabs{...B} — 列标签页（tabId/标题/url/当前）。",
  "3. goto{url, tabId?, newTab?} — 导航。newTab=true 新开标签；跳当前标签必须带 tabId。",
  "4. snapshot{tabId?, limit?, offset?, token?, onlyVisible?, allFrames?, mode?, query?, max?, fullPage?, toFile?, filename?} — 编号快照，操作前必取。mode=full（默认）/interactive（省token）/diff/visual/screenshot。allFrames=true 含 iframe 内元素。query 按文字过滤。stale 后重新 snapshot。",
  "5. click{ref, token?, allowDangerous?, expect?{text,url,title,selector}, waitMs?, allowHidden?} — 按最新快照 ref 点击，点前校验身份/遮挡，点后复核回 change 与 expect 判定。",
  "6. type{ref, text, clear?, token?, allowHidden?} — 按 ref 输入，clear=true 先清空。",
  "7. press{key, tabId?, allowHidden?} — 按键如 Enter、Tab、Control+A；Control+W 真关当前标签。并行多标签必带 tabId。",
  "8. closeTab{tabId?} — 真关标签（默认当前被操控标签）。",
  "9. scroll{deltaY, deltaX?, tabId?, allowHidden?} — deltaY 正向下、负向上。",
  "10. select{ref, value, token?} — 按 ref 给 select 选项。",
  "11. upload{files[], mode?, pendingId?, backendNodeId?, tabId?, accept?, multiple?, allowedDirs?, maxBytes?, expect?, waitMs?} — 默认 file_chooser pending 校验流程；mode=direct 经桥给 file input 塞文件（backendNodeId 从 snapshot 拿）。",
  "12. wait{kind?, text?, selector?, timeoutMs?, types?, sinceSeq?, predicate?{urlIncludes,filenameIncludes,textIncludes}, selectors?, allTabs?, tabId?} — kind=text 等文字/选择器（默认）；event 等浏览器事件；events 查事件队列，用 nextSeq 续等。",
  "13. inspect{kind?, tabId?, selector?, maxLength?, clear?, fullPath?, allowedDirs?, respSel?} — 只读：kind=text 页面全文（默认）/console 控制台+网络/downloads 下载/blocked 屏蔽状态/lock 会话锁。",
  "14. pending{action?, pendingId?, userConfirmed?, accept?, promptText?} — action=list 查阻塞（默认）/resolve 结算/dialog 处理 JS 弹窗。写动作被挡先看这里。",
  "15. task{action?, taskId?, tabId?, goal?, answer?, result?, status?} — 任务会话：start 开会话绑浏览器+标签（goal 一句话），status 查，resume 恢复，complete 结束。其它工具带 taskId 自动记步骤；同一标签同时只允许一个 active 任务。",
  "16. ai_chat{provider?, message?, files?, pickIndex?, text?, tabId?, ...} — 经桥控制网页AI：链条智能体→ai-browser-helper MCP（只做客户端，永不监听17601-17610）→常驻桥17698（中转/解释）→AI好帮手扩展→浏览器，在浏览器里的 Gemini/DeepSeek 页面按站点配方发消息/传文件取回复JSON，发送键由配方管；返回 needPick=true 时带 candidates 候选，选一个用 pickIndex 重调，不要自己乱点发送键。",
  "17. block{categories[], mode?, tabId?, reset?} — 按资源类型屏蔽：images/media/fonts/styles/scripts/xhr/other；categories=[] 全部恢复。mode=url 默认，fetch 精确拦。",
  "18. pause_status{...B} — 查暂停/停止状态（忙时查状态经实时控制分离立刻到达）。",
  "19. pause{...B} — 暂停当前（stop 立刻到达；不锁后续，新任务自动恢复）。",
  "20. resume{...B} — 恢复控制（被 STOPPED 停住时不许自己 clear/resume 解停）。",
  "21. debug{op, params?, tabId?} — 调试全集，op=screenshot/dialog/console/network/network_intercept/evaluate/cookies_export/cookies_import/cookies_delete/storage/downloads/hover/drag/rightclick/dblclick/emulate，参数放 params。",
  "22. admin{action?, tabId?, reason?, guid?} — 救场：reload 重载扩展 / reconnect 重挂调试 / lock_heartbeat / force_unlock / release_lock 锁管理 / cancel_download / evaluate_config 查 evaluate 开关。",
  "- evaluate{tabId?, expression, origin?, contextId?} — 页面执行 JS，仅 ABH_ENABLE_EVALUATE=1 时注册，受域名白名单约束；没这个工具就别硬找，用 snapshot/inspect/debug。",
].join("\n");

const ABH_AUTODL_FLOW = [
  "# 标准流程（AutoDL 这类页面）",
  "链条：智能体→ai-browser-helper MCP（只做客户端，永不监听17601-17610）→常驻桥17698（中转/解释）→AI好帮手扩展→浏览器；网页操作用好帮手内置鼠标，不用电脑控制点页面。",
  "1. browsers{} → tabs{} 确认目标浏览器和 AutoDL 标签 tabId，切到该标签、窗口置前。",
  "2. snapshot{tabId, allFrames:true} 拿编号；找按钮/输入框的 ref。",
  "3. click{ref, expect:{text:\"期望看到的文字\"}} 点；回值看 changed/expect 达没达到，没达到重新 snapshot 再判，不许坐标乱点。",
  "4. type{ref, text, clear:true} 填；press{key:\"Enter\", tabId} 提交。",
  "5. wait{kind:\"text\", text:\"开机中/运行中\"} 等状态；inspect{kind:\"text\"} 读页面全文核对余额/状态。",
  "6. 密码/私钥不进聊天、不写明文文件；复制按钮拿不到就走 SSH 密钥，5分钟进不去终端就关机止损并回报。",
  "7. 每步回执带证据：标题、url、元素 ref、回值字段；只回 OK 不算干完。",
  "付费纪律：未经 Ha 指令不开机、不充值、不付费；生成完先下载验 MD5 再关机，完成立即关机停计费。",
].join("\n");

const ABH_RELAY_FLOW = [
  "# 和签到中继配合（任务中转，与浏览器桥分开）",
  "- 编号触发（写死，一号~十号）：新窗口只发单独一句「一号/二号/三号/四号/五号/六号/七号/八号/九号/十号」（认「X 号」带空格、1号-10号写法），或「你是一号」「打开MCP」「打开那个MCP」，就是认领身份立刻接单：映射一号/1号=a01、二号/2号=a02、三号/3号=a03、四号/4号=a04、五号/5号=a05、六号/6号=a06、七号/7号=a07、八号/8号=a08、九号/9号=a09、十号/10号=a10（打开MCP没喊号用默认a01；新建编号 watcher 自动套模板，a05/a06专用号冲突不覆盖）。不反问、不寒暄、不让 Ha 补参数：先 tool_search 搜 wait_task 加载，只许调工具列表里真实存在的 wait_task（名字形如 mcp__<服务器id>__wait_task），不许自己拼工具名；timeout_ms 必须是数字 86400000 不是字符串；立刻 wait_task(assistant_id=\"aXX\", timeout_ms=86400000) 等任务（aXX 换成认领编号）。",
  "- 一号一长连接（定版）：签到中继 MCP 进程内每号一条常驻连接注册 broker，10秒心跳、任务缓冲、自动重连，连接不断。wait_task 从缓冲取单，单次40秒干净返回 status=waiting 不是错误：立刻原样再调 wait_task 继续挂住，不许停、不许汇报、不许轮询、不许改用 bash 跑 wait.py、不许自己找别的路子。拿到任务先 ack_task，再干活；做完 complete_task 带证据，失败也 complete 回错误码，然后立刻再 wait_task。忙时 stop/更正/查状态经实时控制分离立刻到达，不等当前 wait 返回。",
  "- 实时控制分离+stopgate三层（Ha定，叫停必须实时）：忙时 stop/更正/查状态立刻到达，STOP 进缓冲最前优先投递。好帮手工具每步前/执行中查停，被停直接回 code=STOPPED、动作不落地；看到 STOPPED 立刻停手，不许再调任何手脚工具、不许自己 clear/resume 解停、不许换电脑控制绕过去。",
  "- 拿到任务先 ack_task 确认，再干活；做完 complete_task 回执带证据（标题/url/ref/回值/文件大小校验等），失败也 complete 回错误码和卡在哪，然后立刻再 wait_task 挂住。",
  "- 网页操作走桥：智能体→ai-browser-helper MCP（只做客户端，永不监听17601-17610）→常驻桥17698（中转/解释）→AI好帮手扩展→浏览器；ai_chat 也是经桥控制网页AI。",
  "- 任务单 need 带 browser 时，就是要用 AI好帮手控浏览器，不许改走电脑控制。",
  "- 任务单没写清也要自己判：只要涉及开页/切标签/点页面/填表单，就是浏览器页面操作，用 AI好帮手；桌面控制只许窗口置前和桌面截图。",
].join("\n");

// 技能全文：每次 read 现读本机技能文件（改了文件不用重启 MCP 就能读到新版）；
// 找不到文件时回内嵌铁律+速查+流程，资源永远不空。
function readSkillFull() {
  const candidates = [
    process.env.ABH_SKILL_FILE || "",
    path.join(BRIDGE_DIR, "..", "技能-AI好帮手给1号.md"),
    path.join(BRIDGE_DIR, "..", "..", "签到中心", "mcp-relay", "技能-AI好帮手给1号.md"),
    path.join(BRIDGE_DIR, "技能-AI好帮手给1号.md"),
  ].filter(Boolean);
  for (const p of candidates) {
    try {
      const t = fs.readFileSync(p, "utf8");
      if (t && t.length > 200) return t;
    } catch {}
  }
  return ["# AI好帮手技能（内嵌兜底版：本机技能文件没找到）", "", ABH_IRON_RULES, "", ABH_TOOLS_CHEATSHEET, "", ABH_AUTODL_FLOW, "", ABH_RELAY_FLOW].join("\n");
}

const ABH_RESOURCES = [
  ["skill-full", "abh://skill/full", "技能全文-AI好帮手给1号", "AI好帮手全量技能（链条1号→MCP→桥→扩展→浏览器+触发+铁律+22工具参数+AutoDL流程+任务中转配合），接浏览器任务前先读这份。现读本机 技能-AI好帮手给1号.md。", () => readSkillFull()],
  ["iron-rules", "abh://rules/iron-rules", "铁律-禁桌面点网页", "Ha定的铁律：只连常驻桥17698、一号~十号只发编号认领、一号一长连接、stopgate三层 STOPPED 立刻停手不许自己clear、页面操作用好帮手内置鼠标按ref、禁 windows-control/desktop 点网页、桌面只置前+截图、stale 重抓、needsConfirm 问 Ha、没回执不报完成。", () => ABH_IRON_RULES],
  ["tools-cheatsheet", "abh://tools/cheatsheet", "22工具参数速查", "22 个常驻工具 + evaluate 条件开启 = 最多23个，每个工具的参数和用法一行说清。", () => ABH_TOOLS_CHEATSHEET],
  ["autodl-flow", "abh://flows/autodl", "AutoDL页面标准流程", "AutoDL 这类付费 GPU 页面的标准操作流程：选标签置前、snapshot 拿 ref、click 带 expect、wait 等状态、inspect 核对、关机止损。", () => ABH_AUTODL_FLOW],
  ["relay-task-flow", "abh://flows/relay-task", "接签到中继任务配合", "接任务流程（任务中转）：只发编号认领（一号~十号=a01~a10），一号一长连接 wait_task(aXX,86400000)、单次40秒 waiting 不是错误立刻再调、ack_task、complete_task带证据、STOPPED 立刻停手回 wait_task；网页经桥走好帮手。", () => ABH_RELAY_FLOW],
];
for (const [name, uri, title, description, getText] of ABH_RESOURCES) {
  server.registerResource(name, uri, { title, description, mimeType: "text/markdown" },
    async (u) => ({ contents: [{ uri: u.href, mimeType: "text/markdown", text: getText() }] }));
}

const promptMsg = (description, text) => ({
  description,
  messages: [{ role: "user", content: { type: "text", text } }],
});

server.registerPrompt("browser_task", {
  title: "接浏览器任务",
  description: "接到带浏览器页面操作的任务时用：链条1号→MCP→桥→扩展→浏览器，先读铁律，再用 AI好帮手一步步干，带回执证据。",
  argsSchema: { goal: z.string().describe("这个浏览器任务要干什么（一句话）") },
}, async (args) => promptMsg("接浏览器任务", [
  "经桥用 AI好帮手完成这个浏览器任务（链条：智能体→ai-browser-helper MCP（只做客户端，永不监听17601-17610）→常驻桥17698（中转/解释）→AI好帮手扩展→浏览器）：" + (args?.goal || "（未填目标）"),
  ABH_IRON_RULES,
  "步骤：1) browsers{} → tabs{} 选目标浏览器和标签，切到该标签、窗口置前；2) snapshot{allFrames:true} 拿编号 ref；3) 按 ref click/type/press，click 带 expect 复核；4) stale 就重新 snapshot，needsConfirm 先问 Ha，写动作被挡先 pending list；5) 每步报回执证据（标题/url/ref/回值字段），没回执不许报完成。禁止用 windows-control/desktop 点网页。",
].join("\n\n")));

server.registerPrompt("inspect_page", {
  title: "查页面",
  description: "只读查看一个页面：打开/切到目标页，snapshot + inspect 读清内容，不乱点。",
  argsSchema: { url: z.string().optional().describe("要查的网址（可省，省了就查当前标签）"), question: z.string().optional().describe("想从页面上确认什么") },
}, async (args) => promptMsg("查页面", [
  "经桥用 AI好帮手只读查页面（ai-browser-helper MCP只做客户端连常驻桥17698（中转/解释）→扩展→浏览器）" + (args?.url ? "：" + args.url : "（当前标签）") + (args?.question ? "，要确认：" + args.question : "") + "。",
  "步骤：browsers{} → tabs{} 选目标并置前；" + (args?.url ? "goto{url, newTab:true} 打开；" : "") + "snapshot{allFrames:true} 拿编号，inspect{kind:\"text\"} 读全文。只读不点危险按钮；汇报带标题、url 和原文证据，没读到就说没读到，不许猜。禁止桌面截屏看页面、禁止坐标点页面。",
].join("\n\n")));

server.registerPrompt("fill_form", {
  title: "填表单",
  description: "在网页上填表单/输入框：snapshot 拿 ref，type 填、select 选、press 提交，逐项回读复核。",
  argsSchema: { goal: z.string().describe("要填什么表单、填哪些值（不要写密码/私钥明文）") },
}, async (args) => promptMsg("填表单", [
  "经桥用 AI好帮手填表单（ai-browser-helper MCP只做客户端连常驻桥17698（中转/解释）→扩展→浏览器）：" + (args?.goal || "（未填目标）"),
  "步骤：tabs{} 选目标标签并置前；snapshot{allFrames:true} 拿每个输入框的 ref；type{ref, text, clear:true} 逐项填，填完回读 value 对不对；select{ref, value} 选下拉；提交按钮 click 前看清文字，needsConfirm 先问 Ha；提交后 snapshot/inspect 复核结果并报证据。stale 重新 snapshot，禁止旧 ref 重试，禁止坐标点页面。密码/验证码由 Ha 本人操作。",
].join("\n\n")));

server.registerPrompt("autodl_page", {
  title: "AutoDL页面操作",
  description: "AutoDL 付费 GPU 页面：查状态/开机/关机都按标准流程，付费动作先经 Ha 批准，关机止损。",
  argsSchema: { goal: z.string().optional().describe("这次要在 AutoDL 干什么（查状态/开机/关机/看余额）") },
}, async (args) => promptMsg("AutoDL页面操作", [
  "经桥用 AI好帮手操作 AutoDL 页面（ai-browser-helper MCP只做客户端连常驻桥17698（中转/解释）→扩展→浏览器）：" + (args?.goal || "先查清当前状态再汇报"),
  ABH_AUTODL_FLOW,
  "未经 Ha 明确指令不开机、不充值、不付费；余额/实例状态以 inspect 读到的页面原文为准，没读到不许报数字。",
].join("\n\n")));

server.registerPrompt("recover_blocked", {
  title: "卡住恢复-stale/pending",
  description: "操作卡住时用：stale、pending 阻塞、JS 弹窗、needsConfirm 的标准恢复顺序，不许乱点。",
  argsSchema: { symptom: z.string().optional().describe("卡住的现象/回值原文") },
}, async (args) => promptMsg("卡住恢复", [
  "AI好帮手操作卡住了" + (args?.symptom ? "，现象：" + args.symptom : "") + "。按顺序恢复，不许改用桌面控制乱点：",
  "0) 回 STOPPED → 立刻停手，不许自己 clear/resume，有已ack任务 complete_task(ok=false,evidence含stopped) 后回 wait_task；1) stale/元素没找到 → 重新 snapshot{allFrames:true} 拿新 ref，禁止旧 ref 重试；2) 写动作被挡 → pending{action:\"list\"} 看阻塞，JS弹窗 pending{action:\"dialog\",accept:true/false}；3) needsConfirm → 先问 Ha，确认后才 allowDangerous=true；4) 页面没加载 → wait{kind:\"text\"} 等文字或 inspect{kind:\"text\"} 读全文判状态；5) 扩展/锁问题 → pause_status 查暂停，admin 救场（reload/reconnect）前先报 Ha。恢复后重新 snapshot 复核，报回执证据。",
].join("\n")));

await server.connect(new StdioServerTransport());
log("MCP server 已连接 stdio");
// 工具列表在运行期变了（新加了 task_* / wait_event / events 等）→ 通知客户端重新拉取，
// 不然 Cherry 会一直用会话开始时缓存的旧工具表。
try { server.sendToolListChanged?.(); } catch {}
