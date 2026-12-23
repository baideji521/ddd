# 09 黑窗巡检（可信计数法）
## 一句话
判有没有真黑窗以三通道进程计数+对照标定为准,EnumWindows单通道会假阴性。


## 铁律：单一 EnumWindows 数黑窗 = 假阴性，不许信

**根因**：hub 拉起的执行代理 python 进程 `GetConsoleWindow()` 返回 **0**（无自己的控制台），跑在服务态桌面；用户可见黑窗在 Console/session 1。`EnumWindows` 只枚举调用者自己所在桌面 → 从服务态看 session 1 永远 0。

**证伪对照（2026-12-22 本单复验）**：hub 内 EnumWindows 查 `ConsoleWindowClass` / `CASCADIA_HOSTING_WINDOW_CLASS` 均回 **0**，同一时刻 tasklist 显示 conhost=20、cmd.exe 活 4~5、powershell 活 1（全在 Session "Console"/1）。→ EnumWindows 通道对真黑窗完全失效，确认成立。

## 正确姿势：以进程通道为准

1. `tasklist /fi "IMAGENAME eq conhost.exe" /fo csv /nh` 行数＝控制台宿主数；第4列 Session Name，**Console/1 才是桌面上真会显形的**（session 0 那 1 个是系统服务的，不计入黑窗）。
2. `Get-CimInstance Win32_Process` 拿 PPID，把每个 conhost 归到父进程（python/cmd/powershell/orphan），定位谁养的黑窗。坑：hub 里 `wmic ... /format:csv` 常回空表（拿不到父子关系），必须换 powershell `Get-CimInstance`。
3. EnumWindows 仅作辅助，单独为 0 不可作结论。
4. 稳态判定：连续 3 次间隔 5~6s 采样，看是否单调增长（反弹）还是回落持平（正常）。

## 关键坑（本单新增，推翻旧「增量验证法」）

**conhost 数量增量 ≠ 真实可见黑窗数。** 同一次脚本内对照标定（各 spawn 后等 1.8~2s 取峰值）：

| spawn 方式 | conhost 峰值增量 | 残留 |
|---|---|---|
| wscript `Run ...,1,true` 强制可见（真黑窗基准） | **+1 / 1个** | 0 |
| `CREATE_NEW_CONSOLE` (0x10) | **+3 / 3个** ＝真会显形 | 0 |
| `CREATE_NO_WINDOW` (0x08000000) argv+PIPE | +3 / 3个（隐藏） | 0 |
| `CREATE_NO_WINDOW` + DEVNULL | +3~+4 / 3个（隐藏） | 0 |
| `DETACHED_PROCESS` (0x8) | +3 / 3个（隐藏） | 0 |
| shell=True + NO_WINDOW | +3 / 3个（隐藏） | 0 |
| plain argv + PIPE（不加 flag） | **+0** | +1 |

结论：
- **只有 `CREATE_NEW_CONSOLE` 的增量才等于真实可见黑窗数**。NO_WINDOW / DETACHED 在 Win10/11 也各起一个**隐藏** conhost 伪控制台宿主，所以老「连开 N 次比对 conhost 增量，不增即未反弹」会把静默 spawn 误判成反弹 —— **已废弃**。
- 判「有没有真黑窗」只能靠：① 与已知可见基准（wscript Run style=1 / CREATE_NEW_CONSOLE）做对照标定；② 父进程归属分类；③ 交互会话端截图或数窗口标题。
- hub 的 python 子进程 plain argv+PIPE 增量 0 → hub 侧 spawn 本身不额外造可见黑窗。

## 稳态基线（2026-12-22，4号实测）

- conhost 稳态 **20~23**（Session1: 19~22，Session0: 1）。30s 采样 [21,20,20,20,20,20]，收尾 20min 内多次 22~23，随并发 agent 起落，**无单调增长＝无持续反弹**。
- 同时存活：cmd.exe 4~5、powershell.exe 1、python.exe 11~14（多号 agent 常驻循环）。
- 每跑一次 hub_cmd python 自身占 1 个 conhost（父＝该 python PID），测完自动回收；噪声 ±1~2 属其他号并发。

## ctypes 老坑（仍有效）

- EnumWindows 必须给 `u32.EnumWindows.restype/argtypes` 并用 `CB(cb)` 包回调且保持引用，否则静默返回 0（与桌面隔离叠加＝双重假阴性）。

## 待办缺口

- 要拿 session 1 真窗口清单，需从交互会话端跑（桌面端 powershell / 已登录会话执行器），服务态拿不到。
- 本技能由 4号 建立，本单补「增量法失效＋对照标定表」纠正。

## 写死的规矩(2026-12-23补)
- 凡新增/改动的 subprocess 调用一律 argv 列表 + `creationflags=CREATE_NO_WINDOW(0x08000000)` + PIPE,禁 shell 拼串、禁 CREATE_NEW_CONSOLE;TRAE/签到挂件已按此修,改完用本技能对照标定表复验(hub 内 plain argv+PIPE 增量0属正常)。

## 顺序与验收
- 顺序:tasklist 数 conhost → 拿 PPID 归父 → 对照标定表判真假 → 连续3次采样看反弹;改 subprocess 时先备份再改,每步只改一个变量。
- 验收:回执写 conhost 稳态数与峰值增量、父进程归属、可见黑窗=0 的对照证据;只回「没黑窗」不算。