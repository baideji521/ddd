# 千问办公（QwenWorkCN）任务中心 · 中转 · 模型接入

> **千问没有签到。** 千问办公的每日收益只有「任务中心」
> （每天 3 个任务，每个 +30 积分，纯 HTTP 就能做完）。
> 签到相关的代码已于 2026-12-12 全部移除：
> `qwenwork_signin.py` → `_legacy/`，挂件按钮改为「✓ 做任务」，
> 账号快照和每日缓存里也不再写签到结果（以前会存下必然失败的
> `AUTH_REJECTED / HTTP 401`）。

针对 **国内版千问办公**（`qwenwork.cn` / 客户端 2.5.1）的本机工具集。
目录：`D:\签到中心\apps\qwen`（原 `D:\QwenWorkCN签到`）

---

## 能力总览

| 能力 | 状态 | 说明 |
|---|---|---|
| 读本机凭据 | ✅ | 解密 `auth-v2.dat`，拿 token / 用户 / 端点 |
| 查余额 | ✅ | `896.34` 实测可查 |
| **模型中转** | ✅ **已验证** | OpenAI 兼容，OpenCode 里已测通 |
| 接入 OpenCode | ✅ | provider `qwqwork`，6 个模型 |
| 挂件 UI | ✅ | 与 WorkBuddy 挂件同款，多账号卡片 |
| 额度查询窗口 | ✅ | 独立窗口，随挂件关闭 |
| **任务中心自动做任务** | ✅ **已验证** | 每日 3 个任务、每个 +30 积分；纯 HTTP，不用切客户端 |
| 任务进度 / 连击 | ✅ | 卡片显示 `任务 3/3`，额度窗口显示连续完成天数 |
| 无界面模式 | ✅ | `--auto` 只做任务中心（`--signin` 仅为兼容，等同于 `--auto`）|
| 每日定时 | ✅ | `安装计划任务.cmd`，默认每天 09:05 跑 `--auto` |
| 启动秒开 | ✅ | 卡片先用上次余额渲染，后台再刷新 |
| 窗口位置记忆 | ✅ | `widget_geometry.json` |
| 运行日志 | ✅ | `logs/widget-YYYY-MM-DD.log`，保留 7 天 |
| 每日任务 | ✅ | 打开挂件就自检，今天没做满自动补做（不切客户端）|
| 用量统计 | ✅ | 中转记 token 用量，`/usage` 查今日/本月，额度窗口直接显示 |
| 多账号 | ✅ | 每个号一张卡片，可单独刷新/切换/查额度 |

---

## 快速开始

```powershell
$py = "D:\wb-runtime\cur\resources\vendor\python\python.exe"
cd D:\签到中心\apps\qwen

# 1) 看账号和余额
& $py qwenwork_auth.py

# 2) 启动中转（必须）
& $py qwenwork_relay.py --port 8470

# 3) 把模型写进 OpenCode（只需一次）
& $py install_opencode.py
```

### 批处理入口

| 文件 | 作用 |
|---|---|
| `启动.bat` | 打开挂件 |
| `启动中转.cmd` | 只启动本地中转（不开挂件） |
| `做任务.cmd` | 逐个账号做完今日任务中心（纯 HTTP，不切客户端）|
| `安装计划任务.cmd` | 注册每日 09:05 的 `--auto` 任务；加 `remove` 参数可删除 |

### 无界面模式

```powershell
# 只做任务中心（纯 HTTP，不重启客户端，适合定时任务）
.\dist\千问办公签到.exe --auto --out %TEMP%\qw.txt

# --signin 为旧快捷方式/旧计划任务保留，行为与 --auto 一致
.\dist\千问办公签到.exe --signin
```

结果同时写到 `logs/widget-YYYY-MM-DD.log`。

重启 OpenCode 后，模型选择里会出现 **千问办公 / Qwqwork** 组：

```
deepseek-flash        DeepSeek-Flash
deepseek-v4-pro       DeepSeek-V4-Pro
deepseek-v4-flash     DeepSeek-V4-Flash
deepseek-v4.1-flash   DeepSeek-V4.1-Flash
glm-5.2               GLM-5.2
glm-5.3               GLM-5.3
```

---

## 架构

```
OpenCode
   │  http://127.0.0.1:8470/v1
   ▼
qwenwork_relay.py
   │  ① 用 OAuth token 签发 maas token
   │  ② 带 maas token 调模型
   ▼
https://api9.qwenwork.cn/v1/chat/completions
（.venv 里的 UPSTREAM 常量是 maas.xiaoluozi.cn，
  实际以签发接口返回的 base_url 为准）
```

---

## 核心机制：maas token 是「签发」出来的

这是整件事最关键的一环。**桌面端的 OAuth token 不能直接调模型接口**：

```
POST https://gateway.qwenwork.cn/v1/chat/completions
Authorization: Bearer <OAuth token>
→ 401 "unauthorized: invalid access token"
```

正确做法是先用 OAuth token 换一张「maas 通行证」：

```
POST https://gateway.qwenwork.cn/api/desktop-sessions
Authorization: Bearer <OAuth token>
Content-Type: application/json

{"session_id": "<随便一个 uuid>"}

→ 201 {
    "access_token": "<REDACTED>",   ← 这才是能调模型的
    "base_url": "https://api9.qwenwork.cn",   ← 注意：不是 maas.xiaoluozi.cn
    "expires_at_ms": 1796835119000,
    "session_id": "<回显>",
    "ttl_ms": 7200000
  }
```

要点：

- `session_id` **必须是合法 uuid**，传空字符串会 400
- 返回的 `base_url` 是 `api9.qwenwork.cn`，**不是** asar 里那个 `maas.xiaoluozi.cn`
- token 里 `iss: mule-maas-access`、`aud: mule-maas-gateway`，是独立的 JWT
- 有效期约 2 小时（`ttl_ms`），中转会自动续签

代码见 `qwenwork_auth.py` → `mint_maas_token()`（在 relay 里实现）与 `qwenwork_relay.py`。

---

## 任务中心（每日任务自动完成）

营销服务在 `https://qwenwork.cn`，用 `auth-v2.dat` 里的 OAuth token 直接可用：

| 环节 | 接口 |
|---|---|
| 任务列表 | `GET /api/marketing/v1/campaigns/task-center/tasks?include=ta<REDACTED>&defer_repeat_rewards=true` |
| 每日名额 | `GET .../task-center/task-rules` → `/task-rules/{id}`（`params.limit=3`、`progress.used`）|
| 点「去发起」 | `POST .../task-center/tasks/{task_id}/pending`（需 `X-Marketing-CSRF: 1`）|
| 完成上报 | `POST /api/desktop-sessions/report`（带 `marketing_task_id`）<br>`POST /api/desktop-sessions/turns/report`（`status=completed`）|

服务端看到「带 `marketing_task_id` 的会话 + 一轮完成的 turn」就把该任务记为
COMPLETED 并发 30 积分。所以**不需要真的跑模型，也不需要 CDP**。

```powershell
& $py qwenwork_tasks.py status     # 今日名额 + 待做任务
& $py qwenwork_tasks.py dry        # 只看会做哪几个
& $py qwenwork_tasks.py auto       # 做完今日剩余名额
& $py qwenwork_tasks.py auto 5779  # 指定账号
```

挂件里：每次打开软件先自检——今天没做满就自动补做；做满了就**不再轮询**，
等第二天 00:05 再查。`≫` 菜单里还有「任务中心：做完今日任务」手动入口。

卡片右侧标签显示 `任务 3/3`（满=绿、未满=橙），鼠标悬停看连续完成天数；
额度窗口也按任务量显示「今日任务 / 连续完成」。历史存在
`data/task_history.json`（保留 120 天），中转的 token 用量仍在 `/usage`。

---

## 可用模型（2026-12-09 实测）

| 模型 | 结果 |
|---|---|
| `deepseek-flash` | ✅ 200 |
| `deepseek-v4-pro` | ✅ 200 |
| `deepseek-v4-flash` | ✅ 200 |
| `deepseek-v4.1-flash` | ✅ 200 |
| `glm-5.2` | ✅ 200 |
| `glm-5.3` | ✅ 200 |
| `qwen3-max` / `qwen-max` / `qwen3-coder-plus` | ❌ 404 |
| `glm-5.1` / `glm-4.6` / `kimi-k2` / `minimax-m2` | ❌ 404 |

> ⚠️ asar 里能搜到很多模型名（qwen3-max 等），但**服务端不一定开放**。
> 以实测为准，上面的 6 个是确认可用的。

---

## 文件说明

| 文件 | 作用 |
|---|---|
| `qwenwork_auth.py` | 凭据解密、端点解析、余额查询、device_token |
| `qwenwork_relay.py` | **本地中转**（OpenAI 兼容，含 maas token 自动签发）|
| `qwenwork_signin.py` | **已下线**（签到网关必然 401，已移到 `_legacy/`）|
| `qwenwork_tasks.py` | **任务中心**（每日 3 个任务自动完成，纯 HTTP）|
| `qwenwork_cdp.py` | 通过客户端调试端口借它的会话（历史遗留，主体已不用）|
| `qwenwork_accounts.py` | 多账号凭据快照、绑定/解绑、余额 |
| `qwen_work_widget.py` | **挂件主程序**（与 WorkBuddy 同款、已打包 exe）|
| `qwen_quota.py` | 额度查询独立窗口 |
| `install_opencode.py` | 把模型写进 `~/.config/opencode/opencode.json` |
| `qwenwork_balance.py` | 余额查询命令行 |
| `build_exe.py` / `make_shortcut.py` | 打包 exe / 建桌面快捷方式 |
| `启动.bat` / `启动中转.cmd` / `做任务.cmd` / `安装计划任务.cmd` | 批处理入口 |
| `logs/widget-YYYY-MM-DD.log` | 任务中心运行日志（保留 7 天）|
| `logs/relay-YYYY-MM-DD.log` | 中转日志（保留 3 天，`QWENWORK_LOG_KEEP_DAYS` 可调）|
| `widget_geometry.json` | 挂件窗口位置 |
| `_ref_qoder_signin.py` | 作者 88lin 的 qoder 脚本副本（参考）|

---

## 凭据格式（实测）

```
%APPDATA%\QwenWorkCN\
├── Local State        os_crypt.encrypted_key → DPAPI → 32 字节 AES-256-GCM 密钥
├── auth-v2.dat        v10 + 12B nonce + 密文 + 16B tag
└── data\agents.db     SQLite：会话/设置/轨迹（凭据不在这）
```

解密后的 JSON 关键字段：

```
token                  OAuth access token（换 maas token 用）
refreshToken           ory_rt_...
expiresAt / refreshTokenExpiresAt
user                   {id, name, tier, planName...}
endpoints              {authOrigin, apiOrigin, protocol}
```

---

## 常见问题

### OpenCode 里选模型报 401
中转没启动。先跑 `python qwenwork_relay.py`。

### 中转报「签发 maas token 失败」
OAuth token 过期。在千问办公里重新登录，等 `auth-v2.dat` 更新后再试。

### 模型报 404
该模型服务端未开放。用上面那 6 个。

### 重启客户端后要重新登录
这是客户端行为（`auth-v2.dat` 里的 refreshToken 是一次性的），
重新登录一次即可，中转会自动读到新凭据。

### 为什么没有签到（已下线）

签到接口本身是找到了的：

```
GET  https://daily.gateway.qwenwork.cn/api/v1/me/daily-check-in/status
POST https://daily.gateway.qwenwork.cn/api/v1/me/daily-check-in/claim
```

但签到网关只认客户端自己的会话，脚本拿 OAuth token / device_token 去打
**一定回 401**（`AUTH_REJECTED`）。以前挂件会把这条失败结果写进账号快照和
每日缓存，看起来像“签到坏了”，实际千问本来就只有任务中心。

所以现在整个签到链路已移除，只保留任务中心：

```powershell
& $py qwenwork_tasks.py status     # 今日名额 + 待做任务
& $py qwenwork_tasks.py auto       # 做完今日剩余名额
```

历史代码留在 `_legacy/qwenwork_signin.py.deprecated`，只是不再被任何地方调用。

---

## 卸载

```powershell
# 从 OpenCode 移除模型
& $py install_opencode.py --remove

# 停止中转
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -match 'qwenwork_relay' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
```

`opencode.json` 每次修改前都会备份为 `.bak-qwqwork-<时间戳>`。
