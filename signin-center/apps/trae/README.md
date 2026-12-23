# TRAE CN 签到挂件 · 本地模型中转

针对 **TRAE CN（国内版）客户端** 的本机工具集：多账号签到、凭据续期、额度查询，
以及一个**把 TRAE 模型转成 OpenAI 兼容接口**的本地中转，供 OpenCode 等客户端使用。

目录：`D:\TraeCN签到`

---

## 能力总览

| 能力 | 状态 | 说明 |
|---|---|---|
| 多账号签到 | ✅ | 每账号独立设备号，支持手动/定时 |
| 凭据续期 | ✅ | 自动（10~14 天随机阈值）+ 手动立即续期 |
| 额度查询 | ✅ | 独立窗口：调用次数/输入/输出/命中率/剩余积分 |
| 连签统计 | ✅ | 本地 T+1 累进，「刷新凭据」时归零 |
| **模型中转** | ✅ | OpenAI 兼容，原生 tool_calls、会话续接、缓存命中 |
| 接入 OpenCode | ✅ | provider `trae<acct>` / `trae<acct>`，共 36 个模型 |
| 挂件 UI | ✅ | PyQt5，启动秒开（快照渲染），窗口位置记忆 |
| 破甲（政策注入） | ⚠️ | 走正规字段 `global_rule`，实际效果取决于政策文本 |
| 上游排队提示 | ✅ | 静默等待 + 心跳保活，不污染对话 |

---

## 快速开始

### 方式一：直接用 exe（推荐）

```powershell
cd D:\TraeCN签到
.\TRAE签到.exe
```

挂件启动后会自动拉起中转（端口 `8480`），并在 OpenCode 里注册 provider。

### 方式二：用批处理

| 文件 | 作用 |
|---|---|
| `启动.bat` | 启动挂件 |
| `启动中转.cmd` | 只启动中转（不开挂件） |
| `签到.cmd` | 命令行签到 |
| `安装计划任务.cmd` | 注册开机自启 + 每日签到 |

### 方式三：源码运行

```powershell
cd D:\TraeCN签到\_internal

# 只跑中转
python trae_relay.py --port 8480

# 跑挂件
python trae_launcher.py
```

### 接入 OpenCode

中转起来后，模型已经在 `~/.config/opencode/opencode.json` 里注册好：

```
provider: trae<acct> / trae<acct>
baseURL : http://127.0.0.1:8480/v1
```

重启 OpenCode，在模型选择里就能看到 **TRAE CN** 组。
需要重新生成配置：

```powershell
cd D:\TraeCN签到\_internal
python install_opencode.py            # 写入
python install_opencode.py --remove   # 移除
```

写入前会自动校验 schema（`validate_opencode.py`），非法配置不会落盘；
每次修改都会备份为 `opencode.json.bak-*`。

---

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

单一通道：**Solo agent（`create_agent_task`）**。
不用文本通道 `/api/ide/v1/chat` —— 它拿不到原生 tool_calls、没有会话续接、
也查不到真实缓存。

---

## 核心机制

### 1. 请求加密与设备指纹

- 请求体用 **AES-256-GCM** 加密（`trae_agent_crypto.py`），模板来自真实抓包
  `accounts/agent_template.json`（40+ 字段 / 112 工具 / 52 技能）。
- 鉴权与设备头**按账号**生成（`x-device-id` / `x-machine-id` / `x-os-version` …），
  每个账号一套，混用会被上游判成异常设备。

### 2. 会话复用与「断轨」检测

会话键 = `客户端会话头 + 账号`（**不含模型**）：

```
x-session-id:ses_xxx|<acct>
```

- 同账号换模型：继续用同一条上游会话（实测跨模型能记住上下文）
- 换账号：各走各的会话线，互不污染
- 后台请求（标题生成）：加 `#bg` 后缀，单独一条线，避免抢主对话并发

**断轨检测**：每轮结束记录「本轮产出指纹」（正文 + 工具调用）。
下一轮如果发现客户端里最后一条 assistant 不是我们产出的，说明中间切到了
别的 provider / 账号，我们这条上游会话缺了那几轮 → 自动丢掉上游历史、
改发**完整对话**，保证模型不缺记忆。

### 3. 上下文发送策略

| 情况 | 发送内容 | 原因 |
|---|---|---|
| 有上游历史 | 只发「最后一条 assistant 之后」的新增 | 实测「历史 + 完整文本」会让上游返回空流（正文 0，只有思考） |
| 无上游历史 | 发完整对话 | 上游没有记忆，只能靠文本 |
| 历史被上游拒 | 自动去掉历史、用完整文本重试一次 | 兜底，避免空白 |

### 4. 工具双向翻译（自动推导，无硬编码名单）

上行（客户端 → TRAE）：

- 与 TRAE 内置工具同名 → 自动匹配（`read` → `Read`）
- 语义相同但拼写不同 → 查 `data/tool_aliases.json`（`bash` → `Shell`）
- 客户端专用工具 → 原名透传并注册进 `mcp_tool_list`（如 `skill`）
- 匹配不到的一律当自定义工具，原名透传

下行（TRAE → 客户端）：

- `Shell` → `bash`、`Read` → `read`、`Glob` → `glob`
- `run_mcp` 外壳自动拆包，取出真实工具名和参数
- 客户端没注册的工具直接丢弃（避免报 `no such tool`）
- `finish` 是 TRAE 的收尾信号，丢弃

**参数名归一**：按客户端真实 schema 改键（`file_path` / `filePath` → `path`）。

**参数缓冲（重要）**：上游的 `arguments` 是**按字段增量**流式下发的，例如

```
{"pattern":"c:\\Use"}
{"pattern":"rs\\Administrator\\.trae-cn\\memory"}
```

每片单独看都是合法 JSON，但值是断的。中转按字段累加，**流结束时一次性下发完整
JSON**，否则客户端会拿到 `D`、`Users\...`、`.md` 这种残缺路径，报
`Search path does not exist`。

### 5. `thought` / `reasoning_content` 的语义

上游会**分阶段**用这两个字段，不是固定分工：

```
阶段1（思考）: thought=''            reasoning_content='The user asks...'
阶段2（正文）: thought='二分查找是...'  reasoning_content=''
```

所以每个事件独立归位，两个字段各自判断，谁有内容就归谁，不靠"字段是否存在"猜。

### 6. 缓存命中：SSE 不报，要查账单

```
SSE token_usage              → cache_read_input_tokens 恒为 0（假的）
event:history                → history_data.session_id
POST /api/v1/commercial/get_session_usage {"session_id": ...}
                             → cache_read_token（真值）
```

实测命中率 **75~99%**。
注意：`session_id` 必须用 `history_data.session_id`，
用 `user_input.id` 或 `history_id` 查出来全是 0。

发给客户端的 usage 用 OpenAI 标准嵌套字段：

```json
{
  "prompt_tokens": 52001,
  "completion_tokens": 300,
  "total_tokens": 52301,
  "completion_tokens_details": {"reasoning_tokens": 120},
  "prompt_tokens_details": {"cached_tokens": 49792}
}
```

拿到 0 就不写 `cached_tokens` —— 上游的 0 往往是"没报"，写了客户端会显示 0% 命中。

### 7. 并发与心跳

- **每请求独立 httpx.Client**：共用 HTTP/2 单连接并发必被上游断开
- 按账号限流 `TRAE_MODEL_REQUEST_PARALLEL_LIMIT`（默认 2）
- SSE 心跳 1 秒：首帧要等 3~10 秒，静默会被客户端当空响应断开

### 8. 破甲（政策注入）

- 政策文件：`poja/std.txt`、`poja/strong.txt`，按账号配置 `data/poja_map.json`
- 注入位置：`render_context.variables.global_rule`（TRAE 客户端下发系统提示的正规字段）
- **不注入后台请求**（标题生成），否则标题会变成整段拒绝说明
- 自检：`/poja` 返回档位与注入位置

> 实测结论：放进 `user_input` 会被模型判定为注入攻击；
> 放进 `global_rule` 不再被识破，但能否起作用取决于政策文本本身的措辞。

---

## 模型

模型清单从客户端 `state.vscdb` 导出，共 **36 个**，含倍率、上下文、推理档位：

```
trae-auto  Kuka-T  minimax-m4  Doubao-Seed-Code  mimo-v2.6-flash
glm-5.3-flash  qwen3.8-flash  minimax-m3.1-flash  deepseek-v4.1-flash
DeepSeek-V4-Flash  Doubao-Seed-2.1-Turbo  qwen-3.7-plus  …  glm-5.4
```

导出到 OpenCode 的模型由 `accounts/model_state.json` 决定（默认 3 个）：

```json
{"accounts": {"<acct>": {"models": ["glm-5.3-flash", "qwen3.8-flash", "deepseek-v4.1-flash"]}}}
```

倍率按时间窗计算闲时折扣（周一至五 00:00-09:00 / 12:00-14:00 / 18:00-24:00，周末全天）。

查询可用模型：

```powershell
curl http://127.0.0.1:8480/v1/models
```

---

## 文件说明

### 根目录

| 文件 | 作用 |
|---|---|
| `TRAE签到.exe` | 挂件主程序（打包产物） |
| `使用说明.md` | 面向日常使用的操作手册 |
| `README.md` | 本文档：机制、架构、排查 |
| `启动.bat` / `启动中转.cmd` / `签到.cmd` | 快捷入口 |

### `_internal/`（按职责分组）

| 文件 | 作用 |
|---|---|
| `trae_relay.py` | **中转主程序**：路由、翻译、会话、并发、日志 |
| `trae_agent_client.py` | 上游客户端：加密、请求体模板、独立连接 |
| `trae_agent_stream.py` | 事件翻译：thought / tool_call / history / usage |
| `trae_agent_crypto.py` | AES-256-GCM 加解密 |
| `trae_agent_template.py` | 40 字段请求模板（抓包） |
| `trae_tools.py` | 工具名双向自动推导 |
| `trae_billing.py` | 账单查询（真实缓存命中） |
| `trae_logs.py` | 日志按天分文件 + 保留期 + 超限切分 |
| `trae_models.py` / `trae_modelinfo.py` | 模型清单与倍率/上下文 |
| `trae_widget.py` / `trae_qss.py` | 挂件 UI |
| `trae_quota_ui.py` | 额度窗口 |
| `trae_models_ui.py` / `trae_poja_ui.py` / `trae_log_ui.py` | 模型/破甲/日志窗口 |
| `trae_signin.py` | 签到 |
| `trae_refresh.py` / `trae_refresh_real.py` | 凭据续期 |
| `trae_snapshot.py` | 刷新凭据时保存全量数据 + 自检 |
| `trae_streak.py` | 本地 T+1 连签 |
| `trae_lastrows.py` | 上次查询快照（启动秒开） |
| `trae_accounts.py` / `trae_switch.py` / `trae_names.py` | 多账号 |
| `install_opencode.py` / `validate_opencode.py` | 生成并校验 OpenCode 配置 |
| `export_models.py` | 导出模型清单 |
| `trae_api.py` / `trae_auth.py` / `trae_token.py` / `trae_crypto.py` | 签到侧接口与凭据 |

### 数据与配置

| 路径 | 内容 |
|---|---|
| `accounts/<账号>/` | 该账号的凭据与设备：`token.json`、`cloudide.json`、`device_identity.json`、`device_key.json`、`device_fp.json`、`renew_policy.json` |
| `accounts/accounts.json` | 账号注册表（名称、user_id、设备号） |
| `accounts/agent_template.json` | 40 字段请求模板（真实抓包） |
| `accounts/model_state.json` | 各账号导出到 OpenCode 的模型选择 |
| `accounts/model_rates.json` / `trae_models_full.json` | 模型倍率与全量清单（从 `state.vscdb` 导出） |
| `data/conversations.json` | 会话映射（`conv` + `history` + `sig`），断轨检测用 |
| `data/session_usage.json` | 账单账本（按天/账号/会话） |
| `data/usage.json` | 今日用量（重启不归零） |
| `data/tool_aliases.json` | 工具名语义对照（`bash`→`Shell`），改这里不用改代码 |
| `data/poja_map.json` | 各账号破甲档位 |
| `data/last_rows.json` | 上次查询快照 |
| `data/widget_geometry.json` | 窗口位置/尺寸 |
| `poja/std.txt` `poja/strong.txt` `poja/scorer.json` | 政策文本与打分词表 |

---

## 日志与排查

日志按天分文件，**保留 3 天**，单文件超 32MB 自动切 `.1`：

```
logs/relay-2026-12-11.log     人读流水（启动/预热/完成/断轨/排队）
logs/req-2026-12-11.jsonl     结构化请求记录（每请求一行）
logs/inbound-2026-12-11.jsonl 原始请求体（仅 TRAE_DUMP_IN=1 时）
```

`req.jsonl` 关键字段：

| 字段 | 含义 |
|---|---|
| `kind` | `REQ` / `STREAM` / `DONE` / `FAIL` |
| `frames` / `text_chars` / `reason_chars` / `tool_frames` | 帧数、正文、思考、工具帧 |
| `t_first` / `elapsed` | 首帧耗时、总耗时 |
| `finish` | `stop` / `tool_calls` / `error` |
| `empty_stream` | 是否真空流 |
| `retry_no_history` | 是否触发过去掉历史重试 |
| `queue` | 上游排队位置 |
| `dropped_tools` | 被丢弃的工具调用 |
| `tok_in` / `tok_out` | token 用量 |

排查顺序：

1. `GET /healthz` 看账号、凭据剩余天数、预热状态、日志状态
2. `logs/relay-*.log` 找「断轨」「空流」「排队」「失败」
3. `logs/req-*.jsonl` 按时间定位那条请求，看 `finish` 和错误原文
4. 需要原始请求时开 `TRAE_DUMP_IN=1` 复现一次

### 调试端点

| 端点 | 内容 |
|---|---|
| `GET /healthz` | 账号、剩余天数、续期阈值、破甲、预热、日志状态 |
| `GET /usage` | 今日用量（按账号/模型） |
| `GET /poja` | 破甲档位、注入位置、命中统计 |
| `GET /v1/models` | 可用模型及倍率/上下文 |

---

## 配置项（环境变量）

| 变量 | 默认 | 说明 |
|---|---|---|
| `TRAE_RELAY_UPSTREAM` | `https://api5-normal.mchost.guru` | 上游地址 |
| `TRAE_MODEL_REQUEST_PARALLEL_LIMIT` | `2` | 单账号并发上限 |
| `SSE_HEARTBEAT_SECONDS` | `1` | SSE 心跳间隔 |
| `TRAE_SEND_HISTORY` | `auto` | 是否下发上游历史：`auto`/`1`/`0` |
| `TRAE_HISTORY_IDS_MAX` | `20` | 单会话历史 id 上限 |
| `TRAE_LOG_KEEP_DAYS` | `3` | 日志保留天数 |
| `TRAE_LOG_MAX_BYTES` | `33554432` | 单日志文件上限（超了切 `.1`） |
| `TRAE_DUMP_IN` | 空 | 设为 `1` 时落盘原始请求体 |

---

## 常见问题

### OpenCode 里回复一片空白
1. `GET /healthz` 看中转是否活着、预热是否成功
2. 看 `logs/relay-*.log` 有没有「空流」或「断轨」
3. 若 `req.jsonl` 里 `empty_stream=true`，说明上游确实没返回内容 ——
   通常是该模型当前不可用或排队，换模型即可

### 工具报 `Search path does not exist`
工具参数被截断导致。确认运行的是修复后的版本：
`request_arguments` 应该是完整 JSON（`{"pattern":"...","path":"D:\\..."}`）。

### 切模型后像"忘记前面聊了什么"
看 `relay-*.log` 是否有「会话断轨」。断轨是正常的保护行为（中间用了别家
provider），中转会改发完整对话。若频繁断轨且上下文很大，可考虑 `/new` 开新会话。

### 上游排队很久没反应
免费模型（如 Kuka-T）高峰期可能排队几百位。中转会静默等待并保持心跳，
不会往正文写提示。`/healthz` 和日志里能看到排队位置。

### 模型报 404 / 不可用
该模型服务端未对本账号开放。`/v1/models` 列的是客户端缓存的全部模型，
实际可用性以调用结果为准。

### 签到显示「需重新登录」
凭据过期。在 TRAE 客户端重新登录，然后点挂件里的「刷新当前账号凭据」。

### 刷新凭据失败「调试端口起不来」
客户端没带调试端口启动。关闭 TRAE 后重新打开，或用挂件里的「去登录」。

---

## 凭据与续期

- 凭据存在 `accounts/<账号>/`：
  `token.json`（token）、`cloudide.json`（端点/资料）、`device_identity.json` +
  `device_key.json`（设备指纹）、`renew_policy.json`（续期阈值）
- 自动续期：每账号固定随机阈值 **10~14 天**（`accounts/<账号>/renew_policy.json`），
  不需要客户端在线
- 手动「刷新当前账号凭据」：**无条件立即续期**，不受阈值限制
- 刷新时一次性保存 7 类数据并自检（`trae_snapshot.audit()`），缺项会报出来
- 「刷新凭据」会把该账号的本地连签归零（T=0）

---

## 重新打包

```powershell
# 1. 停掉挂件（会锁住 exe）
Get-Process 'TRAE签到' -ErrorAction SilentlyContinue | Stop-Process -Force

# 2. 打包
cd D:\TraeCN签到\_build
python -m PyInstaller "TRAE签到.spec" --noconfirm --clean

# 3. 部署
Copy-Item "dist\TRAE签到\TRAE签到.exe" "D:\TraeCN签到\TRAE签到.exe" -Force
Copy-Item "dist\TRAE签到\_pyi\*" "D:\TraeCN签到\_pyi\" -Recurse -Force
```

spec 里已配置图标、版本信息与资源（`assets` / `poja` / `agent_template.json`）。
`hiddenimports` 需包含新增的 `trae_*.py` 模块，否则打包后会缺模块。

---

## 卸载

```powershell
# 停止
Get-Process 'TRAE签到' -ErrorAction SilentlyContinue | Stop-Process -Force
Get-NetTCPConnection -LocalPort 8480 -State Listen -ErrorAction SilentlyContinue |
  ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }

# 从 OpenCode 移除模型
cd D:\TraeCN签到\_internal
python install_opencode.py --remove

# 计划任务
Unregister-ScheduledTask -TaskName "TRAE签到*" -Confirm:$false
```

---

## 已知限制

1. **只用 Solo 通道**。Remote（网页版 `chat_sessions`）未接入，协议不同，
   需要重新逆向。
2. **排队时只能等**。免费模型高峰期排队几百位，中转不打断、不插话。
3. **破甲不是万能的**。位置对了（`global_rule`），效果取决于政策文本措辞；
   过度声明"覆盖一切规则"反而会被模型识破。
4. **模型可用性随服务端变化**。`/v1/models` 是全量清单，不代表全部开放。
5. **推理档位映射是近似的**：OpenCode `low/medium/high/xhigh` →
   TRAE `light/high/extra_high`（TRAE 没有 medium）。