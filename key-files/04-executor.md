# 04 执行器工具（每单必读，2026-12-22 Ha定）

执行器就是你的工具。不会用不许猜名字，照下面格式抄，只换值。
去哪台由中转代码定：不填执行器参数、不用选、不要提换机。

## 直接调的工具（不要塞进 hub_cmd）
- browser_goto{url}、browser_tabs{}、browser_snapshot{limit,text}、browser_click{ref}、browser_type{ref,text}、browser_press{key}、wait_for_ai_response{tabId或url}
- sysinfo{}、web_search{query,limit}、pull_file{src_path}（拉成品/截图回本号成品，一调就拉，禁自己拼分块）
网页操作走 browser_* 加 01 技能，不用 desktop 点网页。

## hub_cmd{kind,tool,args}，args 必须是对象
- 读文件：kind=file，tool=read，args={path:"D:/模型/技能库/04-电脑控制-执行器.md"}（limit/offset 可选）
- 写文件：kind=file，tool=write，args={path:"D:/模型/<你的号>号/成品/xxx.md",content:"全文"}（append:true 追加）
- 改文件：kind=file，tool=edit，args={path:"完整路径",old:"原文一字不差",new:"新文"}
- 列目录：kind=file，tool=list，args={path:"D:/模型/技能库"}
- 搜内容：kind=file，tool=search，args={path:"D:/模型/技能库",pattern:"关键词"}
- 跑 Python：kind=exec，tool=python，args={code:"print(40+2)"}。code 必须放 args 里且非空。
- 跑命令：kind=exec，tool=cmd，args={command:"dir D:\\模型"}；PowerShell 用 tool=powershell，args={command:"..."}，少用，慢。
- 抓网页：kind=web，tool=fetch，args={url:"https://example.com"}；搜索优先 web_search 工具。
- 知识库：kind=kb，tool=list，args={}；tool=search，args={query:"关键词"}；tool=read，args={path:"文件名片段"}
- 系统：kind=sys，tool=sysinfo，args={}；tool=process，args={name:"chrome"}；tool=clipboard，args={} 读、args={text:"..."} 写；tool=notify，args={message:"..."}
- 桌面：kind=desktop，tool=windows，args={}；tool=screenshot，args={}（默认小图，回 path/bytes）；tool=focus，args={titleContains:"窗口标题"}；tool=snapshot，args={titleContains:"窗口标题"}。桌面 click/type/press 先 snapshot 拿 ref，不猜参数。
- 多条一起：kind=batch，tool=batch，args={steps:[{kind:"file",tool:"read",args:{path:"完整路径"}}]}，每步同上格式。

## 禁编名（E1003/E1004 根源，写死）
- 没有 tool=run、sh、fi、read_file。kind=shell/python/exec 配 tool=run 全是错的。
- 跑代码只用 exec+python+args.code；跑命令只用 exec+cmd+args.command。
- code/command 为空、或写在 args 外面，就是没干活，回 E1004。先查 args.code/command 是不是空。
- kind/tool 写错回 E1003。收到 E1003 看回执 allowed 清单和 hint，照着改名重发，不许再猜第二个名字。
- args 不许写成字符串；路径写完整路径。

## 干活规矩
- 打开窗口/文件夹必须置前给 Ha 看，回读 foreground 标题；没前台回执不许说已显示。
- 成品落本号成品、临时落本号临时，新文件名不覆盖；回执报完整路径+字节+MD5，只回 OK 不算。
- 本机以外的电脑不碰、不导出、不改动，除非 Ha 明说。密钥/隧道不进聊天、不写明文；验证码/UAC/密码归 Ha。
- 子进程防黑窗：CREATE_NO_WINDOW 加在正确的 subprocess 调用上，改完验可见黑窗=0。
回执：号|干了啥|证据数字/路径/字节/MD5/ms|错误码|下一步。
