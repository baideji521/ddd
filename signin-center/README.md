# 签到中心

把三个独立签到挂件收进同一个窗口：

| Tab | 内容 |
|---|---|
| 全部 | 三列横排：TRAE CN / WorkBuddy / 千问办公，等宽等高，分割线可拖动 |
| TRAE | 单列，只显示 TRAE CN 签到 |
| Work | 单列，只显示 WorkBuddy 签到 |
| 千问 | 单列，只显示千问办公任务（千问没有签到，只有任务） |

另外 `apps\muse` 提供 Muse（Meta 个人 AI Agent）的**多账号本地中转**：
逆向桌面客户端登录态 → OpenAI 兼容接口（端口 8490）→ Cherry Studio 的 `mu_*` provider。
详见 `apps\muse\知识库-Muse多账号中转.md`。

三个挂件仍然是各自项目里**原来的 Widget**（不是重画的一套），
刷新、切换账号、签到、额度窗口、配置模型、破甲、开机自启等功能完全独立，
合集只负责「摆放 + 切换 Tab + 统一托盘」。

## 启动

- 双击桌面 `签到中心.lnk`，或
- 双击本目录 `启动.bat`

窗口可以拖动边缘自由放大缩小；三列默认等宽等高，把鼠标放到列之间的缝上
（会变成左右箭头）按住拖动就能调整列宽。

**窗口记忆**：每个 Tab 各记各的位置/尺寸/最大化状态，下次打开恢复到最后
停留的 Tab 和它自己的大小；在某个 Tab 下最大化，再切回来仍然是最大化。

窗口右上角关闭 = 缩到托盘；托盘菜单可重新打开 / 窗口置顶 / 开机自启 / 退出。

## 界面（2026-12-12 整理过一轮）

| 项 | 现在的做法 |
|---|---|
| 顶部 | 标题降到 13pt，与 Tab 同排一行，省掉约 45px 高度 |
| 配色 | 背景 `#f5f7fa`、主色 `#2f6fed`、标题 `#1f2329`，全部向三个挂件看齐 |
| 三列分隔 | `QSplitter` 手柄改成看得见的 2px 竖线（原来是全透明，只有悬停才现形）|
| 列宽 | 拖动后会记进 `data\window.json` 的 `cols`，重启还原；最小列宽 380 |
| 高度 | 内容比窗口矮超过 40px 时自动收掉空白（最大化时不动，避免取消最大化）|
| 圆角 | 用 Win11 原生 DWM 圆角（不改成无边框，拖动/吸附/双击最大化都保留）|
| 按钮 | 「✓ 做任务」原本是灰底灰字、看着像禁用，改成白底蓝字描边 |

想改完先看效果又不想开真挂件，可以渲染预览图：

```
D:\hub-runtime\Scripts\python.exe D:\签到中心\_tests\preview_gui.py
# 输出 shots\preview_all.png / preview_single.png / preview_buttons.png
```

这个脚本用 `WA_DontShowOnScreen` 渲染，**不会创建真实挂件**，也不联网、不动进程。
注意别用 `QT_QPA_PLATFORM=offscreen`，那个平台没有字体库，中文会渲染成空白。
再次双击启动会把已经开着的签到中心叫到前台（命名互斥体，保证只有一个实例）。

### 只想单独开某一个

双击 `启动-单个.bat`，选 1/2/3/4：

| 选择 | 效果 |
|---|---|
| 1 | 签到中心（三个挂件合集）|
| 2 | 只开 TRAE CN 签到 |
| 3 | 只开 WorkBuddy 签到 |
| 4 | 只开千问办公签到 |

也可以直接用桌面各自的快捷方式（已指向 `apps\` 下的新位置），
或进 `apps\trae` / `apps\work` / `apps\qwen` 用它们自己的 `启动.bat`
（千问想只跑任务：`apps\qwen\做任务.cmd`）。

> ⚠️ 单独开和合集会重复劳动：WorkBuddy 的清场配置是 `kill_client=all`，
> 会关掉正在跑的 WorkBuddy 客户端；千问单独开也会重新挑一个中转。
> **正在用千问中转时，不要同时开单独挂件。**

## 今日完成就不再联网

每个挂件每天第一次查询完，会把当天结果存到 `cache\`：

- `cache\trae.json`：所有账号今日已签到 → `complete: true`
- `cache\work.json`：所有账号今日已签到 → `complete: true`
- `cache\qwen.json`：所有账号今日任务做满 → `complete: true`（千问只看任务）

同一天再启动，直接回放本地快照，不再访问网络。
到了第二天、或今天还有没签/没做任务的账号，才会正常联网查询。

### 手动点刷新一定会联网

上面那个缓存只管**自动**行为（启动时的刷新、定时刷新）。
你在任何一个挂件上手动点「刷新」（或千问的「✓ 做任务」）时，
**一律联网重新查**，不会被今日缓存拦掉。

实现：`hub\manual.py` 把挂件里所有「刷新 / ⟳ / 重试 / 做任务」按钮的
`pressed` 信号接到一个标志上，三个面板的 refresh 包装器看到标志就跳过
离线判断，并且只生效一次（下一次自动刷新又回到离线模式）。
`pressed` 比 `clicked` 先发，所以标志一定在挂件自己的刷新逻辑之前就位。

## 目录

三个挂件已经收进本目录的 `apps\` 下，整个签到体系就这一个文件夹：

```
D:\签到中心\
  main.pyw              入口（单实例互斥体、托盘、Tab 窗口）
  启动.bat              启动合集（自动找 pythonw）
  启动-单个.bat         菜单：单独开某一个挂件
  hub\window.py         合集窗口：标题、Tab 条、三列/单列布局、窗口记忆
  hub\manual.py         手动点刷新/做任务 = 一定联网（绕过今日缓存）
  hub\paths.py          【唯一】所有绝对路径都从这里算，搬目录只改它
  hub\geom.py           每个 Tab 的位置/尺寸记忆（data\window.json）
  hub\cache.py          每天的本地快照（cache\*.json）
  panels\trae.py        TRAE 挂件适配（复用 apps\trae\_internal\trae_widget.py）
  panels\work.py        WorkBuddy 挂件适配（解包 widget_qt_orig.bin）
  panels\qwen.py        千问挂件适配 + 中转守护/日志（复用 apps\qwen\qwen_work_widget.py）
  _shim\install_opencode.py   同名模块分派器（见下）
  assets\hub.ico        图标
  apps\trae\            TRAE CN 签到（原 D:\TraeCN签到，自带启动.bat）
  apps\work\            WorkBuddy 签到（原 D:\WorkBuddy签到v18，自带 exe）
  apps\qwen\            千问办公（原 D:\QwenWorkCN签到，只有任务没有签到）
  cache\                当天跑完的快照
  data\window.json      窗口记忆
  logs\relay_watch.log  千问中转守护日志
  logs\relay_stderr.log 千问中转的 stderr（崩溃时看这里）
  _tests\               自检脚本（不参与运行）
  _backup-code\         改代码前的备份
```

`hub\paths.py` 里的 `HERE` 是按自身位置推的，所以**整个 `D:\签到中心` 可以
整体剪切到任何位置**（只要还是 ASCII 盘符路径），三个挂件跟着走，不用改代码。

## 模型落点：只有 Cherry Studio（2026-12-13 起）

原来三套挂件各自把 provider 写进 `~/.config/opencode/opencode.json`。现在**根除了那条路**，
统一写 Cherry Studio 的 `cherrystudio.sqlite`（`user_provider` / `user_model` 两张表）：

| 谁 | 自动更新触发 |
|---|---|
| TRAE | `trae_sync_watch`：`accounts/model_state.json` 或客户端模型信息一变（2 秒粒度） |
| WorkBuddy | `wb_hook`：`~/.workbuddy/models.json` 一变（2 秒）+ 每 60 秒复查 |
| 千问办公 | `qwen_sync_watch`：`accounts/qwen-accounts.json` / `data/pool_config.json` 一变（3 秒） |
| 签到中心 | 三个挂件起来时各自启动自己的 watch；也可手动 `python -m hub.cherry_sync_all` |

写入规则（`hub\cherry_sync.py`）：

- 只碰本工具写过的 provider（id 前缀 + baseURL 指向本机中转）；
- 每次先删掉该 provider 的旧模型行再整批写新的（“更新模型时把原来的清除”）；
- 每个模型都按 **文字 + 图片 + 推理** 暴露（`capabilities` / `input_modalities` / `reasoning.selectableEfforts`）；
- 内容没变就直接返回，不备份不写盘（挂件是秒级轮询，不能每轮都拷 40MB 库）；
- 写前整库备份 `.bak-cherry-*`，只留最近 5 份。

`opencode.json` 现在既不读也不写。要确认这一点：

```powershell
python -c "import os;print(os.path.getmtime(os.path.expanduser('~/.config/opencode/opencode.json')))"
```

跑一圈挂件再查一次，时间戳不应该变。

## 为什么需要适配层

三套挂件原本都是「独立进程 + 自己的 QApplication」，直接 import 会出三类冲突，
适配层只处理这三件事，不动功能代码：

1. **窗口形态**：把各挂件的 `_place()` / `_build_tray()` / `closeEvent` 临时替换掉，
   让它们不再贴屏幕右上角、不再各自建托盘、关闭面板不会 `QApplication.quit()`。
2. **同名模块**：TRAE 和千问都有一份 `install_opencode.py`，同进程只能留一个。
   `_shim\install_opencode.py` 按「调用方代码在哪个项目」分派，两边都拿到自己的实现。
3. **WorkBuddy 的路径**：它的界面是 3.13 字节码 `widget_qt_orig.bin`，
   `app_core` 未打包时会把数据目录算成 `_internal\accounts`（空的）。
   适配层按「项目根」加载 `app_core`，账号目录才指向
   `apps\work\accounts`（6 个账号）。

## 运行时

- 解释器：`D:\hub-runtime`（Python 3.13 + PyQt5 + cryptography + cffi）
  - 必须是 ASCII 路径：PyQt5 的 Qt 插件在中文路径下会报
    `no Qt platform plugin could be initialized`。
  - 3.13 是为了能加载 WorkBuddy 的 `widget_qt_orig.bin`。
- 三个中转各用各的端口，互不影响，且**不随合集退出而停**（退出合集只关窗口）：
  - TRAE 8480：已在跑就复用，没跑用 `apps\trae\TRAE签到.exe --cli-relay`
  - WorkBuddy 8460：`wb_hook` 负责拉起
  - 千问 8470：合集每 5 秒查一次；掉线立刻重新拉起（带 `--parent-pid`，
    合集退出它才退出）。掉线/重启原因写在 `logs\relay_watch.log`，
    中转自己的 stderr 写在 `logs\relay_stderr.log`。

## 千问中转为什么“动不动未中转”

`logs\relay_watch.log` 会记录：

- `中转在线 / 中转掉线：pid=… 退出码=… 端口监听=…`
- `healthz 超时但端口仍监听`（正在转发长请求，稍等，不重启）
- `挂件正在切换账号，暂不重启中转`
- `开始重新拉起中转` / `已拉起中转 pid=…`
- `stop_relay() 被调用，调用链：…`（谁主动停的，一目了然）
- 启动清场结束的旧进程 PID

排查时先看最后几行；如果 `relay_stderr.log` 有 traceback，那就是中转自己崩了。

### 探活分两个端点（2026-12-12 修）

| 端点 | 用途 | 代价 |
|---|---|---|
| `/live` | 看门狗探活、`relay_alive()` | 不联网，毫秒级 |
| `/healthz` | 人工/诊断：余额、maas token 剩余、破甲档位、今日用量 | 会联网，可能数秒 |

以前两者是同一个端点，看门狗只等 1.2 秒，于是一个正在转发流式回答的中转
会被判成“掉线”而反复重启——这就是“一会重启一下”的根因。现在：

- 看门狗只打 `/live`，中转再忙也不会被自己拖超时；
- `/healthz` 的 `ok` 只代表“中转本身能响应”，余额之类失败归到 `warn`，
  不会再因为查余额超时返回 500 被当成崩了；
- 客户端中途断开不再往 `relay_stderr.log` 写 traceback
  （以前 `/healthz` 每超时一次就打一份，积累到 594 KB）。

## 启动时的清场

按三个挂件原本的「后开的赢」规则执行（在后台线程里，不卡界面）：

- TRAE：结束旧的 `trae_widget.py` / `TRAE签到.exe` 挂件实例，不动中转和客户端
- WorkBuddy：按 `apps\work\clean.conf`（当前 `kill_client=all`、`relaunch_client=0`）
- 千问：结束旧的 `千问办公签到.exe` / `qwen_work_widget.py` 和残留 `qwenwork_relay`

## 排错

| 现象 | 看哪里 |
|---|---|
| 某列显示「启动失败」 | 该列会直接显示 traceback；同时看 `panels\*.py` 的路径 |
| WorkBuddy 0 个账号 | 检查 `apps\work\accounts\accounts.json` 是否存在 |
| 千问「配置模型」报错 | 确认 `main.pyw` 里已把 `_shim\install_opencode.py` 注册为 `install_opencode` |
| 千问「未中转」 | `logs\relay_watch.log` 看掉线时间/退出码/调用链，`logs\relay_stderr.log` 看崩溃栈 |
| 窗口尺寸不对 | 删掉 `data\window.json` 即恢复默认；或直接拖动窗口，会自动记下来 |
| 控制台无输出 | 用 `D:\hub-runtime\Scripts\python.exe main.pyw` 启动可看日志 |

## 自检

```
D:\hub-runtime\Scripts\python.exe D:\签到中心\_tests\test_hub.py     # Tab 切换/面板父子关系
D:\hub-runtime\Scripts\python.exe D:\签到中心\_tests\test_geom.py    # 每个 Tab 的窗口记忆
D:\hub-runtime\Scripts\python.exe D:\签到中心\_tests\test_shim.py    # 同名模块分派
```