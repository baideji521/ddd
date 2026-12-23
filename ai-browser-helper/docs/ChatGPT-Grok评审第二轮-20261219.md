# ChatGPT / Grok 第二轮评审（整改后，2026-12-19）

> 方式：并行把第一批整改内容分别发给 chatgpt.com 与 grok.com（同一会话继续），等两家都出结果。

## ChatGPT 的结论

**整体判断**：「这批修改整体方向正确，而且比第一批更进一步：你开始从单纯的功能正确性转向安全边界、生命周期一致性和异常恢复正确性。182/182 单测、17/17 真机验收，说明已有回归能力得到加强。整体通过设计评审，但有 4 个地方建议继续重点核查」。

### A. 第一批改动引入的新风险（按严重度）

**P0**
1. **upload-guard：文件身份仍可能被替换**（`mcp-bridge/upload-guard.js`）
   - 大小不变不代表还是同一个文件（同 size 替换）。
   - 建议：Windows 文件身份校验（volume serial + file ID）、mtime + size 复核、高风险上传加 SHA-256、**先复制到 Node 管理的 staging 目录**（唯一名）再交给扩展。
   - **路径比较必须用目录边界判断，不能字符串前缀**（`C:\safe` 不能匹配 `C:\safe-evil`）。
2. **Frame 坐标换算：只 scale 不够**（`src/cdp/snapshot.js`、`actions.js`、`cursor.js`）
   - `x = x*k + total.x` 对纯缩放成立；但 `rotate(10deg)/skew(10deg)/scaleX(1.2)/transform-origin:center` 要**完整二维仿射矩阵**（a,b,c,d,e,f），按父子组合。
   - 还要核：iframe border、padding、visualViewport、浏览器缩放是否重复计算、DOMMatrix 乘法顺序。
3. **tasks CAS 不一定跨进程互斥**（`tasks.js`）
   - `serialize(fn)` 只保证同进程串行；两个 Node 实例同时写仍可能都读到 revision 10。
   - 建议：CAS 比较和写入在**同一把跨进程锁**内；revision 在真正写入前再看一次；rename 同文件系统；Windows 占用处理；fsync 同步目录元数据。若保证单实例，可降级。

**P1**
4. **verifyAttached 存在检查与执行的竞态**（`client.js`）：attach 后、动作前被 detach → 报错。建议 attachment epoch：每次 detach 递增，动作开始记 epoch，执行前比对；识别 `Target.detachedFromTarget`；不自动重放非幂等动作。
5. **gateWaiters 提前注册 → 注意 waiter 泄漏**：注册→runAction→（正常/异常/超时/取消）→finally 清理；监控 waiter 数量。
6. **diffSnapshots：moved 不应直接等于 stale**：moved / occluded 保留原 ref 生命周期，重算坐标，不能因为 moved 就废节点。
7. **下载 fullPath**：allowedDirs 必须同时约束「返回给 MCP 的路径 / AI 后续读文件的路径 / 实际打开的路径」，不能只控响应里显不显示。

**P2**
8. probeUserGate：「支付按钮+金额文案」在普通商品页也会同时出现 → 加支付上下文（结算区域/订单确认结构/支付表单）。
9. evaluate 子域名白名单再查：尾部点号、大小写、IDN/Punycode、端口；`evil-example.com` 不能匹配 `example.com`；`example.com.attacker.net` 不能匹配；统一用 URL.parse 后的 hostname 做边界匹配。

### B. 下一批最建议做的 3 项
1. **浏览器与任务崩溃恢复**（P1，`background.js/client.js/tasks.js/session-lock.js`）：SW 被杀重启 / Node bridge 重启 / CDP detach / 浏览器崩溃 / 动作执行一半退出 → 恢复后不重复点击/提交、不用旧 ref、不误报完成任务。**第一名的理由：长期无人值守运行的基础**。
2. **并发与状态一致性压力测试**（tasks/pending/event-bus/session-lock）：10 并发任务、多 MCP 客户端（同 tab/不同 tab）、task_resume 与 task_complete 并发、pending 恢复与 TTL 清理并发、EventBus 到 200 上限后丢事件处理。验收：不丢任务、不重复执行、不串 tab、不死锁。
3. **CDP 坐标与 Frame 全场景测试**（snapshot/cursor/actions/client）：三层嵌套 iframe、跨域 OOPIF、CSS scale、rotate/skew、滚动后偏移、浏览器缩放、iframe 动态移动、detach/reattach。验收：点击位置与目标中心一致且不点到相邻元素。

> 「下一批只做这三项，先不扩展 MCP 工具数量。」

### C. WebSocket 不做密钥/配对时怎么加固
- 先分清两种攻击者：外部网页（Origin 白名单有帮助）与**本机恶意进程（可伪造 Origin，防不住）**。「不使密钥或配对，就不能可靠证明连接方确实是你的扩展」。
- 建议保留无密钥 + 六层：**L1 只绑 127.0.0.1；L2 Origin 精确匹配（拒缺失/null/通配/前缀/其他 id）；L3 Host 精确校验（防 DNS rebinding）；L4 WebSocket 协议严格校验（握手超时 5s、消息 ≤1MB、JSON 深度、未知方法/字段、参数类型、单连接并发 8）；L5 限流（空闲 60s、连续异常 10 次断开）；L6 危险动作服务端二次检查（evaluate/上传/下载读取/外部协议/支付提交删除）**。
- 另一个无密钥方案：**Chrome Native Messaging**（Manifest 限制扩展 ID，无需 TCP/Origin）——可做原型验证，但 Windows 注册/生命周期也要管。
- 结论：保留现有 WebSocket 架构 + 六层加固，不要为安全改整个项目。

## Grok 的结论

「本批没有明显回退，主要新增风险在 upload 的 TOCTOU/Windows 与坐标 hit-test 的帧上下文。」

### A. 本批新风险
**高**
- **upload-guard TOCTOU 与 Windows 语义**：realpath + recheck size 仍有窗口（同 size 替换、检查后 symlink 被换）；Windows 上 realpath/lstat 对 junction/大小写/长路径/跨盘符行为不一致。建议：派发前 `open + fstat`（只信 fd 的 size/inode）；allowedDirs 用 `path.resolve + realpathSync` 后 **`path.relative` 判断不逃逸（`!rel.startsWith('..') && !path.isAbsolute(rel)`）**；显式拒绝 symlink。
- **sumFrameOffsets / hitTestInFrame 坐标系假设**：只乘 s + DOMMatrix 取 scale 对 rotate/skew、nested transform、visual viewport、subpixel 不够；elementFromPoint 必须在该 frame 自己的 CDP session 里、用该 frame 的 layout viewport 坐标。建议 hit-test 强制带 sessionId，失败返回 hit_test_miss 而不是笼统 stale；真机加「外层 scale + 内层 scroll + DPR≠1」用例。

**中**
- tasks CAS 合并逻辑：合并策略若不完整（漏字段/覆盖 stepLog/pending）会静默丢状态；serialize 队列某任务永不 resolve 会堵死后续 → 合并用字段白名单、队列加 per-task 超时。
- verifyAttached 竞态：getTargets 与真正 detach 之间仍有窗口 → 关键 CDP 调用捕获 detach 统一转 debugger_detached 并清会话。
- gateWaiters 提前注册：runAction 前置校验失败直接返回时 waiter 可能泄漏 → 注册与清理成对（try/finally）。

**低**
- input_state_uncertain 调用方要当硬错误；diffSnapshots 的 2px 阈值高 DPI/动画页噪声多，可做成可配置。

### B. 下一批建议做的 3 个
1. **Debugger / SW 恢复闭环**（在 verifyAttached 之上）：补「恢复后 generation/sessionId/pending 一致性」+ 中途失败统一出口。
2. **upload-guard 的 fd/inode 级 TOCTOU 收紧 + Windows 专项测试**。
3. **pending 状态机加 per-task 锁 / 导航强制 cancel**（并发 click+导航+dialog 最容易双重 apply / 泄漏 pending）。

### C. 不做密钥/配对时的 WebSocket 加固
- **连接级临时 nonce（扩展内存、不落盘不展示）**：SW 启动时 `crypto.getRandomValues(32字节)` 只存内存，握手/每条消息带上，bridge 按 Origin/extensionId 记录，不匹配即断；SW 重启自然换新 token。**「不是用户配对，只是绑定当前这次扩展实例」**。
- 更严握手：强制 `Sec-WebSocket-Protocol` 私有值；首包必须 hello（extensionId + nonce + 协议版本）否则 close；同 Origin 最多 1~2 条连接 + 连接速率限制。
- 拒绝非 chrome-extension Origin 的任何变体；Node 侧确认 remoteAddress 是 127.0.0.1/::1。
- 未完成 hello 前不接受任何工具调用；工具调用必须带当前 taskId/browserId 与 sessions 校验。
- 「若连 nonce 都不想加，至少做 2+3+连接数限制，成本最低。」

## 两家共识（下一批）

| 项 | ChatGPT | Grok |
|---|---|---|
| 崩溃恢复（SW/Node/CDP detach） | ✅ 第1 | ✅ 第1 |
| upload fd/inode 级 TOCTOU + Windows | ✅ P0 | ✅ 高 / 第2 |
| 坐标：完整仿射矩阵 / 帧上下文 hit-test | ✅ P0 | ✅ 高 |
| pending per-task 锁 / 导航强制 cancel | — | ✅ 第3 |
| 并发压力测试 | ✅ 第2 | — |
| WebSocket 加固（不改用户约束）：六层 / **内存 nonce** | ✅ 六层 + Native Messaging | ✅ **内存 nonce** + 严握手 |
