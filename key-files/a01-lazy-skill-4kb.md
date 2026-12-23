# AI好帮手懒加载技能（核心版，细节按需读全量技能）
链：智能体→ai-browser-helper MCP(只做客户端连桥17698，永不监听17601-17610)→桥→扩展→浏览器。禁desktop/windows-control点网页，桌面只置前+截图。
一步一单：1单=1原子动作+1结束断言；派单≤120字。例：`goto example.com，断言title含Example，回6字段。`
回执6字段：id/ok/code/ms/evidence/next。evidence=title+url/ref/changed/value/exitCode/大小MD5之一以上，只回OK不算。
流程：tabs选目标切过去置前→snapshot(interactive,limit40,query过滤)拿ref→click/type/press按ref→验断言。看到目标立刻点，不反复snapshot。
熔断：snapshot单步≤1次；同页同hash连2次必blocked；click无变化只重试1次；stale重新snapshot1次；单任务≤6步；同code连错2次或单步>3000ms abort回报卡点。
领单绑owner+tab：只动单里tabId，后台单focus=false不抢Ha焦点；前台单切标签+窗口置前给Ha看。
STOPPED立刻停手回wait，不自己clear，不重开Ha关的浏览器。needsConfirm先问Ha；验证码/滑块/密码/UAC归Ha。
工具：browsers/tabs/goto/snapshot/click/type/press/closeTab/scroll/select/upload/wait/inspect/pending/ai_chat/debug。参数细节、错误码、调试 op 按需读全量《技能-AI好帮手给1号.md》，不要开工全读。
验收线：单步P50≤900ms、P95≤1800ms、无效绕圈<5%、抢焦点0/百单。没回执不报完成。
