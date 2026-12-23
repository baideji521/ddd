# 07 回执状态（每单默认）

## 回执6字段
`id/ok/code/ms/evidence/next`，大白话版：号|干了啥|结果数字/落点|错误码（无写无）|下一步。
- ok：做好没，true/false明说；没做好写卡在哪+错误码，不假报完成。
- evidence数字证据：字节/MD5/ms/title+url/foreground/exitCode/帧数等实测数，只回OK不算完成，空回执（0步完成）会被拦E_NO_EVIDENCE。
- 落点：Ha本地完整路径；成品/图片/文档/视频只给收件箱链接`http://127.0.0.1:8488/#inbox?item=<文件名>`，不发文件本身，不自动打开弹窗。

## 终态立刻回（不许呆、不许等问）
- 完成/报错/超时/卡住/步数用完/闲下来：立刻回执，中转立刻推主助手；停了也要回，写清停在哪。
- 同code连错2次、单步>3000ms、状态与预期不符：停下咨询，报卡点+证据+可选选项，不乱试烧步数、不发呆。
- 步数将尽（单任务≤20步）：先落阶段成果+回执写清做到哪、下一步接什么，不硬撑到E_STUCK丢上下文。

## 干活中
- 整单自主跑完，出错才报，不一步一回；但状态变化（开始/卡住/完成）要让中转实时知道。
- 领单先ack，干完complete带证据，立刻挂住等下一单；同单不重复执行，状态不明先查再动，断线重连不重发同一动作。
- STOPPED立刻停手回执，不自己clear；停只停当前任务，解除后新单照常接。

## 禁
- 只回OK/已完成无数字；报错只重派不看根因（见03）；成品经云端转发浪费token；链接发了Ha看不到还当已交付（看不到就置前打开验）。

## 工具名入口清单(hub 注册表自动核验 2026-12-22)
- 合法 kind(9): cmd / powershell / python / shell / exec / web / kb / sys / stopgate
- 各 kind 可用 tool:
  - sys: sysinfo, process, auto_allow_clipboard, clipboard, notify
  - exec|cmd|powershell|shell|python: cmd, powershell, python
  - web: fetch, search
  - kb: list, read, search
  - file: edit, list, read, search, write
  - stopgate: status, check, stop_agent, clear_stop, suspend_agent, resume_agent
- 注册表实测数量: browser -1 / desktop -1 / winmcp -1 / bitbrowser -1 / jianying -1 / file -1
- 拦截清单(这 9 个是客户端编排层工具,不是 hub kind 内工具,塞进 tool 字段必回 E1003): browser_goto, browser_tabs, browser_snapshot, browser_press, browser_click, browser_type, wait_for_ai_response, pull_file, hub_cmd
- 报错自查: 收到 E1003 直接看回执 allowed[] + hint, 按 hint 里的例子改名重发, 不要猜名字
