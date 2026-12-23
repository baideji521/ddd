# WorkBuddy 多账号任务调度（脱离客户端）

给 6 个账号（483 / 8310 / 6113 / 0020 / 5779 / 6309）下任务、收结果。
不启动 WorkBuddy 桌面端，不切换登录态，不需要重启客户端。

## 怎么跑

```
wb accounts
wb run "把这段文案改成 30 秒口播稿：..." --account 8310
wb run "任务..." --account all --concurrency 3
wb run "任务..." --account 483,5779 --policy cheap
```

参数：
- `--account` 账号名 / 逗号分隔 / `all`
- `--policy auto`（默认）先免费模型，额度用完自动降级；`free` 只免费；`cheap` 直接最便宜
- `--profile text|lite|full` 工具档位，直接决定 token 开销（见下表）
- `--dir` 任务工作目录（默认 `workspace\<账号>`）
- `--concurrency` 并发账号数（默认 1）
- `--force` 无视「今天已停用」强制跑
- `--json` 输出结构化结果

```
wb run "写三条小红书标题" --profile text        # 纯文本，最省
wb run "整理 workspace 里的 csv" --profile lite  # 需要读写文件
wb reset --account 5779     # 清除某账号当天的停用/免费用尽标记
```

## Token 开销（实测）

agent CLI 每次请求都会重发内置系统提示 + 工具 schema，所以有个固定底座：

| `--profile` | 工具 | 单次输入 token | 适用 |
|---|---|---|---|
| `text` | 全关 + 精简系统提示 | **~2.5k** | 写作、改写、问答、翻译、分析 |
| `lite` | Read/Write/Edit/Glob/Grep/Bash | ~4.6k | 读写工作目录里的文件 |
| `full` | 全部（默认） | ~12.1k | 完整编码/跑命令任务 |

注意：**带工具的任务按轮次累加**。同一条"读文件再总结"，`lite` 两轮实测 9.4k 输入 token；
`full` 多轮能到 20k+。所以能用 `text` 就别用 `full`。

## 模型策略

- 免费：`hy4-flash`（0.00x）
- 降级：`deepseek-v4.1-flash`（0.11x，最便宜的付费模型）
- 某账号免费额度耗尽会被记到 `state\account-<账号>.json`，当天不再浪费免费请求
- **兜底模型也用尽 → 该账号当天停用**，`--account all` 会自动跳过它；
  确需强跑用 `--force`，想提前解封用 `wb reset --account <账号|all>`
- 限流/网络类临时错误不会触发停用，只降级或直接报错

```
wb reset --account all
```

## 结构

| 路径 | 作用 |
|---|---|
| `wb.py` | 调度器：解密令牌 → 起 headless CLI → 收结果 |
| `wb.cmd` | 双击/命令行壳 |
| `runs\` | 每次任务的完整记录（提示词、模型、用量、结果） |
| `state\cli-<账号>\` | 每个账号独立的 CLI 会话目录，互不串 |
| `workspace\<账号>\` | 每个账号的默认工作目录 |

## 说明

- 令牌由 `D:\WorkBuddy签到v18\_internal\signin.py` 的 Electron 解密助手在本地解出，
  只通过环境变量传给子进程，不落盘；跑完即失效于进程。
- 走的是 copilot.tencent.com 的 agent 接口（内置 CodeBuddy CLI，lite-wb 打包版），
  带完整工具能力（读写文件、跑命令）。
- 机器上残留的 HTTP_PROXY 默认不继承；需要代理时设 `WB_ALLOW_PROXY=1`。
