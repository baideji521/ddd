# GitHub 调研：ChatGPT 网页反代方案（2026-12-19）

> 目标：为「网页 AI 中转」找成熟开源方案，对照改进自写的 web_relay.py。

## 一、找到的相关项目（按相关度排序）

### 1. lumingya/universal-web-api ⭐ 最相关
- **本质**：和我做的完全一致——接管浏览器里已登录的 AI 网页，转成 OpenAI/Anthropic 兼容 API。
- 已适配 10 站：ChatGPT / DeepSeek / Gemini / Claude / Kimi / 通义千问 / Grok / 豆包 / AI Studio / Arena。
- 关键能力（我该对齐的）：
  - `config/sites.json` **热更新选择器**（我目前选择器写死在代码里，改版就失效——这是最大差距）
  - 流式 SSE + **工具调用转译** + 参数纠错 + 多模态 + **超长文本文件粘贴**
  - 标签页池生命周期、请求历史、日志、选择器测试、浏览器状态诊断
- 技术栈：FastAPI + **DrissionPage**（浏览器驱动）+ `app/core/parsers`（流式监控与响应解析）
- [cite:d6b78db2-1][cite:d195029d-2]

### 2. gpt-web-gateway (stufently) ⭐ 真·流式的关键参考
- Docker + Chrome 驱动 chatgpt.com，OpenAI SDK 兼容。
- 多轮 conversation_id、**OpenAI-style streaming**、thinking modes、image gen/edit。
- **关键设计**：有 `stuck detection`（卡住检测）+ 请求队列 + Retry-After。
- 安全警告写得很实：`/login` 是浏览器远程控制面，必须绑 localhost + API_KEY。
- [cite:d195029d-1]

### 3. guberm/chatgpt-web-provider
- Playwright 持久化 Chromium profile，SSE 流式 + **`new_session` 强制新会话**（正是我要的会话隔离开关）。
- 明确标注：浏览器后端本质脆弱（UI/Cloudflare/选择器随时变），仅供个人内部用。
- [cite:d6b78db2-2]

### 4. aurora-develop/aurora（token 直连，非浏览器）
- 用 refresh_token/session_token 直连 ChatGPT Web 后端（不走浏览器 UI）。
- 支持 **Tool Calling 模拟**：ChatGPT Web 不原生支持 function calling，Aurora 用 `<tool_call>` 文本协议模拟，注入 system prompt 并解析 `<tool_call>` 块成标准 tool_calls。
- 这条路更稳但依赖 token（违反用户「不做密钥/配对」约束），仅作对照。
- [cite:589e4151-4]

### 5. 其它（历史/归档）
- dqzboy/ChatGPT-Proxy、Chanzhaoyu/chatgpt-web、lanqian528/chat2api、zhaees/chatgpt-proxy —— 都是 accessToken/反向 cookie 直连，或已归档。不是浏览器驱动，不采用。[cite:269eced1-1][cite:269eced1-2][cite:589e4151-2][cite:589e4151-1]

## 二、真·流式的正确做法（源码级确认）

### 核心机制：拦截 backend-api SSE，不是读 DOM

来自 gpt-web-gateway 源码 `src/lib/conversation-read.js` 的权威说明：

> ChatGPT web app 与 `chatgpt.com/backend-api/*` 通信：
> - `POST /backend-api/conversation` → SSE 流（assistant 回答）
> - 两种线上格式：
>   - legacy：每个 `data:` 是完整 message 对象（parts 携带到目前为止的全文，替换语义），`data: [DONE]` 结束
>   - **delta（2024+）：`{p,o,v}` JSON-patch 事件** —— `add` 带初始消息、裸 `{"v":"..."}`/`{"o":"append"}` 追加文字、`{"o":"patch"}` 批量操作、`{"type":"message_stream_complete"}` 结束本轮
> - **读这些 payload 远比从 DOM 抓 innerText 稳健**（DOM 随时改版）

**关键结论**：真·逐字流式的数据源 = 浏览器页面自己发起的 `POST /backend-api/conversation` 的 SSE 响应。
拿到它的方式：
1. CDP `Network.enable` + 监听 `Network.requestWillBeSent` 匹配 `/backend-api/conversation`，拿到 requestId；
2. 监听 `Network.responseReceived` / 直接 hook `fetch`/`XHR`（注入页内脚本）拿到流式响应体；
3. 把 SSE 的 delta（`append` 事件）逐条转成 OpenAI `delta.content`。

> 我当前 web_relay.py 是「轮询 DOM innerText」，所以做不到真逐字（ChatGPT 生成时 DOM 不逐字更新）。
> 要改真流式，必须换成拦截 backend-api SSE。

### gpt-web-gateway 还提供的健壮性细节（可抄）
- `isFinalAssistantMessage`：只认 `role=assistant + recipient=all + content_type=text + channel=final` 的消息，排除 tool_call（content_type=code/plugin）和 reasoning（thoughts/reasoning_recap）。
- `extractTurnAnswer(data, {notBeforeSec})`：轮询时用 `notBeforeSec` 拒绝旧 user 消息，避免把上一轮回答当成本轮。
- `conversation_id` 是 UUID，用正则校验（防注入，因为要拼进 URL）。
- 回答完成判定：`status=finished_successfully` / `end_turn=true` / `meta.is_complete=true`。

### SdxSdySdz/chatgpt-web-proxy 的 CDP 细节（可抄）
- 纯 Python + CDP（无第三方依赖），`--cdp-port 9222` 连 Chrome remote debugging。
- 推荐「独立标签页模式」：单独拉一个不可见 Chromium，只转移 cookies，不抢鼠标/不切当前窗口。
- 用 CDP WebSocket 协议直接发命令，自己实现 SSE 转发。

[cite:19939031-1][cite:2c0f5366-2][cite:41968c86-5]

## 四、中转怎么协调上游/下游（源码级）

以 SdxSdySdz/chatgpt-web-proxy（纯 Python + CDP，3531 行）为标本，完整协调闭环如下：

### 4.1 请求入口 → 预处理
```
do_POST → _authenticate → 路由校验 → prepare_request(body)
  → PreparedRequest{ model, prompt, attachments, stream, reasoning_effort, protocol_token }
```
- 只认 `/v1/chat/completions` 和 `/chat/completions`；未知路由直接 404 + `close_connection=True`（防止 body 字节污染下一条）。

### 4.2 并发与目标分配（completion_target）
```
self._slots.acquire(timeout)   # 默认 max_concurrent=1，忙则 BrowserBusyError
→ isolated_tabs? create_target(独立标签页) : find_usable_target()
→ Page.setWebLifecycleState(state=active)   # 后台 tab 不被冻结
→ select_web_model(target, model, reasoning_effort)
→ yield target  （finally: 释放 slot、关临时 tab）
```

### 4.3 发送（send_prompt）——上游下发
```
wait_for_ui_ready → 记 assistant_count 基线 → _set_prompt_text → _click_send（失败退 Enter）
→ 轮询确认被接受：user_count/assistant_count 增长 或 generating，否则 BrowserRuntimeError
```

### 4.4 响应轮询（iter_response_snapshots）——上游收
```
while: get_chat_state(target)   # 每 0.35s 读 DOM：assistant 文本/停止按钮/错误
  → 有新文本就 yield current_text（快照语义）
  → started 后稳定 3 次 / 命中 completion_sentinel → return
  → 错误 / 超时 → 异常
```

### 4.5 下游 SSE 转发（_handle_stream）——协调的核心约束
```
first_snapshot → role=assistant 帧
后续 snapshot:
  if snapshot.startswith(sent_text):  delta = snapshot[len(sent_text):]  # 只发增量
  else: 报错「ChatGPT 重写了已流出的文本，DOM 流无法表达为 append-only SSE」
最后 finish_reason=stop + [DONE]（可选 usage）
```
**核心约束：下游 SSE 必须 append-only（只增不改）。**
上游 DOM 是"快照替换"语义（每次返回全文），中转做差量后转成 append-only 流。

### 4.6 我的实现 vs 它的差异
| 环节 | 它 | 我(web_relay.py) |
|---|---|---|
| 并发 | _slots 信号量(max=1) | 无锁，多请求可能抢同一 tab |
| 发送确认 | user_count/assistant_count 增长才认为接受 | 只发不确认 |
| 响应读取 | 0.35s DOM 快照 + append-only 差量 | 0.25s DOM + 文本指纹 |
| 下游 SSE | 严格 append-only（startswith 校验） | 直接 delta=text[printed:] |
| 会话/模型选择 | select_web_model 按模型切换网页 UI | 固定默认模型 |
| 独立标签页 | isolated_tabs 不抢焦点 | 直接用用户当前 tab |

[cite:984b806c-2][cite:2c0f5366-2]

## 五、高星项目 chat2api 的权威协调/翻译机制（3838★）

> 用户纠正：之前 DOM 轮询法不行。真正的反代是 token 直连 `backend-api/conversation`。

### 5.1 核心：不驱动浏览器 DOM，直接调上游接口

chat2api（lanqian528，3838★）与 aurora（2596★）的共识：
**反代 = 翻译官，双向翻译：**

**上游方向（下游 OpenAI → 上游 chatgpt.com）：**
`messages[]` + `model` → 翻译成 `POST /backend-api/conversation` 的 `chat_request` JSON：
```python
chat_request = {
  "action": "next",
  "conversation_mode": {"kind": "primary_assistant"},
  "force_use_sse": True,           # 强制 SSE
  "messages": chat_messages,        # 由 api_messages_to_chat 翻译
  "model": self.req_model,
  "parent_message_id": uuid4(),
  "conversation_id": ...            # 续接时带
  # + 一堆伪装字段（client_contextual_info 屏幕尺寸等）
}
```
headers 加 `accept: text/event-stream` + sentinel token（proof/chat-requirements）。

**下游方向（上游 SSE → 下游 OpenAI）：**
上游返回的每个 `data:` chunk 是**完整 message 快照**（不是增量），
`stream_response()` 用 `part[len_last_content:]` 做差量，转成下游的增量 `delta.content`：
```python
new_text = part[len_last_content:]   # 快照 - 已发 = 增量
delta = {"content": new_text}
len_last_content = len(part)          # 更新已发基准
```
还要处理：status=in_progress / finished_successfully、content_type=text/code/execution_output/multimodal_text、引用(citation)、图片等多模态。

### 5.2 会话续接（关键）
- 上游用 `conversation_id` 显式续接：请求体里带 `conversation_id` 字段，同会话继续。
- `parent_message_id` 每轮新 uuid（挂在新一轮树上）。

### 5.3 高星项目的"协调"总结（翻译官视角）
```
下游 OpenAI 请求 → [翻译1: messages→chat_request] → 上游 chatgpt.com
下游 OpenAI 响应 ← [翻译2: SSE快照→差量delta] ← 上游 SSE
```
两个翻译都**纯协议层**，不碰浏览器 DOM。这就是高星项目和我之前 DOM 轮询的本质区别。

[cite:24abc226-1][cite:04c507ba-1][cite:28b69884-3]

## 六、结论（最终定论）

1. **之前的 DOM 轮询/塞输入框方案 = 走弯路**。高星项目（chat2api 3838★、aurora 2596★）全部用 token 直连 `backend-api/conversation`。
2. **但 token 直连违反用户「不做密钥/配对」约束** —— 需要 accessToken / refresh_token，正是用户明确不做的。
3. **矛盾点**：
   - 真·流式、稳定反代 → 必须 token 直连（要密钥）
   - 不做密钥 → 只能浏览器驱动（DOM 轮询，伪流式、脆弱）
4. **可执行的中间路线**（折中，不需要用户手动密钥）：
   - 仍然走浏览器驱动（不违反约束），但**拦截浏览器自己发出的 `backend-api/conversation` 请求的 SSE 响应**（CDP Network 域），而不是轮询 DOM。
   - 这样：登录态用浏览器已有的（用户已登录），不需要用户提供 token；但能拿到真·SSE 流做逐字。
   - 这正是 gpt-web-gateway 的 `READ_VIA_BACKEND_API` 思路：`intercepted backend-api SSE deltas are the streaming source`。

### 下一步最该做
**用 CDP Network 域拦截 ChatGPT 页面自己发的 `POST /backend-api/conversation`，读它的 SSE 响应体，把 delta 转给下游。** 这同时满足：不碰用户密钥（用浏览器登录态）+ 真·逐字流式（原生 SSE）。

[cite:19939031-1][cite:41968c86-5]

## 三、对我当前实现的关键启示

### A. 真·流式：拦截网页 SSE，而不是轮询 DOM（最重要）
- 我现在的实现是 **250ms 轮询答案节点 innerText**。实测发现：ChatGPT 网页在生成时**不是逐字更新 DOM**，而是生成完一次性填入 → 所以「逐字 delta」是「读完一次性拆字」，不是真的实时。
- 开源项目的做法（universal-web-api 的 `app/core/parsers`、gpt-web-gateway 的 streaming）是**监听浏览器网络层，拦截 chatgpt.com 后端发的 SSE 流**，把那些 delta 原样转成 OpenAI 格式。这才是真·逐字。
- → 下一步：在 CDP 层挂 `Network.webSocketFrameReceived` / 或直接监听 ChatGPT 的 `conversation` 流式接口，拿到原生 delta，而不是轮询 DOM。

### B. 选择器外置（sites.json 热更新）
- 我把 ChatGPT 的选择器硬编码在 web_relay.py。改版就失效。
- 应改成 `config/sites.json`（选择器 + 发送键 + 答案定位 + 停止标记），每站一份，运行时热加载。这正好是 universal-web-api 的核心设计。

### C. new_session 开关
- guberm/chatgpt-web-provider 的 `new_session` 参数 = 我的「新会话/老会话」判定。可显式暴露成请求参数，让客户端能强制开新会话。

### D. 会话键做法被印证
- gpt-web-gateway 用 `conversation_id` 多轮续接 —— 和我用「x-opencode-session 会话头 + tab 保持」是同一思路，网页侧都靠"同一个会话/tab"续接。

### E. 安全红线（必须遵守）
- 所有项目一致强调：这玩意儿绝不能暴露公网，必须绑 127.0.0.1 + 鉴权。我的中转已绑 127.0.0.1，但仍建议加个简单的 API key 校验（可选，因为本机 only）。

## 三、结论与建议

1. **方向正确**：浏览器驱动网页 AI → OpenAI 兼容 API，是成熟做法，多个项目在做。
2. **当前最大短板**：① 不是真·流式（轮询 DOM 而非拦截网络 SSE）；② 选择器硬编码。
3. **建议下一步**（按优先级）：
   - P0：改真·流式 —— 用 CDP `Network` 域拦截 ChatGPT 后端 SSE，转发原生 delta（真逐字）。
   - P1：选择器外置成 sites.json，热更新，4 站统一。
   - P2：加 `new_session` 显式参数 + `stuck detection`（答案卡住超时检测）。
   - P3：安全加固（可选 API key，本机 only 已是底线）。
4. **不采用**：token 直连方案（aurora/chat2api）—— 违反用户「不做密钥/配对」约束。
