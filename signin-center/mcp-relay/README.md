# 签到中心 MCP 中转（mcp-relay）

一个 stdio MCP + 签到中心内置执行器。任务写在 `inbox\*.json`：

- **shell / file / program / desktop / python / powershell / job / ssh / scp_put / scp_get**：签到中心客户端内置执行器直接执行并写 `outbox`，本地 AI 全程不参与、token=0。
- **type=ai**：按 `assistants.json` 登记表分派给某个 Cherry 助手的 `inbox-ai\<id>\` 队列；助手用 `wait_task` 服务端阻塞等待（零模型呼叫），干完 `complete_task` 回执，再静默等待。

绿灯在签到中心标题栏显示（绿=就绪 / 红=离线），`heartbeat.json` 每 10 秒更新。

> 旧版是本地 AI 常驻轮询 inbox（没活也烧 token），已按 `MCP详细搭建指令_要点.md` 改版。

## 绿灯

默认探活 `http://127.0.0.1:8490/healthz`，返回 2xx/3xx 即视为绿灯。绿灯不亮时 `process_inbox` 整批跳过，不执行、不移动任务。

可覆盖的环境变量：

| 变量 | 默认 | 说明 |
|---|---|---|
| `RELAY_ROOT` | 本目录 | 队列根目录 |
| `RELAY_GREEN_URL` | `http://127.0.0.1:8490/healthz` | 绿灯探活地址 |
| `RELAY_GREEN_TIMEOUT_MS` | `3000` | 探活超时 |
| `RELAY_TASK_TIMEOUT_MS` | `120000` | 单个任务超时 |
| `RELAY_MAX_OUTPUT_CHARS` | `200000` | stdout/stderr 截断长度 |

## 目录

```
mcp-relay/
  inbox/           待处理任务（*.json）
  processing/      已抢占/正在执行（成功后移到 done）
  done/            已处理任务
  outbox/          执行结果 <任务名>.result.json
  inbox-ai/<id>/   某助手的 AI 任务队列（wait_task 从这里取）
  processing-ai/   助手已领取、正在处理的 AI 任务
  assistants.json  助手登记表（id/名字/模型/能力/状态/探针）
  heartbeat.json   执行器心跳（10 秒更新）
  examples/        示例任务
```

## 任务格式（JSON，不设白名单）

```json
{ "id": "t1", "type": "shell", "command": "echo hi", "cwd": "D:\\某目录", "env": {}, "timeoutMs": 30000 }
```

```json
{ "id": "t2", "type": "file", "op": "write", "path": "outbox\\note.txt", "content": "hello" }
```

`op` 支持 `read` / `write` / `append` / `delete` / `list` / `copy` / `move` / `mkdir` / `stat` / `exists`（copy/move 的目标字段 `dest`）。相对路径基于 `RELAY_ROOT`。

```json
{ "id": "t3", "type": "program", "command": "C:\\Program Files\\Python312\\python.exe", "args": ["-c", "print(1)"], "cwd": "D:\\", "env": {} }
```


```json
{ "id": "t4", "type": "python", "code": "print('hi')", "cwd": "D:\\", "timeoutMs": 30000 }
{ "id": "t5", "type": "powershell", "code": "Get-Date" }
{ "id": "t6", "type": "desktop", "op": "windows" }
{ "id": "t7", "type": "desktop", "op": "click", "x": 500, "y": 300, "expect_title": "签到中心", "screenshot": "after" }
{ "id": "t8", "type": "job", "op": "start", "job_id": "long1", "code": "import time; time.sleep(600)", "lang": "python" }
{ "id": "t9", "type": "job", "op": "log", "job_id": "long1", "lines": 50 }
```

- **python / powershell**：直接传 `code` 运行（stdin 喂脚本，不拼命令、无黑窗口），回 stdout/stderr/退出码。
- **desktop**：`op` = `screenshot`（存 PNG 回路径，可选 path/x/y/width/height）/ `windows`（列窗口）/ `focus`（按 title 激活）/ `click` / `double_click` / `right_click` / `move` / `scroll`（delta 格数，正上负下）/ `drag`（x,y→x2,y2）/ `type`（文本，中文可打）/ `key`（如 `ctrl+c`、`enter`）。输入类操作支持 `focus_title`（先激活目标窗口）与 `expect_title`：当前前台窗口标题不含该串就拒绝执行并回报实际标题（防点错）；`screenshot: "before"|"after"|"both"` 附带截图路径；回执含执行后前台标题。
- **ssh / scp_put / scp_get**：系统 OpenSSH（`C:\Windows\System32\OpenSSH\ssh.exe`），`host` 可用 `~/.ssh/config` 别名；只用密钥/config 认证，任务单传 `password` 会被拒绝；`BatchMode=yes` 防卡密码提示，`StrictHostKeyChecking=accept-new`（可用 `strict_host_key_checking` 覆盖）；scp 回字节数。
- **job**：长活后台跑。`op=start`（`command` 一行 cmd，或 `code`+`lang=python|powershell`，可选 `job_id`/`cwd`）返回 pid，日志写 `jobs\<id>.log`、状态 `jobs\<id>.json`；`op=status|log|stop` 查/看尾行/停（连子进程）。

> 安全提醒：按用户选择**不设白名单**，任务写什么就执行什么。只在本机可信来源使用；不要把 inbox 暴露给不可信输入。

## MCP 工具（v2.1：7 个主工具 + 手脚/实用工具）

| 工具 | 作用 |
|---|---|
| `wait_task(assistant_id)` | 阻塞等待自己队列的任务；无任务一直阻塞，模型零呼叫 |
| `complete_task(id, ok, evidence, stdout_tail)` | 写回执，任务归档 done |
| `register_assistant(...)` | 登记/更新助手行 |
| `list_assistants()` | 返回登记表摘要 |
| `submit_task(task_json)` | 校验字段后投递任务到 inbox |
| `get_result(id)` | 读回执；没完成返回 pending |
| `health()` | 执行器/绿灯/队列/助手在线数 |


手脚/实用工具（2026-12-20 新增，内部投递 inbox 由签到中心执行并等回执）：

| 工具 | 作用 |
|---|---|
| `desktop_windows()` | 列可见窗口（标题/句柄/位置/前台） |
| `desktop_screenshot(path?,x?,y?,width?,height?)` | 截图存 PNG 回路径 |
| `desktop_focus(title)` | 按标题激活窗口 |
| `desktop_click(x,y,button?,double?,expect_title?,screenshot?)` | 点鼠标，expect_title 防点错 |
| `desktop_move(x,y)` / `desktop_scroll(delta,x?,y?)` / `desktop_drag(x,y,x2,y2)` | 移/滚/拖 |
| `desktop_type(text,expect_title?)` | 打字（中文可打） |
| `desktop_key(keys,expect_title?)` | 按键/热键，如 ctrl+c |
| `python_run(code,cwd?,args?,timeoutMs?)` | 直接跑 Python 代码 |
| `powershell_run(code,cwd?,timeoutMs?)` | 直接跑 PowerShell 代码 |
| `job_start(command?/code?+lang?,cwd?,job_id?)` | 长活后台跑 |
| `job_status(job_id)` / `job_log(job_id,lines?)` / `job_stop(job_id)` | 查/看日志/停长活 |
| `file_op(op,path,dest?,content?)` | 文件读写删列/复制/移动/建目录/stat/exists |
| `ssh_run(host,command,user?,port?,timeoutMs?)` | SSH 跑远程命令（host 可用 ~/.ssh/config 别名，只用密钥，不许传密码） |
| `scp_put(host,local,remote,user?,port?)` | scp 上传文件到远程 |
| `scp_get(host,remote,local,user?,port?)` | scp 从远程下载文件 |

兼容工具（保留）：`green_light` / `relay_status` / `peek_inbox` / `process_inbox` / `run_task` / `outbox`。

> 注意：`server.js` 是 stdio 子进程，改版后需要在 Cherry Studio 里重启/重连 `signin-hub-mcp-relay` 才能看到新工具（设置 → MCP → 重连）。

## 自检

```bash
cd D:\签到中心\mcp-relay
node selfcheck.js
```

## 在 Cherry Studio 注册

由助手通过 MCP 管理器注册（stdio，`command` = `C:\Program Files\nodejs\node.exe`，`args` = `["D:\签到中心\mcp-relay\server.js"]`）。默认注册为**未激活**；到 设置 → MCP 启用并信任后才生效。

## 回滚

停用/移除 Cherry 里的 `signin-hub-mcp-relay` 即可；本目录可整体删除，不改动其它签到中心文件。
