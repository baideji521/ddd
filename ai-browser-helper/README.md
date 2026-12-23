# AI好帮手浏览器（v2.0.0）

让 AI 通过 MCP 操控你的**真实浏览器**。不再给任何单个桌面软件打工——任何开了 MCP 的 AI 客户端（Cherry Studio 等）都能连接并控制。旧版目录已不存在，报告副本在 `docs\`。

## 架构

```
AI 客户端 (MCP Client, stdio)
        │
        ▼
mcp-bridge (Node，本地小桥，只监听 127.0.0.1，无密钥)
        │  WebSocket
        ▼
AI好帮手浏览器扩展 (chrome.debugger / CDP)
        │
        ▼
真实浏览器（真实登录态、本机授权、桌面软件可达）
```

四条规则：
1. **无密钥**：不配对、不填令牌。扩展常驻重试，AI 开 MCP 拉起小桥后自动连上。
2. **多浏览器按端口**：每个浏览器一个名字 + 专属端口（17601–17610），AI 先 `browsers` 选目标。
3. **防点错**：`snapshot` 给编号并带 generation，页面导航/SPA 路由后旧编号自动作废；AI 按编号操作，点前校验可见/遮挡/元素身份、危险按钮要显式允许、点后复核页面变化。过期编号禁止自动重试。
5. **iframe**：`snapshot(allFrames=true)` 收跨 origin iframe 元素（OOPIF 子会话），点击坐标自动加偏移链换算到主视口。
6. **技能**：`skills/ai-browser/SKILL.md` 是给 AI 客户端的操控技能（观察→编号动作→复核），在 Cherry Studio 等客户端里挂上本 MCP 时一并启用该技能。
4. **本机权限**：网页唤起桌面软件、回调 127.0.0.1、本地文件进出，是内置浏览器做不到的独有能力。

## 安装

### 1. 装扩展
1. Chrome/Edge 地址栏打开 `chrome://extensions`，开「开发者模式」。
2. 「加载已解压的扩展程序」→ 选 `D:\ai-browser-helper`。
3. 点工具栏图标，给这个浏览器起个名字（如「Chrome主号」），确认端口（默认 17601）。多个浏览器各装一份、各占一个端口。

### 2. 装 MCP Server
需要 Node.js 18+。在 `D:\ai-browser-helper\mcp-bridge` 已 `npm install` 过；若换了机器重新执行：
```
cd D:\ai-browser-helper\mcp-bridge
npm install
```
在 Cherry Studio 的 MCP 设置里添加服务器：
- 类型：stdio
- 命令：`node`
- 参数：`D:\ai-browser-helper\mcp-bridge\index.js`

（可选）需要 `evaluate` 工具时，给该 MCP 进程设环境变量 `ABH_ENABLE_EVALUATE=1`；默认关闭以保证安全。

## 工具集（29 个，核心如下）

| 工具 | 作用 |
|---|---|
| `browsers` | 列出在线浏览器（名字/id/端口），每次先确认目标 |
| `tabs` | 列出目标浏览器的标签页 |
| `open` / `goto` | 新开标签 / 当前标签导航 |
| `snapshot` | 编号快照（可交互元素+文本），操作前必取 |
| `screenshot` | 截图（支持全页） |
| `click` / `type` / `press` / `scroll` / `select` | 按编号操作；危险按钮需 `allowDangerous` |
| `wait_for` | 等文字或选择器出现 |
| `console_network` | 控制台日志与网络请求缓冲（各 500 条） |
| `dialog` | 处理 JS 弹窗（alert/confirm/prompt） |
| `ai_chat` | 走 Gemini/DeepSeek 配方发消息/文件并取回 JSON |

典型流程：`browsers` → `tabs`/`open` → `snapshot` → `click(ref)` / `type(ref,text)` → `snapshot` 复核。

## 安全与边界

- 小桥只监听回环地址，扩展靠 hello 自报；命令只从 MCP 通道进。无密钥的残余风险：本机已运行恶意程序理论上可冒充，按取舍接受。
- `evaluate` 默认关闭；`goto` 任意 URL、危险按钮都有限制。
- 附加标签时 Chrome 显示「正在调试」横条（消不掉），同标签不能开 DevTools。
- `chrome://`、扩展页、商店页无法控制，会明确报错。
- 不做：密码库、自动付款、绕验证码、原始 CDP 暴露、Playwright/Puppeteer。

## 开发

```
node --check src/*.js src/cdp/*.js src/recipes/*.js popup/*.js mcp-bridge/*.js
node --test tests/*.test.js
```
单文件不超过约 400 行；模块可独立单测；日志前缀统一 `[AI好帮手浏览器]`；不出现旧「剪辑师」字样与端口。

## 回滚

旧版目录已删除；回滚靠 git/备份副本。停用扩展在 `chrome://extensions`。
