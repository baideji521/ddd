# 01 浏览器操作-用好帮手

## 铁律
- 网页操作一律用 AI好帮手内置鼠标/键盘（browser_* / hub_cmd kind=browser），不占Ha真鼠标。
- 禁电脑控制/desktop/windows-control点网页，禁坐标点页面，禁连环桌面截图看页面。桌面只许：窗口置前、桌面截图留证。
- evaluate入口写死：`hub_cmd kind=browser tool=evaluate`；禁`kind=web`（E1003）、禁编工具名（web/list、exec/run等）。
- 没回执不报完成：goto要title+url，click要changed/expect，type要回读value。

## 复用旧会话（铁律）
1. 先 browser_tabs 看现有标签：同站/同会话旧标签直接复用，不新开窗口/新会话（换窗口对方不知道上轮问什么）。
2. 问Gemini/ChatGPT/Grok必须在原窗口原会话连续问，背景一次交代清；只有派单明写新窗口、或换了完全不同话题才新开。
3. **标签总数≤5（硬闸）**：超了先关无关/重复标签再干活；**新建标签前先 browser_tabs 数一遍，已≥5 就不许再开，必须关掉旧的或复用旧的**。每单结束自查一次 tab 数，>5 立刻收掉多余标签并在回执写明"收尾tab数=N"。
4. 同Chrome多号可并行(ABH-PARALLEL-20261223)：每号用自己的标签，不同标签同时goto/snapshot/读正文；同标签写操作后端按标签串行。
5. 每号独立窗口,不与别的号混，防串。

## 浏览器并行守则（ABH-PARALLEL-20261223，2号+3号实测lock_wait=0不串）
- **每号自己的标签**：goto回执tabId记好；后续snapshot/click/type/press不带tabId时后端自动落本号上次标签，带tabId只许带自己的，不许抢别人标签/当前页。
- **不同标签真并行**：多号同时goto不同站、snapshot、evaluate读正文互不排队；同标签click/type/press后端按标签锁串行，browser_lock_wait_ms>0是同标签排队，正常。
- **前台只有一个**：单独用浏览器goto置前给Ha看；别人正用时后端自动background后台加载不抢前台，回执background=true+tabId+title+url即算完成，不许为了置前去抢。
- **标签≤5仍是硬闸**：并行号数受标签数限；满5且无本号可复用标签回E2006，先关本号旧标签，不许关/抢别人的。
- 问Gemini/ChatGPT/Grok仍复用原会话标签；并行是不同号不同站/不同标签并行，不是同一会话多号一起发。
- 只读回单绝不重发；发送后wait_for_ai_response等，不连环snapshot。

## 标准步骤
1. tabs选目标tabId → 切到该标签+窗口置前（tabs.update active + windows.update focused），回读当前标签+前台窗口验置前，缺一不继续、不发消息。
2. snapshot（interactive精简，limit≈40，query过滤）拿ref；看到目标按钮立刻click，不反复snapshot。单步snapshot≤1次，同页同hash连2次无变化→blocked回报。
3. click按最新ref（ref只对这一张快照有效；stale/E2006重新snapshot，禁旧ref重试、禁改点别的元素）。
4. type填字→回读value对上→press Enter或点发送键ref；发送前焦点在目标输入框。
5. 等回复：用等待工具探停止按钮+正文长度安静期，不轮询snapshot；读回复优先DOM直读正文（snapshot text=true / evaluate读DOM），复制按钮+剪贴板只作兜底。
6. 复制兜底：evaluate点最后一个Copy按钮→系统剪贴板读→字数/哈希指纹防旧剪贴板污染；禁页面navigator.clipboard.readText（NotAllowed）。
7. 自动允许：弹「查看复制和剪贴板的文字和图片 允许/屏蔽」自己检测自动点允许（UIA点Chrome内部「允许」按钮），不许等Ha手动选；禁给扩展加contentSettings权限（会禁用扩展E2005）。
8. 隐藏标题/文字snapshot抓不到：evaluate读DOM（querySelectorAll取textContent/aria-label/title），不要猜坐标。

## 熔断
- click changed=false/expect没达成=没点上，重新snapshot判，只重试1次。
- 同code连错2次、单步>3000ms、步数将尽：停下回报卡在哪+错误码+证据，不绕圈、不呆。
- needsConfirm危险按钮先问Ha；验证码/滑块/密码/UAC归Ha本人，停下让画面给他。
- STOPPED立刻停手，不自己clear、不重开Ha关的浏览器；断线重连不重发同一句/同一动作。

## 回执
号|干了啥|title+url/tab数/置前foreground/字数/ms|错误码（无写无）|下一步。只回OK不算。**浏览器类任务回执必带：tabId、title+url、parallel/background、browser_lock_wait_ms；单独置前时再带broughtFront/foreground。**

## 站点经验文件(2026-12-22 Ha定)
进任何网站先找技能库内带站名的经验文件(如08-问Gemini.md),照写死的确定顺序执行:下一步点哪/中间点哪/登录先输入再点等,不回回考虑省token。没有该站文件:干完自己建(文件名带站名),写正常顺序+成功经验+已知坑;遇新bug补进去,经验总结重写更新,坑修好删掉只留当前有效。他们自己建自己维护。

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

## 中文检索坑(2026-12-22 a03实测)
- 查/数技能文件里的中文关键词**别用 exec cmd findstr**:cmd代码页GBK vs 文件UTF-8,中文匹配不上返 exit code 1(E2003),dir /b 输出也乱码。直接用 `hub_cmd kind=file tool=read` 读全文核对+复读比字节/字数。

## E2005/置前快路(2026-12-23实测根因)
- Chrome没开时扩展必然E2005没连上,不是扩展坏。后端已自动拉Chrome等扩展连上并重试原命令一次(auto_launched_chrome=true);模型不要自己写PowerShell/脚本开浏览器、不要tasklist反复查。
- browser_goto回执自带broughtFront/foreground/focusMode/title/url,直接引用作置前验收;禁止再写GetForegroundWindow脚本复核(2号曾因此多耗数步)。回执缺broughtFront才用hub_cmd kind=desktop tool=focus args={titleContains:"Google Chrome"}置前一次。
- 搜索热点/新闻走web_search时Chrome页面不会动,这是后台搜索;成品落盘后回执带路径字节数,不要为了让页面动而改走浏览器慢搜。
