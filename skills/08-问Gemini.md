# 08 问Gemini（必读）
## 一句话
只调 ask_web_ai 一次问 Gemini 旧会话,验收发送与正文增长,读回落盘,不新开窗口不烧步数。


## 发送验收硬规矩(2026-12-23,覆盖下面旧分步/evaluate说法)
- 问本家只调 ask_web_ai{url:原会话网址,question:完整问题} 一次:后端 goto原会话置前→填字→点发送钮/回车→验发送→等增长静默quiet>=8000→DOM读新回复→落盘。禁自己 goto/snapshot/evaluate/type/click 填字发送(工具层拦 E_ASK_WEB_AI_ONLY,未执行);旧文里 evaluate 直发/分步查正文只作后端原理参考,不许模型照做。
- 发送验收:输入清空或生成中(Stop钮)或正文增长才算发出;没验到后端回 E_SEND_NOT_VERIFIED、正文没增长回 E_NO_REPLY_GROWTH、仍生成超时回 E_GENERATING_TIMEOUT,都算没问到,不许读旧回复/落盘成品冒充完成,E_STUCK 落盘也不算问到。
- 已在生成不重复发同问题;输入框已有同问题只点发送不重填。回执必带 sent_verified/send_how/input_len_after/baseline_len/final_text_len/growth_chars/reply_chars/bytes/title/url。
- 步数:ask_web_ai 一调用算一步,浏览器问答单下限16轮,发送+等回复+读回不被6步截断。
## 派单去重与上下文(2026-12-23 已确证bug,三家通用)
- 同站同问题只派一号:派前查全员在途与已交付(中转账本/收件箱/各号回执),撞题不再派第二号;要交叉验证换另一家站,别两号同站问同一句。
- 已回完的不重问:成品里已有该主题回复就只读成品,不再发一次 ask_web_ai。
- 上下文满/会话过长别硬塞旧会话(塞爆只回半截或不生成):开新话题新会话,问题里补齐背景(前序结论+已试+目标)再问,不发"接着上面"。
- 长回复一次读一次写:落盘后分片读完即写净文件收口,禁反复 file_read/snapshot 重读同段;截断走 python 按 offset 分段(每段<=900字符)。
- 发送没点出去:回执 sent_verified=false 或 send_how 没落到按钮/回车,多为窗口被「暂停/接管」浮层遮挡 → 先 DOM 直点发送钮再重发一次 ask_web_ai,不靠坐标点击;不判成功也不重复灌同问题。
- 步数空转:一次 ask_web_ai 覆盖开页+填字+发送+等+读回;禁 snapshot/evaluate/type 分步探查(工具层拦 E_ASK_WEB_AI_ONLY),同一页连2次无变化即停,碎查合并成一步。
- 回复已到读不回:正文已增长但静默没收敛(含 E_EXEC_SWITCH 误拦正文)→ quiet>=8000 收敛后先把部分回复落盘,回执写 reply_chars+落盘路径+未读全,不判失败不重发。
## 正常顺序
1. 复用旧会话原窗口连续问,不新开窗口/会话(铁律);goto旧会话url,标签<=5,置前验title+url含会话id。
2. 同Chrome串行,一家问完再下一家,不并行抢标签。
3. 背景整段发清;输入框确认是该会话再粘贴/发送。
4. wait等回复完 quiet>=8000(段落停顿会误判完成,3000不够);停止按钮消失+正文静默才算完。
5(旧). 后端原理(模型别照做):发送后5-10秒先查一次正文长度,有增长再查一轮,wait 只作最后收敛 quiet>=8000;现行走 ask_web_ai 一次,不许自己 evaluate 分步查正文。
6. DOM直读回复全文优先;复制按钮兜底须字数/哈希指纹防旧剪贴板污染。
7. **DOM读不出→截图识别兜底**:不许直接判"没回复",走 hub_cmd kind=desktop tool=screenshot 看图分辨"有回复气泡=读法不对"vs"空白/转圈/登录墙=真没回复"(详见10-问Grok「截图兜底」节)。
8. 存成品,回执字数+字节+收件箱链接,不经云端转发全文。
## 已知坑
- 复制按钮形态:「复制回答」图标字体无svg;剪贴板权限prompt,弹允许自动点(UIA),禁改manifest加contentSettings(会禁用扩展E2005)。
- copy_buttons>=1不能硬拦完成判定,要正文静默兜底。
- snapshot ref只当次有效,过期E2006重新snapshot或evaluate DOM定位,不靠旧ref。
- 隐藏标题/文字snapshot可能抓不到,用evaluate DOM补。
- 禁exec/python抓Gemini(前序E2003无stderr);全程 hub_cmd kind=browser evaluate + file write/read。
- Gemini页可能没有article/.model-response/.response-container等消息容器(选择器n=0),正文直接在document.body.innerText;按会话末尾段落截取末段即可,不盲等选择器。
## 新坑/成功法(2026-12-22 新问新坑)
- 问题整段发清后可一次成功落盘:旧会话29e9a20e6b6df5e9,6类硬故障整段问;读回走body.innerText(9932字符),取尾部"彻底修法"段,存gemini-relay-scheduler-20261222.md(12639字节/6465字)。
- wait_for_ai_response 比后端 browser wait/evaluate 循环可靠:发送后只调一次wait(quiet>=8000),COMPLETED后snapshot一次验正文,禁连环snapshot;遇E2003/E9999 evalJs 5s no return立即换DOM短读,不挂长等。
## 巡检补记(2026-12-22 a03自学习巡检)
- **净正文与整页要分开报**:Gemini 常无独立消息容器,只有 body.innerText(实测9932)时,回执必须写明"整页N字,已按尾部'彻底修法'段截净正文M字(M<N)",不许把整页数当回复字数。对照样例:10-问Grok 整页6772 vs 净正文4046。
- **wait 回执的 readback/copy_buttons 字段是误导项**:值写 copy_buttons 也可能实际给的是页面文本,不代表走了剪贴板、不代表被旧剪贴板污染;判污染只看字数/哈希指纹与首尾句。
- 本文件截至本次巡检**无新增站点专属坑**(08最近一次实质更新仍是上面那两条新问记录),故只做通用规矩同步,未编造经验。
## 自学习维护
干完把新坑/成功法补进本文件;坑修好过时删掉,只留当前有效。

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

## 读回与截断坑(2026-12-23 a02实测)
- ask_web_ai 回执 reply_chars=16000 且 bytes≈2×chars → 是16000字符封顶,被切掉的通常是本会话更早轮次,不是本轮回复。判本轮完整:看落盘文件尾部有无回复收尾句+UI chrome(thumb_up/refresh/问问 Gemini),有则本轮读全。
- 成品文件再 file_read / exec print 也会被 hub 过滤(前1600+尾1200,stdout 另有一层),原文落 D:\签到中心\local-agent\truncated_outputs\。别去拉那个文件,直接 python 按 offset 分段 print,每段<=900字符,一次一段。
- 截净正文:python 定位本轮回复起始标题(如"1. 漏洞、竞态条件")到最后一个 thumb_up,切片写出净文件,回执同时报整页N字/净正文M字(M<N)。
