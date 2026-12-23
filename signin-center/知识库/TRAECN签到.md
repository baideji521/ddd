# TRAE CN 签到（挂件 + 凭据续期 + 本地模型中转）

> 最后更新：2026-12-14
> 本文件是 TRAE CN 这套本机工具的知识库文档。

## 一句话

针对 **TRAE CN（国内版）客户端** 的本机工具集：**多账号签到、凭据续期、额度查询**，
以及一个把 TRAE 模型转成 **OpenAI 兼容接口**的本地中转（端口 8480），供 OpenCode 等客户端使用。

## 位置与入口

| 项 | 值 |
|---|---|
| 目录 | `D:\签到中心\apps\trae`（原 `D:\TraeCN签到`） |
| 桌面快捷方式 | `TRAE签到.lnk` → `TRAE签到.exe` |
| 挂件 | `启动.bat` 或 `TRAE签到.exe` |
| 只启动中转 | `启动中转.cmd`（端口 8480） |
| 命令行签到 | `签到.cmd` |
| 计划任务 | `安装计划任务.cmd` |
| 源码运行 | `_internal\trae_launcher.py`、`_internal\trae_relay.py --port 8480` |
| 合集内 | 签到中心的「TRAE」Tab |

## 能力总览

| 能力 | 状态 | 说明 |
|---|---|---|
| 多账号签到 | ✅ | 每账号独立设备号，支持手动/定时 |
| 凭据续期 | ✅ | 自动（10~14 天随机阈值）+ 手动立即续期 |
| 额度查询 | ✅ | 独立窗口：调用次数/输入/输出/命中率/剩余积分 |
| 连签统计 | ✅ | 本地 T+1 累进，「刷新凭据」时归零 |
| 模型中转 | ✅ | OpenAI 兼容，原生 tool_calls、会话续接、缓存命中 |
| 接入 OpenCode | ✅ | provider `trae<acct>` / `trae<acct>`，共 36 个模型 |
| 挂件 UI | ✅ | PyQt5，启动秒开（快照渲染），窗口位置记忆 |
| 破甲（政策注入） | ⚠️ | 走正规字段 `global_rule`，效果取决于政策文本 |
| 上游排队提示 | ✅ | 静默等待 + 心跳保活，不污染对话 |

## 账号

当前 **3 个**：`<acct>`、`<acct>`、`<acct>`。

### 换账号的正确姿势（重要）

| 做法 | 结果 |
|---|---|
| 在客户端点「退出登录」再登另一个 | ❌ 客户端会调 `ClearRefreshToken`，**旧账号 refreshToken 被服务端吊销**，以后切不回来 |
| 先 `bind` 存快照，再点「≫ → 本地清除登录凭据（不吊销）」 | ✅ 旧快照仍有效，两份都能用 |
| 直接 `use 账号` | ✅ 把快照写回客户端并重启，完全不用登录 |

### 多账号签到的规则（重要）

签到积分服务端**按设备**算（看请求头 `x-device-id`），同一台电脑默认每天只能领一次。
本工具给**每个账号分配独立设备号**，所以多账号可以各自每天签到：

```json
{"name": "6309", "device_id": "4484286180595962"}   // 真实设备号
{"name": "8310", "device_id": "4484286180595963"}   // 顺延 +1
```

- 第一个账号用真实设备号，后面每个 +1（`account_device_id()` 自动分配，稳定不变）
- 手动改：`accounts.json` 的 `device_id` 字段
- 若服务端加强校验（返回 9004/9095 且换号无效），把 `device_id` 改成另一个 16 位数字再试
- 引擎按 `last_run_at` 从早到晚排序，每天第一个签的账号会自动轮换

## 架构

```
OpenCode
   │  POST http://127.0.0.1:8480/v1/chat/completions
   ▼
trae_relay.py（本地中转，OpenAI 协议 ⇄ TRAE 协议双向翻译）
   │  AES-256-GCM 加密请求体 + 设备指纹头
   ▼
https://api5-normal.mchost.guru/api/agent/v3/create_agent_task
   │  SSE: task_created / model_config / thought / tool_call /
   │       history / token_usage / request_wait_in_queue / turn_completion
   ▼
中转翻译回标准 OpenAI 流（content / reasoning_content / tool_calls / usage）
```

**单一通道措**：只用 Solo agent（`create_agent_task`）。不用文本通道
`/api/ide/v1/chat`——它拿不到原生 tool_calls、没有会话续接、也查不到真实缓存。

## 核心机制

1. **请求加密与设备指纹**：请求体 AES-256-GCM 加密（`trae_agent_crypto.py`），模板来自
   真实抓包 `accounts/agent_template.json`（40+ 字段 / 112 工具 / 52 技能）。
   鉴权与设备头按账号生成（`x-device-id` / `x-machine-id` / `x-os-version`），
   每个账号一套，混用会被上游判成异常设备。
2. **会话复用与「断轨」检测**：中间换过别家 provider 会导致会话断轨，中转会改发完整对话，
   这是正常保护行为。
3. **工具双向翻译**：自动推导，无硬编码名单。
4. **`thought` / `reasoning_content`**：映射到 OpenAI 的 reasoning 字段。
5. **缓存命中**：SSE 不报，要查账单。
6. **并发与心跳**：单账号并发默认 2，SSE 心跳默认 1 秒。
7. **破甲（政策注入）**：走 `global_rule` 正规字段。

## 凭据与续期

云端 `Cloud-IDE-JWT` 有效期 **14 天**，到期必须换新。续期链三级：

```
1) Node 助手（trae_helper.js）：Trae CN.exe + ELECTRON_RUN_AS_NODE=1 → BoringSSL 发 ExchangeToken
2) 纯 Python（urllib + ECDSA 签名）：同样 body/header，走系统网络栈
3) 客户端兜底（主力）：改 storage.json 里该账号的 expiredAt 为过去
   → 带调试端口重启 TRAE → 客户端自己用 refreshToken 换新 token
   → CDP 抓渲染进程真实注入的 Authorization → 落盘 → 写回客户端
```

为什么 1、2 常失败：网关对非客户端原生网络栈返回 `20403 Token device not match`。
所以第 3 级是主力。

触发时机：挂件每 6 小时检查，剩余 **< 3 天**自动续；也可手动点卡片「续期」；
`签到` 前也会检查一次。

```powershell
python _internal\trae_refresh.py ensure 8310     # 剩余 <3 天才续
python _internal\trae_refresh.py refresh 8310    # 强制续
python _internal\trae_refresh.py read            # 看解密出来的凭据
```

凭据存放：`accounts/<账号>/` 下
`token.json`、`cloudide.json`、`device_identity.json`、`device_key.json`、`renew_policy.json`。

## 模型

模型清单从客户端 `state.vscdb` 导出，共 **36 个**，含倍率、上下文、推理档位：

```
trae-auto  Kuka-T  minimax-m4  Doubao-Seed-Code  mimo-v2.6-flash
glm-5.3-flash  qwen3.8-flash  minimax-m3.1-flash  deepseek-v4.1-flash
DeepSeek-V4-Flash  Doubao-Seed-2.1-Turbo  qwen-3.7-plus … glm-5.4
```

导出到 OpenCode 的模型由 `accounts/model_state.json` 决定（默认 3 个）。
倍率按时间窗算闲时折扣（周一至五 00:00-09:00 / 12:00-14:00 / 18:00-24:00，周末全天）。

```powershell
curl http://127.0.0.1:8480/v1/models
```

## 日志与排查

日志按天分文件，**保留 3 天**，单文件超 32MB 自动切 `.1`：

| 文件 | 内容 |
|---|---|
| `logs\relay-YYYY-MM-DD.log` | 人读流水（启动/预热/完成/断轨/排队） |
| `logs\req-YYYY-MM-DD.jsonl` | 结构化请求记录（每请求一行） |
| `logs\inbound-YYYY-MM-DD.jsonl` | 原始请求体（仅 `TRAE_DUMP_IN=1`） |

`req.jsonl` 关键字段：`kind`（REQ/STREAM/DONE/FAIL）、`frames`、`text_chars`、
`reason_chars`、`tool_frames`、`t_first`、`elapsed`、`finish`、`empty_stream`、
`retry_no_history`、`queue`、`dropped_tools`、`tok_in`、`tok_out`。

排查顺序：
1. `GET /healthz` 看账号、凭据剩余天数、预热状态、日志状态
2. `logs\relay-*.log` 找「断轨」「空流」「排队」「失败」
3. `logs\req-*.jsonl` 按时间定位该请求，看 `finish` 和错误原文
4. 需要原始请求时开 `TRAE_DUMP_IN=1` 复现一次

### 调试端点

| 端点 | 内容 |
|---|---|
| `GET /healthz` | 账号、剩余天数、续期阈值、破甲、预热、日志状态 |
| `GET /usage` | 今日用量（按账号/模型） |
| `GET /poja` | 破甲档位、注入位置、命中统计 |
| `GET /v1/models` | 可用模型及倍率/上下文 |

## 配置项（环境变量）

| 变量 | 默认 | 说明 |
|---|---|---|
| `TRAE_RELAY_UPSTREAM` | `https://api5-normal.mchost.guru` | 上游地址 |
| `TRAE_MODEL_REQUEST_PARALLEL_LIMIT` | `2` | 单账号并发上限 |
| `SSE_HEARTBEAT_SECONDS` | `1` | SSE 心跳间隔 |
| `TRAE_SEND_HISTORY` | `auto` | 是否下发上游历史 |
| `TRAE_HISTORY_IDS_MAX` | `20` | 单会话历史 id 上限 |
| `TRAE_LOG_KEEP_DAYS` | `3` | 日志保留天数 |
| `TRAE_LOG_MAX_BYTES` | `33554432` | 单日志文件上限 |
| `TRAE_DUMP_IN` | 空 | 设为 `1` 落盘原始请求体 |

## 常见问题

### OpenCode 里回复一片空白
1. `GET /healthz` 看中转是否活着、预热是否成功
2. 看 `logs\relay-*.log` 有没有「空流」或「断轨」
3. 若 `req.jsonl` 里 `empty_stream=true`，说明上游确实没返回内容——通常是该模型当前
   不可用或排队，换模型即可

### 工具报 `Search path does not exist`
工具参数被截断导致。确认运行的是修复版：`request_arguments` 应是完整 JSON。

### 切模型后像"忘记前面聊了什么"
看 `relay-*.log` 是否有「会话断轨」。断轨是正常保护（中间用了别家 provider）。
频繁断轨且上下文很大时，可 `/new` 开新会话。

### 上游排队很久没反应
免费模型（如 Kuka-T）高峰期可能排队几百位。中转静默等待并保持心跳，不往正文写提示。

### 模型报 404 / 不可用
该模型服务端未对本账号开放。`/v1/models` 列的是客户端缓存的全部模型，
实际可用性以调用结果为准。

### 卡片显示「查询失败」
先看 `logs` 和 `GET /healthz`；凭据过期会明确提示「需重新登录」。

### 签到显示「需重新登录」
凭据过期。在 TRAE 客户端重新登录，然后点挂件「刷新当前账号凭据」。

### 刷新凭据失败「调试端口起不来」
客户端没带调试端口启动。关闭 TRAE 后重新打开，或用挂件里的「去登录」。

### 签到成功但余额没变
连签统计是本地 T+1 累进，积分到账与显示可能不同步。

### 开机自启设置了但不生效
检查启动目录下的 .bat 是否还在，以及 exe 路径是否被移动过（**目录搬家后要重建**）。

## 2026-12-14 变更

### 账号掉线后重新登录，不用重启挂件

用户报的现象：TRAE 有账号掉了 → 启动客户端重新登录、刷新凭证 →
挂件还是显示失败，**非要重启挂件才正常**。

两层原因：

1. **缓存标志是个永久开关**。合集补丁里：
   ```python
   if getattr(self, "_hub_offline", False) or _OFFLINE["on"]:
       return      # ← 一旦为 True，永远不联网
   ```
   `_hub_offline` 本意是「启动用缓存秒开、跳过**那一次**刷新」，但它从不
   复位。于是之后的 `refresh`、每 300 秒的 `_auto_refresh`、每分钟的
   `_auto_sign_check` 全被永久拦死。现在只跳过启动那一次。

2. **凭据恢复后没有触发查重**。现在直接盯
   `apps\trae\accounts\*\cloudide.json` 的 mtime，客户端重新登录一改写
   凭据，4 秒内自动强制联网重查（`panels/trae.py::_watch_credentials`）。

> 同样的问题对 WorkBuddy、千问都成立，三处面板都改了。

### 中转不再跟随挂件退出

`start()` 以前「在跑就先 `_kill_old_relay()`」，`on_widget_exit()` 又调
`stop()`。升级/重启挂件一次，中转就死一次。现已改为：在线就沿用，
退出不停。

### 源码改动自动重载（免手动重启）

每 3 秒比对 `_internal\*.py` 的 mtime，变了自动重载。
`TRAE_RELAY_AUTORELOAD=0` 关闭。交火采用**握手式**：新进程绑定端口成功
后才写 `.reload-ready`，旧进程看到才退；否则会出现端口无人监听的
`ERR_CONNECTION_REFUSED` 空窗。

## 2026-12-12 变更

1. 目录从 `D:\TraeCN签到` 搬到 `D:\签到中心\apps\trae`
2. 合集里接入手动刷新：点「刷新」一定联网，不受今日缓存影响
3. 合集启动时复用已有的 8480 中转，没跑才用 `TRAE签到.exe --cli-relay` 拉起