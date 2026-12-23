# ChatGPT / Grok 对当前代码的评审（2026-12-19）

> 方式：通过真实浏览器（ai-browser-helper 自己的 MCP）在 chatgpt.com 新会话与 grok.com 各问一次，同一份项目描述。
> 注意：两家都是**基于架构描述**的评审（没读源码），位置是模块级，不能当已确认缺陷。

## 总体评价

- **ChatGPT**：架构成熟度 8.3/10（架构设计 9、异常恢复 8.5、安全 7.5、并发一致性 8、测试可信度 8）。原话：「明显超过普通的 Chrome 自动化扩展，接近一个具备任务恢复、状态管理和安全控制能力的浏览器自动化基础设施」。肯定了 CDP 多 Frame 管理（OOPIF/sessionId/frameChain）、状态一致性（generation/stale/pending/任务恢复）、异常处理（dialog/fileChooser/鼠标补偿/统一错误）、可验证性（168 单测 + 17/17 真机）。
- **Grok**：「架构清晰、分层合理，核心难点（OOPIF 跨 origin、ref 生命周期、危险动作确认、后台 tab Input 丢弃、dialog/fileChooser 竞态、pending 幂等）都做了显式处理，远超多数'简单 CDP 转发'方案」，「已经是高质量的工程实现，修补后可达到生产级可靠度」。

## 两家共同点（最高优先级）

1. **WebSocket 无密钥认证**（两家都放第一位）
   - 两家都说：Origin 不是身份认证，本机其它进程可以伪造 `Origin: chrome-extension://<id>` 头连小桥。
   - 建议：启动时生成随机 token（扩展经本地配对流程拿）+ 握手校验 + 连接绑定 browserId/extensionId + 限 IP/频率/消息大小；Grok 还提了 Chrome Native Messaging 可以完全避开 TCP。
   - ⚠ 与我们的设计约束冲突：**用户明确要求"不做密钥/配对"** —— 要落地得先问用户。
2. **SW 生命周期 / debugger 重挂**（两家）
   - MV3 SW 随时被杀 → debugger detach → sessionId/frame 映射/generation/pending 可能不一致。
   - 建议：alarms + keep-alive（或 offscreen document，Muse 之前也提过）、attach 后记 sessionId、SW 重启后从 `chrome.debugger.getTargets` 恢复并校验 tabId、动作前检查 `debugger.isAttached`，失败返回明确的 debugger_detached。
3. **并发/一致性**（两家）
   - ChatGPT：`tasks.js` 的原子写 ≠ 并发安全（读-改-写会互相覆盖）→ 需要串行队列 + revision CAS + fsync；pending saga 需要 operationId/idempotencyKey，防止"操作执行完但进程崩"后重复执行。
   - Grok：pending 状态机多路径竞态（click+导航+fileChooser 同时）→ 统一锁或按 taskId mutex、写盘前 CAS 重试、导航 generation++ 时取消该 tab 的所有 pending。
4. **坐标/帧路由精度**（Grok，ChatGPT 也提"frameId 会不会复用"）
   - OOPIF + 缩放/DPR/滚动/CSS transform 容易点偏；建议 `DOM.getContentQuads` 拿真实布局盒 + 点前 hit-test（点位下的元素是不是目标），不一致返回 element_moved；要加 DPR≠1 / 嵌套 iframe / transform 的测试。
   - ChatGPT：ref 身份建议带完整 {browserId,tabId,targetId,sessionId,frameId,documentEpoch,backendNodeId}，别只靠全局 generation 判所有 Frame 的节点有效性。
5. **上传路径安全**（ChatGPT）
   - Windows 下要防 `..`、大小写、NTFS junction/符号链接、UNC、短文件名；建议 `path.resolve` → `fs.realpath` → 检查真实路径在 allowedDirs 内（**不能只用字符串 startsWith**）→ 校验类型/大小 → 打开并固定句柄 → 上传 → 再核对文件身份（防 TOCTOU）。
6. **probeUserGate 误判**（两家）
   - ChatGPT：应多信号判定（URL + DOM 结构 + AX role + input type + 上下文），普通输入框含 password 或页面出现"登录"字样不能直接认定登录。
   - Grok：误判会误拦或漏拦；确认流要返回 pendingId、evidence（文案哈希/截图）便于审计。

## 其它（中低优先级）

- **mousePressed 补偿**：两边都说还需要处理 CDP session 断开 / tab 关闭 / target crashed / mouseReleased 超时；补偿失败要返回 `input_state_uncertain` 而不是当正常释放。Grok 建议每次动作入口先发一次 mouseReleased 或维护 per-session 鼠标状态机。
- **gateWaiters 竞争**：ChatGPT——如果 dialog 事件早于 waiter 注册可能丢；建议 waiter 注册早于动作执行 + 每个 waiter 独立 actionId + finally 清超时器/监听器 + 增加"dialog 在 click 发出后 waiter 建立前到达"的测试。
- **下载**：ChatGPT——要校验下载完成文件存在/大小稳定才报成功；文件路径暴露给 AI 有隐私风险（Grok），建议默认只给文件名/大小/状态，完整路径要用户确认或白名单目录；下载事件要带 taskId/browserId。
- **event_gap**：Grok——AI 侧要强制处理 gap；关键事件（dialog/navigation/download）永不丢；可按 taskId 分区缓冲。
- **expect 轮询**：ChatGPT——URL 比较规范化、selector 要在对应 Frame 查、text 要在可见节点、轮询中导航要立刻终止旧文档检查；返回要区分 matched/reason/expected/observed。
- **evaluate**：~~默认关是对的~~，但黑名单不是沙箱（Function/间接 eval/WebAssembly 绕过）；域名白名单要精确匹配别用字符串包含；限制执行时间/返回值大小/Promise 等待；校验执行目标的 Frame 身份。
- **diff 快照**：ChatGPT——要区分节点移动/Frame 重建/节点不可见；backendNodeId 不变不代表交互信息没变。
- **可观测性/文档**：关键路径 structured log（browserId/taskId/generation/ref）；把 38 个工具的输入输出/错误码、pending 状态机图画出来；把安全模型（为什么无密钥、Origin 检查的假设）写清楚。
- **建议新增的故障注入测试**（ChatGPT 列了 12 项）：伪造 Origin 连不上、两任务同时写不丢更新、写盘时崩溃能恢复、OOPIF 导航中点击返回 stale、OOPIF session 销毁清映射、mousePressed 后断线标记不确定、dialog 与 click 并发不丢 gate、Junction 绕过被拒、上传后崩溃不重复执行、SW 被强杀后旧 ref 不可用、两个 MCP 客户端同标签正确串行、下载完成但文件未稳定不提前报完成。
