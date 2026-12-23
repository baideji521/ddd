# 09 问ChatGPT（必读）
## 一句话
只调 ask_web_ai 一次问 ChatGPT 旧会话,先排登录墙/额度墙,读回落盘,不新开窗口不烧步数。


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
1. 复用旧会话原窗口连续问,不新开;goto旧会话url,标签<=5,置前验title+url含会话id。
2. 同Chrome串行;背景整段发清,确认输入框属该会话再发。
3. wait等回复完 quiet>=8000,停止按钮消失+正文静默。
5(旧). 后端原理(模型别照做):发送后5-10秒先查一次正文长度,有增长再查一轮,wait 只作最后收敛 quiet>=8000;现行走 ask_web_ai 一次,不许自己 evaluate 分步查正文。
5. DOM直读全文优先;复制兜底指纹防污染。
6. **DOM读不出→截图识别兜底**:不许直接判"没回复",走 hub_cmd kind=desktop tool=screenshot 看图分辨"有回复气泡=读法不对"vs"空白/转圈/登录墙/限流=真没回复"(详见10-问Grok「截图兜底」节)。ChatGPT 尤其要先截图排掉登录墙/额度墙。
7. 存成品,回执字数+字节+收件箱链接。
## 已知坑
- 复制按钮 Copy message/Copy 含svg;剪贴板prompt,允许弹窗自动点UIA,禁contentSettings。
- 免费额度/会话异常时只回Latest response/Think无正文:如实报,不烧步数原样重试。
- 输入框占位动画曾误判名字;snapshot ref过期重抓。
- 保存回复曾E2003失败,shutil.copy/换路径兜底,验字节再报。
- 后端 browser/wait 30s硬上限会E2001超时;evaluate内sleep循环触发E9999 evalJs 5s no return,不能内挂长等,改用外部短读多次。
## 新坑/成功法(2026-12-22 新问新坑)
- 旧会话6b2a28ce整段问6类硬故障:发出成功(sent=1,len=167,ms=1376),但回答区恒为"Latest response\n\n\n\n\nThink"(after.len=25,stop=0),未产出正文;判定免费版会话卡死/限流,如实留失败证据,不伪造答案。
- 成功法:用 hub_cmd kind=browser evaluate 直接发+读,不依赖kind=web/exec-python;三次短读after.len恒定即可确认无正文,立刻停报,不等不重试。
## 巡检补记(2026-12-22 a03自学习巡检)
- **"无正文"结论必须配一张截图才算证据**:上面那条 after.len 恒25 的判定,当时只有数字没有图。以后走"三次短读恒定 → desktop screenshot 留证 → 再报真没回复",防止把懒渲染/虚拟滚动误判成限流(Grok 上就出现过 rect.top 大负数看着像不在、其实全文在DOM里)。
- **净正文与整页分开报**:回执写"整页N字/净正文M字",别把侧栏+历史消息字数当回复字数(参照10-问Grok 整页6772 vs 净正文4046)。
- 本文件截至本次巡检**无新增站点专属坑**,仅同步三家通用规矩,未编造经验。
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
