# 16 千问办公 QwenWorkCN（任务中心+本地中转）

> 知识源：`D:\签到中心\知识库\千问办公.md`（6640字，2026-12-14，适用客户端 2.5.1）；技能落库 2026-12-22 8号a08。

## 一句话
千问办公桌面端的本机工具集：多账号任务中心自动完成 + 余额查询 + 本地 OpenAI 兼容中转（端口 **8470**）。
**千问没有签到。** 每日收益只有「任务中心」（每天 3 个，每个 +30 积分）。

## 为什么没签到（坑，别再试）
签到功能 2026-12-12 已全移除：签到网关只认客户端自己的会话，脚本拿 OAuth token 去打必返 `AUTH_REJECTED / HTTP 401`，留着只误导。

## 位置与入口
| 项 | 值 |
|---|---|
| 目录 | `D:\签到中心\apps\qwen`（见知识源） |
| 中转 | `qwenwork_relay.py`（8470） |
| 凭据/解 | `qwenwork_auth.py`（凭据解密、端点解析、余额、device_token） |
| 多账号 | `qwenwork_accounts.py`（快照、绑定/解绑、余额） |
| 切账号 | `qwenwork_switch.py`（退出→写凭据→重启→校验） |

## 核心机制：maas token 是「签发」出来的
桌面端 OAuth token **不能直接调模型接口**（会 401）。正确做法先换通行证：用 `Authorization: Bearer <OAuth token>` 打签发接口 → `201 {access_token, base_url: https://api9.qwenwork.cn}`。该 token `iss: mule-maas-access`、`aud: mule-maas-gateway`，是独立 JWT。

## 任务中心接口
- 任务列表：`GET /api/marketing/v1/campaigns/task-center/tasks?include=ta<REDACTED>&defer_repeat_rewards=true`
- 每日名额：`GET .../task-center/task-rules` → `params.limit=3`、`progress.used`
- 点「去发起」：`POST .../task-center/tasks/{task_id}/pending`（需头 `X-Marketing-CSRF: 1`）

## 中转探活（2026-12-12 拆两种）
- `GET /healthz`：人工诊断（余额、maas token 剩余、破甲档位、今日用量）；会联网可能数秒。

## 密钥/凭据取用方式（不落明文）
- 客户端凭据：`%APPDATA%\QwenWorkCN\` 下 `Local State` → `os_crypt.encrypted_key` → DPAPI → 32 字节 AES-256-GCM 密钥 → 解 `auth-v2.dat`。
- 明文只由 `qwenwork_auth.py` 在内存里解，**不写文件、不进回执、不进技能**。
- 账号清单：`accounts\qwen-accounts.json`（唯一权威，含快照）。

## 常见坑
- 中转报「签发 maas token 失败」→ OAuth token 过期，在千问办公重新登录，等 `auth-v2.dat` 更新。
- 重启客户端后要重新登录 → `auth-v2.dat` 里的 refreshToken 是一次性的，重登一次即可。
- 每日收益来源只有任务中心，发问前先确认这单要干啥。

## 操作规矩(2026-12-22 a03补)
- **别再去试签到**：见上「为什么没签到」，`AUTH_REJECTED/401` 是设计如此，不是故障，别烧步数重试或改请求头绕。
- **优先打接口不打页面**：探活 `GET http://127.0.0.1:8470/healthz`（`kind=web tool=fetch`）；注意它会联网可能数秒，别当挂了(同14口径)。
- **读不出→截图兜底**：判"任务没完成/余额没加"前 `kind=desktop tool=screenshot` 看客户端窗口实况，再对照 `progress.used`，别空口断定。
- **中文检索/计数**：核 json/log 用 `kind=file tool=read` 读全文，别用 exec cmd findstr 数中文(E2003)。
- **CSRF 头别漏**：`POST .../pending` 必须带 `X-Marketing-CSRF: 1`，漏了会被拒。
- **改代码防入口坏**：动 `qwenwork_*.py` 前 copy 备份到 `D:\模型\<本号>\临时\`，改完 compile/冒烟，失败回滚(按03)。
- **密钥红线**：DPAPI/AES 密钥、auth-v2.dat 内容一律不外传不进回执。
