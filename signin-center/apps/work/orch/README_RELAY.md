# WorkBuddy → 本地 OpenAI 中转（给 OpenCode 用）

6 个 WorkBuddy 账号的额度，包装成一个本地 OpenAI 接口。
OpenCode 里选 `wb483/hy4flash-free` 这类账号专属模型跑子智能体；**每个账号独立，互不串用**。

## 架构

```
OpenCode ──OpenAI 协议──> 127.0.0.1:8460  relay.py ──Bearer token──> copilot.tencent.com
                                  │
                                  └─ 按请求里的账号直达对应通道（不再轮询）
```

* 上游：`https://copilot.tencent.com/v2/chat/completions`（标准 OpenAI SSE，支持 tool_calls 和图片）
* 认证：`Authorization: Bearer <token>`，token 由 `wb.get_token()` 现场解密，内存缓存 25 分钟
* 上游只吃 `stream:true`，relay 负责把非流式请求改写后聚合回普通 JSON

## 启动 / 停止

```powershell
# 启动（独立进程，不挂在任何 shell 上）
Start-Process -FilePath "C:\Program Files\Python312\python.exe" `
  -ArgumentList 'relay.py','--port','8460' -WorkingDirectory 'D:\WorkBuddy签到v18\orch' `
  -WindowStyle Hidden -RedirectStandardOutput 'logs_relay.out' -RedirectStandardError 'logs_relay.err'

# 看状态
curl http://127.0.0.1:8460/healthz

# 停
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -like '*relay.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
```

## OpenCode 配置

已写进 `C:\Users\Administrator\.config\opencode\opencode.json`：

```json
"provider": {
  "workbuddy": {
    "npm": "@ai-sdk/openai-compatible",
    "options": { "baseURL": "http://127.0.0.1:8460/v1", "apiKey": "acct483" },
    "models": { "hy4-flash": { "tool_call": true }, "...": {} }
  }
}
```

**改完配置要重启 OpenCode 客户端才生效。**

可用模型只有两个（都是默认，随便选哪个都会先走免费档）：

| 模型 | 说明 |
|---|---|
| `wb483/hy4flash-free` | 483 号的免费档（其余 wb8310…wb6309 同理） |
| `wb483/deepseek-v4.1-flash` | 483 号的付费档 |

**模型链**：请求 `hy4-flash` → 免费额度用完自动改 `deepseek-v4.1-flash` → 两个都没额度就
把这个账号标为「今天停用」，接着换下一个账号。客户端写别的模型名也一律按这条链走。

## 验证过的能力

| 项 | 结果 |
|---|---|
| 流式 SSE 透传 | ✅ |
| 非流式请求（relay 聚合） | ✅ |
| function calling 往返 | ✅ 用 opencode CLI 真的写出了一个文件 |
| 图片输入 | ✅ 红色/黄色方块识别正确，hy4-flash credit=0 |
| 6 账号独立 | ✅ 每个请求按 acct<尾号> 直达单账号，未带账号返回 400 |
| 模型链降级 | ✅ 把 6 个号的免费额度全标成用尽，请求自动落到 deepseek-v4.1-flash |
| 乱写模型名 | ✅ 请求 `workbuddy/glm-5.3` 实际走 hy4-flash |

## 日志

`D:\WorkBuddy签到v18\orch\relay.log`，每行一条请求：

```
2026-12-08 10:49:08 6113 hy4-flash 流式 32 帧 6.3s in=7153 out=154
```

账号 / 模型 / 帧数 / 耗时 / 输入输出 token。

## 账号绑定（2026-12-08 起）

不再自动轮询：每个请求必须显式指定账号——`Authorization: Bearer acct<尾号>`
或模型名 `<尾号>-<模型>`。没带账号的请求直接 400。

## 注意

* relay 挂了 OpenCode 里这个 provider 会直接连不上，换成别的模型即可，不影响其它会话。
* 账号「今天停用」状态存在 `D:\WorkBuddy签到v18\orch\state\account-*.json`，`wb.cmd reset --account all` 可清。
* 走的是 WorkBuddy 的额度（免费模型 credit=0，付费模型按 credit 扣）。
