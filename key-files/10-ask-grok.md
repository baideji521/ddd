# 10 问Grok（必读）
## 一句话
只调 ask_web_ai 一次问 Grok 原会话(核对会话id防漂移),DOM 读 [data-response-markdown],读不出走截图兜底。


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
1. 复用旧会话原窗口,不新开;goto前核对会话id(原a9436703开头),漂移不发先报告。
2. 同Chrome串行;背景整段发清再发送。
3. 旧链路(后端原理,模型别照做):发送后5-10秒先查一次正文长度,有增长再查一轮;wait 只作最后收敛 quiet>=8000(段落停顿用3000会误判完成)。
4. DOM直读全文优先,复制兜底指纹(曾旧剪贴板污染冒充回复,相似度0.999被识破)。
5. 存成品,回执字数+字节+收件箱链接+会话url。
## 读正文的选择器（实测写死，2026-12-22）
- **助手回复正文 = `document.querySelectorAll('[data-response-markdown="true"]')` 取最后一个**，用 innerText 读全文（实测某单页4个节点，最后一个4046字/innerHTML 50954B）。
- 用户消息 = `[data-user-message-row]`。
- **已失效（全部命中0，别再试）**：`[data-message-author-role="assistant"]`、`[data-role="assistant"]`、`article`、`.markdown`。
- 虚拟滚动坑：回复很长时 `[data-response-markdown]` 的 getBoundingClientRect().top 会是**大负数**（实测 top=-4008/-3900，height=4575），**这不代表回复不在页面上**，DOM里全文照样能读；判"在不在"看 innerText.length，不要看 rect。
- 滚动容器要自己找（scrollHeight>clientHeight+50 且 overflowY 是 auto/scroll 的 div，实测 sh=19552/ch=675）：`sc.scrollTop=sc.scrollHeight` 才真到底；对目标节点 `scrollIntoView({block:'end'})` 会被虚拟化顶回去，不可信。
- goto 后别立刻 evaluate（曾11ms就读，太早）；至少等 readyState=complete 或第二次探测再读。
## 截图兜底（DOM读不出时必走，别急着报"没回复"）
- **规矩：DOM 读不到正文（选择器全命中0 / innerText长度0 / evaluate报错）时，不许直接判定"Grok没回复"。** 必须走 desktop screenshot 截图+识别确认页面上到底有没有回复气泡：
  1) 先确认前台是Chrome+该会话已置前（goto 回执 broughtFront=true / foreground 含 "Grok - Google Chrome"）。
  2) hub_cmd kind=desktop tool=screenshot（不填path，回执自带 file/bytes/宽高），把回执 file 用 exec cmd copy 到 `D:\模型\<本号>\成品\日期_号_执行器_任务_名.jpg`。
  3) 读截图判断：页面上能看到助手回复气泡 = 真没读着（换选择器/滚动后再读DOM）；页面是空白/转圈/登录墙/报错 = 真没回复，按回执报卡点+截图落点。
- 截图与DOM互证：实测截图（末屏可见"重启不重放""7. 目标里不对或会出问题的点"等）与 evaluate 视口内行文本14行完全一致 → 判定"回复存在且读全"。
## wait 读回实测(后端原理,2026-12-22)
- text_len 是整页 body.innerText(实测6772),净正文另算(实测4046);验收判合格用整页,报字数用净正文。
- 坑:readback/copy_buttons 字段、seen_generating:false 属正常,不作失败依据;首句+末句互证才算读全。
## 已知坑
- 会话漂移:曾漂到a7789bf6,不是原会话;误开新会话b630a11c已弃用不复用。
- 复制按钮 aria-label Copy response/Copy message 含svg,ref不稳E2006时evaluate点最后一个Copy或DOM直读。
- 元素找不到改hub_cmd kind=browser tool=evaluate DOM直读直发,不靠snapshot ref;禁kind=web。
- evaluate 注入器禁箭头函数+正则(报E9999 missing ) after argument list),必须ES5(var+function+[].slice.call)写法。
## 新坑/成功法
- **wait拿到COMPLETED后再隔5-10秒复查正文**:evaluate 再读一次 md 节点 innerText 长度,两次一致(实测两次都4046)才算定稿;不一致说明还在懒渲染/追加,再等一轮。专治 seen_generating=false 与正文晚挂载漏读。
- 读回优先级写死:evaluate DOM直读全文 > evaluate找含Copy的button点最后一个读系统剪贴板(带字数/哈希指纹防污染) > **desktop screenshot 截图识别兜底确认"是不是真没回复"** > snapshot仅兜底标题。**禁走 browser_click + snapshot ref 点Grok的Copy按钮**(innerText抖动会E2006连错2次卡死)。
- 旧链路成功实测:ES5 evaluate 按 aria-label/title/text 找 Copy button 共4个→点最后一个→剪贴板读到9319字/19810字节/MD5 354c133bdbafaa639ccd98b365ff0ee0;零输入零发送零新标签。
- 只读回任务(步数<=8):步数紧张就只把新经验写进回执让中转追加;有余量(本轮用5步)才自己补写,写前备份到本号\临时(本次备份 10-问Grok.md.bak.202612221903)。
- 根因+修法详见 D:\模型\1号\成品\AI好帮手读Grok回复漏根因与修法-20261222.md。
## 自学习维护
干完把新坑/成功法补进本文件;坑修好过时删掉,只留当前有效。
## 读回bug修复(现行,2026-12-22)
- wait 不再要求 copy_buttons>=1(Grok复制钮 aria 不含 copy,曾卡死);正文增长+静默>=quiet_ms 即 COMPLETED 并直接回 text 全文。