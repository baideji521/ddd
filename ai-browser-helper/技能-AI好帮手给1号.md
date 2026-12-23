> **snapshot 防循环：默认 interactive 精简版+query 过滤+limit 小（40）；禁止全页反复 snapshot；同一页面 snapshot 最多 2 次就必须 click 或回报卡点。**

> **硬规矩（最前面）：看到目标按钮立刻 click，不许反复 snapshot/分析磨叽；一次 snapshot 拿 ref 就点，点完再验。**


# AI好帮手技能（2026-12-22 v2.6.0整套重写对齐：真长连接+一号一连接+实时控制）

## 架构链（Ha定版）
- 链条：1号→MCP（ai-browser-helper，只做客户端）→桥（常驻中转/解释，共享口17698）→AI好帮手扩展→浏览器。
- MCP 永不监听17601-17610（那是桥接扩展的口），只连桥共享口17698，永不报占用；日志/browsers 回值写「已接已有桥/客户端模式」就是正常可用，不许说好帮手坏了、不许杀桥进程、不许改用电脑控制。
- 两个中转别混：签到中继MCP（signin-hub-mcp-relay）是任务中转，管 wait_task/ack_task/complete_task 接单回执；桥是浏览器中转/解释，管把 MCP 的网页命令经扩展送到浏览器。接单走任务中转，点网页走桥，ai_chat 也是经桥控制网页AI。
- 编号触发一号~十号=a01~a10：新窗口只发「一号~十号」（也认1号~10号、「X 号」带空格、「你是一号」「打开MCP」「打开那个MCP」，没喊号用默认a01）即认领对应编号，不反问、不寒暄、不解释；先tool_search搜wait_task用真实工具名，不要自己拼工具名、不要bash跑wait.py、不要轮询；立刻wait_task(assistant_id=认领编号如"a01"，十号="a10", timeout_ms=86400000)，timeout_ms是数字86400000，不许写小、不许省略、不许写成字符串。
- 一号一长连接：签到中继MCP进程内每号一条常驻TCP连接注册到broker(127.0.0.1:17878)，独立10秒心跳、独立任务缓冲、断线自动重连，互不影响不串；同号新连接踢旧，旧连接收kicked/STOPPED立刻停手、不许重新wait抢编号，任务只投最新那个。wait_task从本地缓冲取单，单次最多挂40秒干净返回status=waiting，不是错误不是完成，连接本身不断，不汇报不找事，原样再调wait_task(assistant_id=自己的id, timeout_ms=86400000)从缓冲领单。任务/控制单由broker立刻推送进缓冲，不等下一次wait。
- 新建编号智能体watcher自动套模板（instructions/技能/双MCP/登记）；a05机械臂、a06剪辑专用号登记冲突不覆盖。
- 停手闸门（实时控制与执行分离）：实时控制与执行分离：忙时stop/更正/查状态立刻到达生效不排队，不等当前任务跑完；stopgate三层（broker内存标志+STOP缓冲最前、hub手脚E2010不落地+强停、MCP工具层每步查回STOPPED）。看到STOPPED立刻停手：不调手脚、不换工具绕、不重开Ha关掉的浏览器；有已ack任务complete_task(ok=false, evidence含stopped:true)后回wait_task挂住。clear_stop/resume_agent只能Ha/主会话，智能体不许自己解停。停只停当前任务不锁死，解除后新任务照常接。

## 铁律（Ha定）
- 浏览器页面操作一律用 AI好帮手 MCP（ai-browser-helper），用它内置的鼠标/键盘，不占 Ha 的真实鼠标。
- 禁止用 windows-control / desktop 点网页、禁止 desktop.click/key 坐标点页面、禁止一直桌面截屏看页面。
- 桌面控制只许两件事：把窗口置前给 Ha 看、桌面截图留证。截图用执行器桌面截图，不用好帮手截图——这条只限截图，不是禁用好帮手。
- 页面操作前先 browsers/tabs 选目标，snapshot 拿编号 ref，按 ref 操作，不猜坐标。
- snapshot 返回 stale：重新 snapshot 拿新编号，禁止拿旧 ref 重试（会点错元素）。
- click 返回 needsConfirm：危险按钮，先问 Ha，确认后才带 allowDangerous=true。
- 写动作被挡（pending）：先 pending{action:"list"} 看阻塞项，JS弹窗用 pending{action:"dialog",accept:true/false}。
- 操作哪个标签页就切到哪个、窗口置前，让 Ha 实时看到你在干嘛；焦点落到操作元素上。
- 没回执不许报完成：goto 要 title+url，click 要 changed/expect 结果，type 要回读 value。

## 工具面（22个常驻 + evaluate 条件开启 = 最多23个）
通用可选参数 B：browserId（只有一个在线可省）、taskId（task start 返回，带上锁浏览器+标签并记步骤）。

1. browsers{} — 列在线浏览器（名字/id/端口），操作前先选目标。
2. tabs{...B} — 列标签页（tabId/标题/url/当前）。
3. goto{url, tabId?, newTab?} — 导航。newTab=true 新开标签；跳当前标签必须带 tabId。
4. snapshot{tabId?, limit?, offset?, token?, onlyVisible?, allFrames?, mode?, query?, max?, fullPage?, toFile?, filename?}
   - 编号快照，操作前必取。mode=full（默认）/interactive（省token）/diff/visual/screenshot（截图）。
   - allFrames=true 含 iframe 内元素。query 按文字过滤。stale 后重新 snapshot。
5. click{ref, token?, allowDangerous?, expect?{text,url,title,selector}, waitMs?, allowHidden?}
   - 按最新快照 ref 点击，点前校验身份/遮挡，点后复核回 change 与 expect 判定。
6. type{ref, text, clear?, token?, allowHidden?} — 按 ref 输入，clear=true 先清空。
7. press{key, tabId?, allowHidden?} — 按键如 Enter、Tab、Control+A；Control+W 真关当前标签。并行多标签必带 tabId。
8. closeTab{tabId?} — 真关标签（默认当前被操控标签）。
9. scroll{deltaY, deltaX?, tabId?, allowHidden?} — deltaY 正向下、负向上。
10. select{ref, value, token?} — 按 ref 给 select 选项。
11. upload{files[], mode?, pendingId?, backendNodeId?, tabId?, accept?, multiple?, allowedDirs?, maxBytes?, expect?, waitMs?}
    - 默认 file_chooser pending 校验流程；mode=direct 经桥给 file input 塞文件（backendNodeId 从 snapshot 拿）。
12. wait{kind?, text?, selector?, timeoutMs?, types?, sinceSeq?, predicate?{urlIncludes,filenameIncludes,textIncludes}, selectors?, allTabs?, tabId?}
    - kind=text 等文字/选择器（默认）；event 等浏览器事件（新标签/下载/弹窗/登录/验证码…）；events 查事件队列，用 nextSeq 续等。
13. inspect{kind?, tabId?, selector?, maxLength?, clear?, fullPath?, allowedDirs?, respSel?}
    - 只读：kind=text 页面全文（默认）/console 控制台+网络/downloads 下载/blocked 屏蔽状态/lock 会话锁。
14. pending{action?, pendingId?, userConfirmed?, accept?, promptText?}
    - action=list 查阻塞（默认）/resolve 结算/dialog 处理 JS 弹窗。写动作被挡先看这里。
15. task{action?, taskId?, tabId?, goal?, answer?, result?, status?}
    - 任务会话：start 开会话绑浏览器+标签（goal 一句话），status 查，resume 恢复，complete 结束。其它工具带 taskId 自动记步骤；同一标签同时只允许一个 active 任务。
16. ai_chat{provider?, message?, files?, pickIndex?, text?, tabId?, ...}
    - 经桥控制网页AI：链条1号→MCP（ai-browser-helper，只做客户端）→桥（常驻中转/解释，共享口17698）→AI好帮手扩展→浏览器，在浏览器里的 Gemini/DeepSeek 页面按站点配方发消息/传文件取回复JSON，发送键由配方管；返回 needPick=true 时带 candidates 候选，选一个用 pickIndex 重调，不要自己乱点发送键。
17. block{categories[], mode?, tabId?, reset?}
    - 按资源类型屏蔽：images/media/fonts/styles/scripts/xhr/other；categories=[] 全部恢复。mode=url 默认，fetch 精确拦。
18. pause_status{...B} — 查紧急暂停状态。
19. pause{...B} — 暂停当前（不锁后续，新任务自动恢复）。
20. resume{...B} — 恢复控制（解开暂停）。
21. debug{op, params?, tabId?}
    - 调试全集，op=screenshot/dialog/console/network/network_intercept/evaluate/cookies_export/cookies_import/cookies_delete/storage/downloads/hover/drag/rightclick/dblclick/emulate，参数放 params。
22. admin{action?, tabId?, reason?, guid?}
    - 救场：reload 重载扩展 / reconnect 重挂调试 / lock_heartbeat / force_unlock / release_lock 锁管理 / cancel_download / evaluate_config 查 evaluate 开关。
- evaluate{tabId?, expression, origin?, contextId?} — 页面执行 JS，仅 ABH_ENABLE_EVALUATE=1 时注册，受域名白名单约束；没这个工具就别硬找，用 snapshot/inspect/debug。

## 标准流程（AutoDL 这类页面）
1. browsers{} → tabs{} 确认目标浏览器和 AutoDL 标签 tabId，切到该标签、窗口置前。
2. snapshot{tabId, allFrames:true} 拿编号；找按钮/输入框的 ref。
3. click{ref, expect:{text:"期望看到的文字"}} 点；回值看 changed/expect 达没达到，没达到重新 snapshot 再判，不许坐标乱点。
4. type{ref, text, clear:true} 填；press{key:"Enter", tabId} 提交。
5. wait{kind:"text", text:"开机中/运行中"} 等状态；inspect{kind:"text"} 读页面全文核对余额/状态。
6. 密码/私钥不进聊天、不写明文文件；复制按钮拿不到就走 SSH 密钥，5分钟进不去终端就关机止损并回报。
7. 每步回执带证据：标题、url、元素 ref、回值字段；只回 OK 不算干完。

## 和签到中继配合（任务中转，与浏览器桥分开）
- 编号触发一号~十号=a01~a10：新窗口只发「一号~十号」（也认1号~10号、「X 号」带空格、「你是一号」「打开MCP」「打开那个MCP」，没喊号用默认a01）即认领对应编号，不反问、不寒暄、不解释；先tool_search搜wait_task用真实工具名，不要自己拼工具名、不要bash跑wait.py、不要轮询；立刻wait_task(assistant_id=认领编号如"a01"，十号="a10", timeout_ms=86400000)，timeout_ms是数字86400000，不许写小、不许省略、不许写成字符串。
- 一号一长连接：签到中继MCP进程内每号一条常驻TCP连接注册到broker(127.0.0.1:17878)，独立10秒心跳、独立任务缓冲、断线自动重连，互不影响不串；同号新连接踢旧，旧连接收kicked/STOPPED立刻停手、不许重新wait抢编号，任务只投最新那个。wait_task从本地缓冲取单，单次最多挂40秒干净返回status=waiting，不是错误不是完成，连接本身不断，不汇报不找事，原样再调wait_task(assistant_id=自己的id, timeout_ms=86400000)从缓冲领单。任务/控制单由broker立刻推送进缓冲，不等下一次wait。
- 新建编号智能体watcher自动套模板（instructions/技能/双MCP/登记）；a05机械臂、a06剪辑专用号登记冲突不覆盖。
- 任务单 need 带 browser 时，就是要用 AI好帮手经桥控浏览器，不许改走电脑控制；任务单没写清也要自己判，涉及开页/切标签/点页面/填表单就用好帮手。

## 返回含义（看懂回值再下一步）
- ok=true + code=OK：这步真做了，再看 data/title/url/changed/value 等证据字段；只回 OK 无证据不算完成。
- stale / E2006 元素没找到：编号过期或元素不在，重新 snapshot 拿新 ref，禁止旧 ref 重试、禁止改点别的元素。
- needsConfirm：危险按钮（删除/付费/关机类），先问 Ha，确认后带 allowDangerous=true 重发。
- pending：写动作被挡（文件选择/JS弹窗/登录/验证码），先 pending{action:"list"}，弹窗用 pending{action:"dialog",accept:true/false}；验证码/滑块/登录密码/UAC 由 Ha 本人操作，你停下让画面给他。
- E2004 页面没加载（标题/url 空）：等一等重新 snapshot/inspect，别急着点。
- E2005 扩展没连 / paused_by_user：browsers 返回空或被暂停，先报 Ha 在 Chrome 侧重连扩展/恢复，不要改走桌面坐标点网页。
- E2001 超时：看 partial/steps 走到哪一步，状态不明先 inspect 读页面核对，不许重复发同一动作（防重复开机/重复付费）。
- E2008 cancelled：任务被停，停手回报，不自动重做。
- click 回 changed=false 或 expect 没达成：等于没点上，重新 snapshot 判断，不许报完成。
- type 后必须回读 value/length 对上才算填进去；goto 必须 title+url 对上才算打开。

## 任务协议 wait/ack/complete（签到中继 signin-hub-mcp-relay）
- wait_task{assistant_id:"a01", timeout_ms:86400000}：一号一长连接：签到中继MCP进程内每号一条常驻TCP连接注册到broker(127.0.0.1:17878)，独立10秒心跳、独立任务缓冲、断线自动重连，互不影响不串；同号新连接踢旧，旧连接收kicked/STOPPED立刻停手、不许重新wait抢编号，任务只投最新那个。wait_task从本地缓冲取单，单次最多挂40秒干净返回status=waiting，不是错误不是完成，连接本身不断，不汇报不找事，原样再调wait_task(assistant_id=自己的id, timeout_ms=86400000)从缓冲领单。任务/控制单由broker立刻推送进缓冲，不等下一次wait。
- 拿到任务第一件事 ack_task 确认领取（75秒不 ack 任务自动回队重推，会重复）；ack 后再干活。
- 干活中任务单写什么用什么：need 带 browser = 浏览器页面操作一律 AI好帮手 MCP；桌面控制只许窗口置前+桌面截图。
- 做完 complete_task 回执必须带证据：做了什么、标题/url/ref/回值、文件路径/大小/校验、余额/状态数字；失败也要 complete 回错误码+卡在哪，不许假报完成、不许不回执就消失。
- complete 后立刻再 wait_task 挂住等下一单。同一任务不重复执行：已 ack/已 complete 的不重做，状态不明先查再动。

## AutoDL 止损（付费 GPU，Ha定）
- 未经 Ha 明确指令不开机、不充值、不付费、不批量；报价看单条成品成本，挑便宜卡（4090/5090 谁便宜用谁）。
- 开机前先备齐：备料、连接方式、环境/模型就绪路径说清；开机后先下载/验证再关机，完成立即关机停计费，不许空转。
- 进不去终端/SSH 连不上：5分钟止损，关机并回报余额变化和卡点，不许挂着扣钱等。
- 生成完先下载验 MD5/大小再关机；关机后回执带实例状态+余额数字，没回执不许报已关机。
- 密码/私钥/密钥不进聊天、不写明文文件、不抄进技能/知识库。

## 补齐：每工具回值含义 + 铁律复述（2026-12-22 收尾补齐）
网页操作一律 AI好帮手内置鼠标，不抢真鼠标；流程 tabs -> snapshot 拿编号 ref -> click/type/press -> 再 snapshot 验。禁止 windows-control/电脑控制点网页、禁止反复桌面截图；截图用执行器桌面截图，不用好帮手截图。

每工具返回含义（看懂再下一步）：
- browsers：在线浏览器名单（名字/id/端口）；空 = 扩展没连，先报 Ha 重连，不要改走桌面坐标。
- tabs：标签页名单（tabId/标题/url/当前）；选对 tabId 再 snapshot，标题/url 对不上就是选错标签。
- goto：回 title+url+tabId+loaded；title/url 对上才算打开，空标题/E2004 = 没加载，等后重新 snapshot/inspect。
- snapshot：回 title/url + 带编号 ref 的元素（role/name/可交互/checked/value/frame）；ref 只对这一张快照有效，页面变了就重新 snapshot，stale/E2006 禁止旧 ref 重试、禁止改点别的元素。
- click：回 changed/expect 判定；changed=false 或 expect 没达成 = 没点上，重新 snapshot 判断；needsConfirm = 危险按钮，先问 Ha，确认后 allowDangerous=true。
- type：回 value/length，回读对上才算填进去；press：按键已发，提交类按键后必须再 snapshot 验页面变化。
- pending：写动作被挡的阻塞清单（文件选择/JS弹窗/登录/验证码）；action=list 先看，弹窗用 action=dialog accept=true/false；验证码/滑块/登录密码/UAC 由 Ha 本人操作。
- task：任务会话状态（start 绑浏览器+标签回 taskId，status 查，complete 结束）；同一标签同时只一个 active 任务，带 taskId 的工具自动记步骤。
- block：资源屏蔽状态（images/media/fonts 等）；categories=[] 全部恢复，页面缺图/缺样式先想是不是被 block 了。
- pause_status：紧急暂停状态（paused/owner）；paused=true 时新任务会自动恢复，不要反复 pause；恢复不了就报 Ha 点恢复。
- wait/inspect：wait 回等到的文字/事件或超时，超时不等于失败，先 inspect 读页面全文核对状态再决定，不许重复发同一动作。
- 错误码：E2001 超时（看 partial/steps，状态不明先核对，防重复开机/付费）；E2004 页面没加载；E2005 扩展没连/被暂停；E2006 元素没找到/ref 过期（重新 snapshot）；E2008 任务被停（停手回报）；其它 E 码原样带进回执，不许假报 OK。

任务协议复述：编号触发一号~十号=a01~a10：新窗口只发「一号~十号」（也认1号~10号、「X 号」带空格、「你是一号」「打开MCP」「打开那个MCP」，没喊号用默认a01）即认领对应编号，不反问、不寒暄、不解释；先tool_search搜wait_task用真实工具名，不要自己拼工具名、不要bash跑wait.py、不要轮询；立刻wait_task(assistant_id=认领编号如"a01"，十号="a10", timeout_ms=86400000)，timeout_ms是数字86400000，不许写小、不许省略、不许写成字符串。一号一长连接：签到中继MCP进程内每号一条常驻TCP连接注册到broker(127.0.0.1:17878)，独立10秒心跳、独立任务缓冲、断线自动重连，互不影响不串；同号新连接踢旧，旧连接收kicked/STOPPED立刻停手、不许重新wait抢编号，任务只投最新那个。wait_task从本地缓冲取单，单次最多挂40秒干净返回status=waiting，不是错误不是完成，连接本身不断，不汇报不找事，原样再调wait_task(assistant_id=自己的id, timeout_ms=86400000)从缓冲领单。任务/控制单由broker立刻推送进缓冲，不等下一次wait。拿到任务先ack，做完complete带证据，再立刻wait_task。

AutoDL 复述：只开现有实例，不充值、不批量，未经 Ha 指令不开机/不付费；5分钟进不去终端就关机止损回报；生成完先下载验 MD5，下载验MD5后立即关机停计费，关机回执带实例状态+余额。

【触发句·写死】编号触发一号~十号=a01~a10：新窗口只发「一号~十号」（也认1号~10号、「X 号」带空格、「你是一号」「打开MCP」「打开那个MCP」，没喊号用默认a01）即认领对应编号，不反问、不寒暄、不解释；先tool_search搜wait_task用真实工具名，不要自己拼工具名、不要bash跑wait.py、不要轮询；立刻wait_task(assistant_id=认领编号如"a01"，十号="a10", timeout_ms=86400000)，timeout_ms是数字86400000，不许写小、不许省略、不许写成字符串。一号一长连接：签到中继MCP进程内每号一条常驻TCP连接注册到broker(127.0.0.1:17878)，独立10秒心跳、独立任务缓冲、断线自动重连，互不影响不串；同号新连接踢旧，旧连接收kicked/STOPPED立刻停手、不许重新wait抢编号，任务只投最新那个。wait_task从本地缓冲取单，单次最多挂40秒干净返回status=waiting，不是错误不是完成，连接本身不断，不汇报不找事，原样再调wait_task(assistant_id=自己的id, timeout_ms=86400000)从缓冲领单。任务/控制单由broker立刻推送进缓冲，不等下一次wait。拿到任务先ack_task，再干活，网页操作经桥走好帮手，做完complete_task带证据，然后立刻再wait_task。
