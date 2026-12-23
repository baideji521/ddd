# 一步一单派单模板（派单方用，2026-12-22）
规则：1单≤120字、1原子动作+1结束断言、绑owner+tabId、后台focus=false、回执6字段。
格式：`[a01|tab=<tabId>|focus=false] <动作>；断言:<可验条件>；回id/ok/code/ms/evidence/next。`
例1：`[a01|tab=当前|focus=true] goto https://example.com；断言:title含Example；回6字段。`
例2：`[a01|tab=123|focus=false] snapshot query=发送 limit=40；断言:有ref；回6字段。`
例3：`[a01|tab=123|focus=false] click ref=5；断言:changed=true；回6字段。`
熔断：snapshot单步≤1次，同hash连2次blocked，click无变化重试≤1，单任务≤6步，同code连错2次或单步>3000ms abort。
验收：单步P50≤900ms P95≤1800ms 绕圈<5% 抢焦点0/百单。没回执不报完成，OK alone不算。

## 整单自主派单格式（2026-12-22 Gemini全背景诊断+实测，默认用这个，一步一单只作熔断）
字段：id唯一/type=ai/assignee/need/goal/steps(整单连跑,覆盖一步一单,中间不wait不汇报,出错才停报)/accept(硬证据)/priority(correction插队)/ttl默认600秒过期作废。
回执6字段id/ok/code/ms/evidence/next，evidence无title/url/exitCode/value/changed/文件MD5等证据 complete被E_NO_EVIDENCE拦。
wait挂住：单次55秒回PENDING，禁止输出文字静默续挂；complete后立刻再wait。
根因：waiting非终态被模型当完成刷话、控制/数据混流、缺验收门禁、旧单残留、轮次税。
实测：整单3步76秒、stop pushMs=1、同id dup拦截、完成防重投、更正不丢、旧单清5张、空完成拦截。
停闸双源规矩：清停/停必须走hub stopgate入口(kind=stopgate)，broker单独clear不清hub会stale冲突；查状态两边都看。
真等待(Ha定2026-12-22):挂住逻辑在中转,没任务中转给它挂住;挂住接口=python D:\签到中心\mcp-relay\wait_task.py <编号>只带编号无限等待静默不输出,真任务到才醒,禁MCP wait_task短超时PENDING刷话;回执接口=complete_task只带id/ok/evidence正常回执,两接口参数分开不混;回执后单独跑挂住接口。开页goto验broughtFront=true+foreground+当前标签,缺一不发消息。

派单必填executor(Ha定2026-12-22,接口写死):每次派任务必须带executor执行器名字/编号,派单方说了算Ha不选,不是系统自动认;平常默认本地执行器就写executor=默认(签到中心),Ha点名建总才写executor=建总,没点名绝不去建总;写哪个就去哪个干(远近一样),没在线明确回E3002拒绝,绝不换别的偷干;缺executor/空值接口直接回E1005缺参拒绝派单并告诉缺executor,派单方补齐参数再派,不许猜、不许默认偷换。后台闭环接口POST /api/run {agent,task,executor,id,session,thinking}。

回执标准(Ha定2026-12-22,必须明明白白):回执必含 做好没(ok true/false)/哪里有问题(无问题写无,有问题写卡在哪+错误码)/数字证据(大小字节/MD5/时长ms/title+url/foreground/exitCode等实测数,禁只回OK)/落点(Ha本地完整路径)。成品/截图直接拉到Ha本地(如桌面模1)给Ha看,不经主助手云端转发浪费token,主助手只极小文字报落点。检帧/检图本地检测,只回小数字(帧数/清晰度/色差/合格与否),不把图经云端。

思考模式:派单带thinking字段,小任务off不思考,长/大/紧任务high思考,auto按大小自动选;跟客户端模式对齐,回执报thinking/reasoning_chars。
