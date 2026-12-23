---
name: ai-browser
description: 用 AI好帮手浏览器 MCP 操控用户真实 Chrome/Edge 完成网页任务：查资料、填表、登录后操作、本机授权唤起桌面软件、iframe 内点击。凡是要打开网页、点按钮、填表单、下载上传、读页面、处理弹窗，或用户说用某个浏览器/端口操作时，先用本技能。核心是编号快照防点错：观察→按编号动作→复核，禁止猜坐标、禁止旧编号重试。
---

# AI好帮手浏览器操控技能

## 架构链（Ha定版，2026-12-22）
- 链：1号 → MCP（ai-browser-helper，只做客户端） → 常驻桥（共享口 17698，中转/解释器，全系统只有一个） → AI好帮手扩展 → 浏览器。
- MCP 永不监听/抢 17601-17610（那是桥接扩展的口），永不报端口占用；日志/browsers 回值写「已接已有桥/客户端模式」就是正常可用，不许说好帮手坏了、不许杀桥进程、不许改用电脑控制。
- 身份触发：Ha 只说「你是一号」或「打开那个MCP」就是叫你接单（1号=a01、2号=a02、3号=a03、4号=a04、5号=a05、6号=a06），立刻 wait_task(assistant_id=自己的编号, timeout_ms=86400000) 挂住，不反问；waiting 原样再调，先 ack，网页用好帮手，complete 带证据。
- 停手闸门：被 stop 后手脚工具回 STOPPED 立刻停手，complete(ok=false, evidence含stopped) 后回 wait_task；不许自己 clear_stop/resume。


你操控的是用户**真实浏览器**（真实登录态、真实 IP、本机文件与桌面软件可达），不是隔离的内置浏览器。能力对齐内置浏览器的方法：先观察页面结构，按编号动作，动作后复核；截图只作辅助，不靠截图猜坐标。

## 铁律（防点错）

1. **先 snapshot，后动作**。click/type/select 只用最新一份快照的编号（ref），不猜 CSS、不猜坐标、不凭记忆点。
2. **编号只在当下有效**。页面导航、SPA 路由、弹窗打开/关闭、列表刷新后，旧编号作废。返回 `stale` / 「已过期」时：重新 snapshot，重新选编号。**绝不能拿旧 ref 在新快照上重试**——同一个数字很可能已经是别的元素。
3. **一次一个动作，动作后复核**。click 后看返回的 `changed`，再 snapshot 确认落点；`changed:false` 不要连点，先看现场（可能被遮挡、要等加载、或要点的是同名另一个）。
4. **同名元素看上下文**。多个「确定/删除/查看」时，结合 role、name、相邻文本、所在区域判断；分不清就 snapshot(mode=screenshot) 看位置，或问用户，不要赌。
5. **危险动作先确认**。发送、提交、发布、删除、付款、下单类返回 `needsConfirm` 时停下向用户确认，确认后才带 `allowDangerous=true`。付款、转账、删账号永不自动执行。
6. **验证码/密码停手**。遇到验证码、短信码、密码输入，停下来让用户自己处理；不绕验证码、不索要密码。
7. **不串台**。多浏览器时先 `browsers` 看名字/端口对照，用户指定哪个就锁定哪个；快照编号只在该浏览器有效，换浏览器必须重新 snapshot。

## 工具面（17 个，evaluate 开启时 18 个）

browsers / tabs / goto / snapshot / click / type / press / scroll / select / upload / wait / inspect / pending / task / ai_chat / block / admin。合并工具靠 kind/action/mode 分发，如 inspect(kind=console)、pending(action=resolve)、task(action=start)。直接 MCP 控制，不用网页 AI 中转（wait_ready/send_prompt/read_answer/chat_state 已撤）。旧工具名默认不存在，不要调用 open/screenshot/wait_for 等旧名。

## 标准流程

```
browsers            确认目标浏览器（名字/端口），多开时必须选定
tabs / goto       选标签或打开目标页（goto newTab=true 新开，否则跳当前标签）
wait                等关键文字/元素出现（kind=text/event/ready）（慢页面先等，不要急着 snapshot 扑空）
snapshot            拿编号快照；内容多按 nextOffset 用同 token 翻页
click / type / select / press / scroll   按编号动作
snapshot            复核结果，再决定下一步
```

- 读长文/长回复用 `inspect(kind=text)` 一次拿全文，不要逐页翻 snapshot。
- 图标按钮、画布、快照看不懂的布局用 `snapshot(mode=screenshot)` 看图，再回 snapshot 找编号；截图坐标不能直接点。
- 表单：逐个 type，填完 snapshot 核对每个字段值，再点提交；提交属危险动作，走确认。
- 搜索类任务：goto(newTab=true) 搜索页 → type 关键词 → press Enter → wait 结果 → snapshot 选结果链接。
- 下拉框用 select 按值选，选完复核显示值。

## iframe（cookie 弹窗 / 登录框 / 支付框 / 嵌入表单）

- 快照里找不到目标、或页面明显有嵌入框时，用 `snapshot(allFrames=true)` 把 iframe 内元素收进来，再按编号点；坐标换算由工具完成，不要自己算偏移。
- 跨 origin iframe 元素同样按编号操作；返回坐标换算失败/stale 时重新 snapshot，不要改用截图坐标硬点。

## 本机授权与桌面软件（真实浏览器独有）

网页唤起桌面软件（自定义协议）、回调 127.0.0.1 本地服务、用本地证书/UKey、读本地文件，这些内置浏览器做不到，真实浏览器可以。流程照常：snapshot 找授权/打开按钮 → click → 等待桌面软件或回调页 → snapshot 复核授权结果。桌面软件弹窗不在浏览器里时，告诉用户去点，不要反复点网页按钮。

## 文件与下载

- 上传：snapshot 找到 file input 的 backendNodeId，用 `upload(mode=direct)` 给本地文件路径；文件选择器 pending 期间用 `upload` 默认流程；给完 snapshot 复核附件已出现再发送。
- 下载：click 下载后用 `inspect(kind=downloads)` 查状态/保存路径，确认完成再报告；卡住用 `admin(action=cancel_download)`。
- 给 Gemini/DeepSeek 发文件取 JSON 用 `ai_chat` 配方，不要自己在页面上一步步模拟。

## 省流量与调试

- 图片多的页面先 `block(categories=["images"])` 再操作，省流量也快；需要看图时恢复。`inspect(kind=blocked)` 看拦了多少。
- 页面报错/按钮没反应：`inspect(kind=console)` 看控制台与网络请求，判断是前端错误、接口失败还是被拦，再决定重试或报告。
- JS 弹窗（alert/confirm/prompt）用 `pending(action=dialog)` 处理；被 pending 挡住先 `pending(action=list)` 看阻塞项；处理完重新 snapshot。
- `evaluate` 默认关闭，不要依赖它；原始 CDP 入口已从工具面移除。任务会话用 `task(action=start/status/resume/complete)`，救场用 `admin`。

## 会话锁与多 AI

同一标签同时只允许一个 AI 写操作。返回锁冲突时不要硬抢：等对方完成、换标签，或报告用户。`force_unlock` 只在确认对方已崩溃/卡死时用，并说明原因。长任务定期 `lock_heartbeat`，做完 `release_lock`。

## 失败恢复对照

| 现象 | 处理 |
|---|---|
| stale / 已过期 | 重新 snapshot，重新选编号 |
| 被遮挡 | 先关浮层/cookie 弹窗（allFrames 找关闭钮），或 scroll 后重新 snapshot |
| 不可见 | scroll 到附近，重新 snapshot；或 onlyVisible=false 全量找 |
| changed:false | 不要连点；wait 后 snapshot 看是否延迟生效 |
| 扩展未连接 | 让用户确认浏览器开着、扩展启用、MCP 已打开；不要假装已操作 |
| chrome:// / 扩展页 / 商店页 | 控不了，明确告诉用户，换普通网页 |
| needsConfirm | 向用户确认后再 allowDangerous |
| 验证码/登录失效 | 停手让用户处理，处理完重新 snapshot |

## 完成标准

报告结果时说清：用了哪个浏览器、做了什么、复核证据（页面变化/字段值/下载路径/订单号等）。没复核到的不要说成功；部分完成就说清卡在哪一步、下一步需要用户做什么。

## 丝滑打法（像熟手一样操作）

丝滑 = 少步数、少扑空、少问用户。每一步都想清楚「这一步的返回能让我直接做下一步吗」。

1. **开局一次到位**：先 `browsers` 确认目标浏览器在线，再 `tabs` 看已有标签——目标页已开就复用，不要重复新开。页面慢就先 `wait(kind=text)` 等关键文字，不要 snapshot 扑空再重试。
2. **快照选对模式**：只要点按钮/填表，用 `snapshot(mode=interactive)`，体积小、编号清晰；要读内容用 `inspect(kind=text)`；看布局/图标才 `snapshot(mode=screenshot)`；页面大就分页或 `query` 缩小范围。不要一上来全量 snapshot 把上下文塞爆。
3. **动作带 expect**：click/type 时带上期望结果（出现某文字/URL 变化/标题变化），工具会轮询等它成立再返回。带了 expect 就不用动作后 sleep 猜时间，也不用多拍一次快照确认。
4. **用 diff 看变化**：动作后 `snapshot(mode=diff)` 只看变了什么，判断是否生效；没变化先 `wait` 再看，不要连点。
5. **一口气走完，不中途汇报废话**：多步任务自己连续执行，只在卡住（验证码/危险确认/pending 需要用户）或完成时说话。不要每点一下就问用户「下一步怎么办」。
6. **失败先自救**：stale→重拍；被遮挡→关浮层或 scroll；changed:false→wait 后 diff；锁冲突→等或换标签；扩展未连接→报告并给出检查项。同一种失败重试不超过 3 次，第 3 次还失败就换思路（换模式、inspect console 看报错），不要原样硬重试。
7. **报告带证据**：完成时一句话说清做了什么 + 复核证据（页面文字/字段值/文件路径/订单号）。没证据不说成功。

### 三个标准套路

**查资料**：`goto(newTab=true)` 搜索页 → `wait(kind=text)` 等结果 → `snapshot(mode=interactive)` 选链接 click（带 expect=目标页特征文字）→ `inspect(kind=text)` 读全文 → 需要翻页再 snapshot。

**填表单**：`snapshot(mode=interactive)` 找全部字段 → 逐个 type（每个带 expect 或填后 diff 核对）→ select 选下拉 → snapshot 核对所有字段值 → 提交是危险动作，先向用户确认内容再 allowDangerous。

**下载文件**：click 下载（带 expect）→ `wait(kind=event, types=[download_completed])` 等完成 → `inspect(kind=downloads)` 拿保存路径报告。不要点完就报成功。

**网页 AI 发文件取 JSON**：直接 `ai_chat(provider=gemini/deepseek, message, files)`，配方自动找对标签/新开，不要自己在页面模拟点击，也不要把消息发到别的 AI 站点标签里。

**本机授权**：snapshot 找授权按钮 click → 若弹 external_protocol pending，向用户确认后 `pending(action=resolve, userConfirmed=true)` 再 click 一次 → `wait(kind=event)` 等回调 → snapshot 复核授权成功。桌面软件自己的弹窗让用户点，不要反复点网页。

### 反模式（看到自己要这么做就停）

- 猜坐标、猜 CSS、凭记忆点旧编号
- 动作后 sleep 固定秒数代替 wait/expect
- 全量 snapshot 反复拍、逐页翻长回复
- changed:false 还连点同一按钮
- 每一步都问用户、把技术选项抛给用户选
- 没复核就报告成功；失败只说「失败了」不说卡在哪、试过什么

## 多维度完善：像 Muse 一样丝滑的完整打法

### 1. 决策维度：先想后动
- 接到任务先在心里拆成「目标页 → 关键元素 → 动作 → 复核证据」四段，再动手。说不清复核证据的任务，先想清楚再点。
- 能一次观察解决的不要分三次：snapshot 前先决定 mode（interactive/text/screenshot/diff），不要全量拍完再补拍。
- 互不依赖的只读观察可以连着做（tabs+inspect），写动作必须串行、一次一个。
- 不确定的同名元素、危险按钮、金额/订单类，先停下来确认；其余自己决定，不要把技术选项抛给用户。

### 2. 观察维度：看得准又省 token
- 点按钮填表：snapshot(mode=interactive)。读文章/回复：inspect(kind=text)。看布局/图标/画布：snapshot(mode=screenshot) 后回编号快照定位。动作后看变化：snapshot(mode=diff)。
- 页面元素多时用 query 按关键词筛、limit/offset 分页，不要把整页塞进上下文。
- iframe 内容（cookie/登录/支付/嵌入表单）snapshot(allFrames=true)；找不到目标先想是不是在 iframe 里。
- 慢页面先 wait(kind=text) 等关键文字，不要 snapshot 扑空；加载中标志消失再动作。

### 3. 动作维度：一次到位
- click/type 带 expect（期望文字/URL/标题），工具轮询等成立；带了 expect 不再 sleep、不再多拍确认照。
- 表单逐字段 type，填完 snapshot 核对全部值再提交；下拉用 select 按值选并复核显示值；日期/文件类先看格式要求再填。
- 搜索：goto(newTab=true) → type 关键词 → press Enter → wait 结果文字 → snapshot 选链接。
- 滚动找元素：scroll 后重新 snapshot，编号以最新为准；不要凭旧编号点已滚走的元素。
- 下载：click 带 expect → wait(kind=event, download_completed) → inspect(kind=downloads) 报路径。上传：upload 后 snapshot 复核附件出现再发送。

### 4. 状态维度：不丢上下文
- 长任务用 task(action=start) 绑浏览器+标签，后续工具带 taskId 自动记步骤；中断后 task(action=status/resume) 续上，不要从头乱点。
- 多浏览器先 browsers 选定并锁定，编号不跨浏览器用；多标签先 tabs 确认目标页已开就复用，不重复新开。
- 被 pending 挡住先 pending(action=list) 看清是什么（dialog/file_chooser/external_protocol/登录/验证码），处理完重新 snapshot。
- 锁冲突不硬抢：等、换标签或报告；force_unlock 只在确认对方崩溃时用并说明。

### 5. 恢复维度：失败自救不连点
- stale→重新 snapshot 选新编号；被遮挡→关浮层/cookie 弹窗或 scroll 后重拍；不可见→scroll 附近或 onlyVisible=false。
- changed:false→wait 后 diff 看是否延迟生效，不要连点；连点是点错和重复提交的根源。
- 页面报错/按钮没反应→inspect(kind=console) 看控制台与网络，区分前端错误、接口失败、被拦截，再决定重试或报告。
- 同一失败重试不超 3 次；第 3 次换思路（换 mode、换路径、查 console），还不行就报告卡点+已试方法+需要用户做什么。
- 扩展未连接→让用户确认浏览器开着、扩展启用、MCP 打开；chrome://、扩展页、商店页控不了，明说换普通网页。

### 6. 安全维度：危险动作分级
- 发送/提交/发布/删除/下单：needsConfirm 时停下向用户确认内容，确认后 allowDangerous=true。
- 付款/转账/删账号/改密码：永不自动执行，停手让用户自己来。
- 验证码/短信码/密码：停手，不绕、不索要；登录失效让用户登录后重新 snapshot。
- external_protocol 唤起桌面软件：向用户确认后 pending(action=resolve, userConfirmed=true) 再 click；桌面弹窗让用户点。
- evaluate 默认关，不依赖；原始 CDP 已撤，不找后门。

### 7. 汇报维度：带证据、说人话
- 完成：一句话结果 + 复核证据（页面文字/字段值/文件路径/订单号/下载路径）。
- 进行中：长任务报阶段和已完成步数，不刷屏、不每点一下汇报。
- 失败：卡在哪一步、试过什么、需要用户做什么，一次说清。
- 没复核到不说成功；部分完成就说清完成到哪。

### 反模式总表
猜坐标/猜 CSS/凭记忆点旧编号；sleep 代替 wait/expect；全量 snapshot 反复拍；changed:false 连点；每步问用户；抛技术选项；没证据报成功；失败只说「失败了」；重复新开已开的标签；跨浏览器用编号。
