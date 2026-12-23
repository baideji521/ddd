# 15 conhost父进程归属清单（黑窗来源定位法）

## 一句话结论（2026-12-22 实测，本机）

**conhost 数 = 独占 owner 数，1:1，无孤儿堆积。** 21 个 conhost → 21 个不同父进程，每个父各占 1 个。所以「数黑窗」的正确做法是**按父进程名聚合**，而不是只看总数。

## 取数法（唯一可用通道）

```python
ps = 'Get-CimInstance Win32_Process | ForEach-Object { "$($_.ProcessId)`t$($_.ParentProcessId)`t$($_.Name)`t$($_.CommandLine)" }'
subprocess.run(['powershell','-NoProfile','-Command',ps], capture_output=True, text=True)
```
- 用 `\t` 分隔 + 只切前 3~4 段，命令行里再含 tab 也不影响归属判定。
- 先筛 `Name='conhost.exe'` 拿 PPID 计数（`Counter`），再回全表 join 名字与 CommandLine。
- **坑：`wmic process ... /format:csv` 在 hub 内常回空表**（PYTHON_ROWS=0 / ParentProcessId 全 ?），必须换 `Get-CimInstance`。

## 本机归属基线（21 个，按占用排序）

| 数量 | 宿主进程 | 具体身份 |
|---|---|---|
| 8 | node.exe | mcp-hot-shim（ai-browser-helper、mcp-relay 各1）、jianying_mcp.mjs --daemon ×2（D:\执行器独立版 + D:\签到中心\hub）、JianyingHubMCP server.mjs --standalone（WmiPrvSE 拉起）、pc_bridge.mjs、muse-daemon.mjs、`node --import tsx index.ts` |
| 6 | python.exe | realtime_hub.py(47620)、local-agent\server.py(3612)、ComfyUI main.py :8188(45648)、orch\relay.py :8460(47992)、qwenwork_relay.py :8470(11240)、+ 当前 hub_cmd 自身 |
| 2 | uxplay.exe | iPhoneConsole-1(:7003)、iPhoneConsole-2(:7006)，D:\ios控制 |
| 1 | bash.exe | Git bash → `wait_task.py a01`（1号 a01 轮询循环） |
| 1 | powershell.exe | `desktop_uia.ps1 -Loop`（已带 `-WindowStyle Hidden`） |
| 1 | index.exe | cycletls/dist/index.exe（muse 子进程，父=node 17456） |
| 1 | awesun_guard.exe | AweSun 远控守护（父链 services.exe） |
| 1 | Sbroenne.WindowsMcp.exe | D:\mcp-windows，Cherry Studio 拉起的桌面 MCP |

## 关键判读规则

1. **常驻 vs 瞬时**：hub_cmd 每跑一次 python 就多 1 个 conhost（父＝该 python PID，测完即回收）。做差分时要把自己 `os.getpid()` 那行剔掉，否则永远多 1。
2. **可见性不能靠 conhost 数推**（见 09 技能）：这批里只有少数真会显形；`-WindowStyle Hidden`、MCP daemon、node stdio 服务的 conhost 都是隐藏伪控制台。
3. **谁在养循环**：`bash.exe → wait_task.py a01` 是唯一持续 spawn 的（1号轮询）；它每次起 python 子进程都会短暂借一个 conhost → 这是稳态数字抖 ±1~2 的主因，不是故障。
4. **可优化点（要减黑窗存量就从这里下手）**：node MCP daemon 8 个是大头；uxplay 2 个属 iPhone 投屏常驻，动不得；awesun_guard/Sbroenne.WindowsMcp 是远控与桌面 MCP，动了会断控。
5. **anchor 列不可信**：向上找 explorer/services 的锚点逻辑对顶层 orphan 一律回 `orphan/top`（父已退出的孤儿进程），别拿它当分类依据，只认 Name+CommandLine。

本技能由 4号 建立（2026-12-22）。