# WorkBuddy 签到（挂件 + 签到引擎 + 多开 + 本地中转）

> 最后更新：2026-12-14
> 本文件是 WorkBuddy 这套本机工具的知识库文档。

## 一句话

桌面上 `WorkBuddy签到.lnk` 打开的是一个 PyQt5 挂件，本身是外壳，背后挂着四套东西：
**多账号签到、额度查询、多开客户端、本地模型中转（端口 8460）**。

## 位置与入口

| 项 | 值 |
|---|---|
| 目录 | `D:\签到中心\apps\work`（原 `D:\WorkBuddy签到v18`） |
| 桌面快捷方式 | `WorkBuddy签到.lnk` → `WorkBuddy签到.exe` |
| 合集内 | 签到中心的「Work」Tab（解包字节码后复用同一个 Widget） |
| 绑定脚本 | `1-登录6309后双击我.bat`、`2-登回0020后双击我.bat` |

## 四个模块

| 模块 | 位置 | 作用 |
|---|---|---|
| 挂件 UI | exe 内（源码 `_internal\widget_qt_patched.py` + 字节码 `widget_qt_orig.bin`） | 账号卡片、签到状态、切换账号、多开端开关 |
| 签到引擎 | `_internal\signin.py` | 调 `copilot.tencent.com` 接口做签到 + 成长中心 |
| 本地中转 relay | `orch\relay.py` | 把 6 个账号额度包成本地 OpenAI 接口（`127.0.0.1:8460`） |
| 多开 | `D:\WorkBuddy-多开\duokai.py` | 一个账号一个独立客户端实例 |

启动流程：

```
WorkBuddy签到.exe
  └─ wrapper_entry(编译进 exe)
       ├─ wb_hook.on_widget_start()      # 同步 models.json / 拉起 relay / 看护
       ├─ 预解密 6 个账号 token 进内存缓存
       └─ 执行 widget_qt_orig.bin        # 真正的窗口代码
```

**注意**：界面是 **Python 3.13 字节码**（`widget_qt_orig.bin`），改 UI 后必须重新编译字节码并重打包 exe。

## 账号

当前 **6 个**：`2483`、`8310`、`6113`、`0020`、`5779`、`6309`。

## 主界面

```
┌─────────────────────────────────┐
│ WorkBuddy 签到          📌 置顶 │
│ 6 个账号 · 总积分 ... · N 个已签│
│ ┌─────────────────────────────┐ │
│ │ 6309   今日已签   当前       │ │
│ │ 总积分 3,006.13 连签 23 天   │ │
│ │              [切换]  [开/关] │ │
│ └─────────────────────────────┘ │
│ [⟳ 刷新] [✓ 签到完成] [☑开机自启] [≫] │
│ 更新于 21:30:45                  │
└─────────────────────────────────┘
```

| 按钮 | 行为 |
|---|---|
| ⟳ 刷新 | 重新查所有账号积分与签到状态（**手动点一定联网**） |
| ✓ 签到完成 | 后台跑 `signin.py auto`（签到 + 成长中心全套），可能几分钟 |
| 开机自启 | 在启动目录写 .bat |
| 📌 置顶 | 窗口常驻最前 |
| ≫ | 更多菜单 |
| 切换（卡片内） | 把客户端登录态切到该账号，**会重启客户端、当前对话会断** |
| 开/关（卡片内） | 启动/关闭该账号的独立客户端实例（多开） |

## ≫ 更多菜单

| 菜单项 | 说明 |
|---|---|
| 添加账号（新尾号） | 需先在客户端登录它 |
| 刷新当前账号凭据 | 重新登录后刷新本地凭据快照 |
| 删除账号 | 从清单删除，并自动清理 `models.json` / OpenCode 里的残留 |
| 额度查询 | 打开独立额度窗口 |
| 客户端探测 | 查 WorkBuddy / OpenCode 安装位置 |
| 签到日志 | 签到执行记录 |
| 配置模型 | 选每个账号挂哪些模型 |
| 破甲管理 | 给账号设置注入档位 |
| 网络自检 | 排查代理/连通性 |

## 额度查询窗口

**独立窗口**，主挂件关闭时会一起关掉。顶部有刷新、排序（消耗/余额/调用）、
升序降序、仅看今日有消耗、仅看可用、搜索、卡片/表格切换、导出 CSV。

表格 8 列：账号/模型、状态（`● 可用` / `● 限流N分` / `● 今日额度尽`）、
今日调用、输入、输出、缓存命中（`146.27M (99.7%)`）、今日消耗、剩余积分。

> 剩余积分口径：窗口打开/刷新时会真的联网查一次 `balance.py`，写进
> `orch\credits.json` 的 `first/last` 并打 `_bal_at` 时间戳。5 分钟内以实查值为准，
> 超过 5 分钟才退回本地推算（`k × 权重变化`）。**它是快照，不会每秒跳。**

## 关键数据文件

| 文件 | 作用 | 能不能手改 |
|---|---|---|
| `accounts\accounts.json` | **账号清单（唯一权威）** | 建议用挂件增删，别手写 |
| `accounts\acct-*.info` | 各账号凭据快照 | ❌ 不要动 |
| `orch\credits.json` | 余额快照 + 计费权重 + 校准系数 | 一般不用动 |
| `orch\credits_calib.jsonl` | 每次联网刷新的校准证据 | 只读参考 |
| `orch\quota_ui.json` | 额度窗口位置/大小/视图/排序 | 删掉会重置窗口 |
| `~\.workbuddy\models.json` | 客户端模型清单 | 由 wb_hook 自动维护 |
| `~\.config\opencode\opencode.json` | OpenCode provider 配置 | 由 wb_hook 自动维护 |
| `orch\hook.log` | 挂件钩子日志（**排查先看这个**） | 只读 |
| `orch\relay.log` | 中转日志 | 只读 |
| `signin.log` | 签到执行日志 | 只读 |
| `orch\usage\YYYY-MM-DD.jsonl` | 每次调用用量记录 | 只读 |

## 启动清场（重要）

`clean.conf` 控制启动时怎么清场，改完直接生效、无需重打包：

```
enabled=1          # 总开关
kill_widget=1      # 杀掉其它 WorkBuddy签到.exe 实例（后开的赢）
kill_client=all    # off / stale / all
relaunch_client=0  # 0=清完不自动开客户端
kill_relay=1       # 清掉占着端口的残留 relay
grace_seconds=3    # 优雅关窗口等待，超时强杀
```

**`kill_client=all` 会关掉正在跑的 WorkBuddy 客户端整棵树。**
所以「正在用客户端时」不要单独双击 WorkBuddy 挂件，也不要在合集里反复重启 Work 面板。

至于中转：**2026-12-14 起，健康的 relay 不再被杀**。`kill_relay=1` 仍会清理
「占着端口但已死」的残留，但 `/healthz` 能回 200 的在线中转一律保留，
新挂件直接接管。清场**不再导致正在进行的对话断流**。

## 常见问题

### 额度窗口数字不更新 / 显示旧值
先看 `orch\hook.log` 有没有 `凭据缓存就绪：0/6`。
6/6 = 凭据正常，是网络或 relay 问题，点 `⟳ 刷新`；0/6 = 凭据解密失败。

### 凭据缓存 0/6 / 一直"解密超时"
通常是多个进程同时抢凭据助手。查有没有孤儿 node 进程：

```powershell
Get-Process node -ErrorAction SilentlyContinue
```

`wb_hook.py` 的 `patch_helper_serialization()` 已把解密串行化；还不行就重启挂件。

### 删除账号后，额度面板/OpenCode 里还有它
已修复：每轮同步会回收孤儿条目（`prune_models()` 清 `models.json`、
`sync_opencode()` 清 `wb<账号>` provider）。判定很严格
（`id` 前缀 + `apiKey=acct<账号>` + `url` 指向 `127.0.0.1:8460`），不会误删自己加的模型。

### 今日消耗一直是 0
校准系数 `k` 还没算出来。点一次额度窗口 `⟳ 刷新`，联网查一次余额写入首个 `k`。

### exe 启动报 "Failed to load Python DLL"
只在**自己重新打包后**遇到，说明丢了 option 条目。`_build\repack.py` 已处理
（`pyi-contents-directory _internal` 必须排在 `widget_qt` 之后、`PYZ.pyz` 之前），别自己改顺序。

### 凭据里 endpoint 是 None
**正常，不是坏了。** WorkBuddy 客户端写出的凭据里 `auth` 下只有 `domain`，没有 `endpoint`。
取值顺序：`环境变量 WORKBUDDY_ENDPOINT` > `凭据里的 auth.endpoint` > `https://copilot.tencent.com`。
前两项通常都不存在，所以走默认值。

要临时换地址：

```powershell
$env:WORKBUDDY_ENDPOINT = "https://你的域名"
& "D:\wb-runtime\cur\resources\vendor\python\python.exe" `
  "D:\签到中心\apps\work\_internal\signin.py" status --account 6309
Remove-Item Env:\WORKBUDDY_ENDPOINT
```

永久设置：`[Environment]::SetEnvironmentVariable("WORKBUDDY_ENDPOINT","https://你的域名","User")`。
只换到「协议相同的 WorkBuddy 兼容服务」，**换不到豆包**（API 路径、认证、返回结构全不同）。

### 命令行报 `NameError: _run_auth_helper`
已修复（`__main__` 挪到文件末尾）。挂件和 relay 走 `import signin`，所以只有手敲
`python signin.py` 才会撞上。

### 中转每 70 秒重启一次，8460 一直起不来

**已修复（2026-12-12）。** 症状：`orch\hook.log` 反复出现
「relay 进程已退出，准备重启」→「已拉起 relay」，而 8460 从头到尾没监听；
`orch\logs_relay.err` 末尾是：

```
FileNotFoundError: 'D:\WorkBuddy签到v18\_internal\signin.py'
```

根因：`orch\wb.py` 把 `SIGNIN_DIR` / `ACCOUNTS_DIR` 写死成了旧目录。
现已改为按文件位置推导（项目根 = `os.path.dirname(HERE)`），
目录搬到哪里都不会再断；仍可用 `WB_SIGNIN_DIR`、`WORKBUDDY_ACCOUNTS_DIR` 覆盖。

自查：

```powershell
curl http://127.0.0.1:8460/v1/models
tail -20 "D:\签到中心\apps\work\orch\hook.log"
tail -20 "D:\签到中心\apps\work\orch\logs_relay.err"
```

## 重新打包 exe

前置：必须用 WorkBuddy 自带的 Python 3.13
`D:\wb-runtime\cur\resources\vendor\python\python.exe`（自带 PyInstaller 6.22.3 + PyQt5 5.15.11）。

三步：改源码（`_internal\widget_qt_patched.py`）→ 编译成 marshal 字节码 →
换进 exe，产出 `_build\WorkBuddy签到.new.exe`。部署前先备份。

## 2026-12-14 变更

### 中转不再跟随挂件退出

以前三重锁死：Job Object（kill-on-close）+ `on_widget_exit()` 调 `stop_relay()`
+ `wb_clean` 清场杀端口。升级/重启挂件一次，中转就死一次，客户端当场断流。

现在三处都改了，只有「中转真挂了」才会重新拉起。

### 源码改动自动重载（免手动重启）

每 3 秒比对 `apps\work\orch\*.py` 的 mtime，变了自动重载。
`WB_RELAY_AUTORELOAD=0` 关闭。

⚠️ **必须握手式交接**：新进程绑定端口成功后才写 `.reload-ready`，旧进程看到
才退。早期实现是「拉起新进程 0.4 秒后自己退」，新进程导入 httpx 要几秒，
中间端口无人监听 → `ERR_CONNECTION_REFUSED`。实测改造后 40 秒连续探测零拒连。

### 流式断流自愈

上游流在开始后不久就被切断，以前会报 `ERR_INCOMPLETE_CHUNKED_ENCODING`。
现在分两层：

| 情况 | 行为 |
|---|---|
| 上游还一帧都没发就断 | 自动重开上游，最多 2 次（`WB_RELAY_STREAM_REOPEN`） |
| 已发过内容后断流 | 补 `finish_reason=stop` + `[DONE]` 再收尾，已生成内容正常显示 |
| 客户端自己断开 | 原样不动 |

⚠️ 补帧**必须包 chunk 头**（`长度\r\n数据\r\n`，走 `_ck()`）。直接写裸
`data: [DONE]` 会破坏 chunked 编码 → `ERR_INVALID_CHUNKED_ENCODING`（踩过）。

### Buddy 旅行每 3 小时自动推进

Buddy 旅行是「派出 → 等 3 小时 → 回来领奖 → 再派出」的循环，但成长中心
只在你点「立即签到」时跑一次，之后就再也不跑。后果：旅行卡在「旅行中」
不动，盲盒因为「旅行尚未结束或礼物尚未领到」被永久跳过。

新增后台轮询（`widget_qt_patched.start_buddy_poller`，默认每 3 小时）：

- **只碰** `/buddy/travel/*`、`/buddy/box/*`、`/energy`
- **不碰**签到、不碰任务中心 → 完全不影响做别的任务
- 单飞锁，不会和手动点「签到」撞车
- 间隔用 `WB_BUDDY_POLL_HOURS` 调，`WB_BUDDY_POLL=0` 关闭

两个坑（已修）：

1. 账号目录要看 `WORKBUDDY_ACCOUNTS_DIR`，否则只读到 0 个账号
   （清单实际在 `apps\work\accounts`，但 signin 默认看脚本同目录）
2. 接口前缀要拼 `/v2/activity/growth`，否则全部 404

### 按钮「签到完成」+ 置灰

挂件本身的 `_sync_sign_button` 一直是对的：`all_signed=True` → 文案
「签到完成」+ `setDisabled(True)` + `objectName="done"`。

真正的问题是**回放缓存时没同步状态**：`apply_cached` 只更新卡片（显示
「今日已签」），没设 `all_signed`，于是按钮还停在「立即签到」。已修。

### 缓存标志不再是永久开关

`_hub_offline` 本意是「启动用缓存秒开、跳过那一次刷新」，但它从不复位。
结果：第一轮之后 `refresh` 永远被拦，只能重启挂件。现在只跳过启动那一次。

## 2026-12-12 变更

1. 目录从 `D:\WorkBuddy签到v18` 搬到 `D:\签到中心\apps\work`
2. 两个绑定脚本 `1-登录...bat` / `2-登回...bat` 里的绝对路径改成 `%~dp0`
3. 修掉 `orch\wb.py` 里写死的旧目录（`D:\WorkBuddy签到v18`）——
   这导致搬目录后中转每 70 秒崩一次、8460 从未监听
4. 回滚脚本 `回滚-挂件改造.bat` 也改成 `%~dp0`
3. 合集里接入手动刷新：点「刷新」一定联网，不受今日缓存影响