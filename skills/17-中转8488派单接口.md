# 17 中转8488派单与状态接口（站：127.0.0.1:8488，本号自建经验文件）

> 建文件依据：Ha定自学习维护——进任何网站先找带站名经验文件，没有干完自己建。本文件记"跟中转/后台对话"的确定顺序，不是收件箱看件（那个在 12-收件箱8488.md）。编号取 17（列表里 09 已被"问ChatGPT/黑窗巡检"撞号占用，16 是最大已用号，故新文件从 17 起，不再制造撞号）。

## 正常顺序（照做，别回回考虑）
1. **发任务**：`POST http://127.0.0.1:8488/api/run`，body `{agent, task, executor}`（实测字段就这三个，见12技能已登记接口）。executor 必须写执行器真名（`local-default`/默认），漏了必回 E1005。
2. **查活着没**：`GET /api/status` → 有 ok/ts 才算通；不通先看是不是端口被占（12技能坑：8488已有就复用，别硬开新口）。
3. **读实时态**：`GET /api/live?t=<时间戳>`（t 防缓存，不带 t 可能命中旧响应）。
4. **拿模型表**：`GET /api/models`；配置读写 `GET/POST /api/config`。
5. **加/删号**：`POST /api/agents/add`、`/api/agents/delete`。**删号自动重排（已落地）**：删掉任一编号后其余编号自动前移重排成连续的 1..N，不留断号；重排后旧号↔模型对应作废，派单前现查 `GET /api/config` 名单按新号核对模型再派，不许凭旧表派错号、不许再指向已删旧号；32 角色表与技能列表随重排同步更新。现状（2026-12-23 现查）：只有 a01-a08 共 8 个号，全部在线。
6. **验可达口径**：根地址回 200 + 目标接口回 JSON `ok:true` + 关键字段非空，三项齐才算通；只回 HTML 或空 body = 路径错，别当成功报。

## 已知坑（当前有效）
- **中文乱码**：Invoke-WebRequest 默认按 ISO 解码，中文变问号。修法：`[Console]::OutputEncoding=[Text.Encoding]::UTF8` 或 WebClient 设 `Encoding=UTF8`。
- **引号炸**：`powershell -Command` 内嵌双引号/转义易 exit 255。prompt 里避免嵌套引号，用空串拼接。
- **写回编码**：JSON/md 统一 UTF8 无 BOM —— `New-Object Text.UTF8Encoding $false`。
- **别拼直链**：`/api/inbox/file?name=`、`/inbox/<名>`、`/file?name=` 全 404；定位只认页内 `#inbox?item=<完整文件名>`。
- **hub_cmd 调不到这些接口时**：走 `kind=web tool=fetch`（合法组合，见入口清单），别去调 `browser_*`（那 9 个是编排层工具，塞进 hub kind 必 E1003）。
- **findstr 数中文关键词不可靠**（cmd GBK vs 文件 UTF-8，返 exit 1 = E2003）→ 核内容一律 `kind=file tool=read` 读全文。

## 会话标识/继续单 bug（2026-12-23 确证，改 session_router/chat 前必读）

- **继续单带文件名被挡**：继续单写了文件名（如 wbcont2.txt）时，旧 `not files` 条件挡掉 continue 分支 → reason=no_match、历史0条、模型读不存在文件报 E2006。修法（文件优先版）：继续/接着/还是命中后查最近10个未结话题，文件 overlap 对得上的优先，都对不上或没提文件才取最近（并列取最近）；只删 not files 一律接最近会串话题（同号两未结时“继续改旧文件”串进新话题）。验收看日志 reason=continue_marker、同 sid、收到历史>0，并看 relay 日志实际补给上游条数（8488 自己计数不算增量证据）。
- **会话头别盲信外部推测**：WorkBuddy relay(8460) 优先认 `X-Conversation-ID`，其次 `x-session-id`/`x-opencode-session`，本来就能认话题；千问 relay(8470) 无状态透传、不读会话头，话题靠 8488 发全量 messages。所有 kind 加发 `x-opencode-session`（重试也带、原头保留）无害无403，但不是认话题的根因。怀疑认不出话题先读 relay 识别会话的代码再下结论，别凭外部方案猜。
- **压缩/三窗口/单号/锁验收**：压缩必须 fork() 换新 sid 全量发一次，不沿用旧 sid；三窗口后续单不提平台名按单号或 parent_id 接回原窗口，提另一家仍分开；单号整词匹配（job-0003 不许命中 job-00030）；启动清遗留锁防卡15分钟。验收一律看中转日志：sid 是否同/换对、收到历史条数、补给上游条数（只补新轮次），不看口头汇报。

## 自学习维护
干完把新坑/成功法补进本文件；坑修好过时删掉，只留当前有效。

## 工具名入口清单(hub 注册表自动核验 2026-12-22)
- 合法 kind(9): cmd / powershell / python / shell / exec / web / kb / sys / stopgate
- 各 kind 可用 tool:
  - sys: sysinfo, process, auto_allow_clipboard, clipboard, notify
  - exec|cmd|powershell|shell|python: cmd, powershell, python
  - web: fetch, search
  - kb: list, read, search
  - file: edit, list, read, search, write
  - stopgate: status, check, stop_agent, clear_stop, suspend_agent, resume_agent
- 拦截清单(这 9 个是客户端编排层工具,不是 hub kind 内工具,塞进 tool 字段必回 E1003): browser_goto, browser_tabs, browser_snapshot, browser_press, browser_click, browser_type, wait_for_ai_response, pull_file, hub_cmd

## TRAE协议对齐(2026-12-23真修)
- 身份:请求体user_id/variables.unique_user_id以token/cloudide uid为准,注册表不一致拒绝发请求报E_TRAE_IDENTITY_MISMATCH;版本从客户端product.json动态读(appVersion),不写死旧版;不塞_align等非原生键;request_seq递增,x-trae-request-id每请求随机,referer与api5-normal真实通道一致,UA=VSCode版本(Trae CN),VSCode-SessionId按进程启动轮换每账号独立。
- 设备:不再顺延+1/+2自造假设备;同机多账号共用真实machine/device如实发,签到9095是同设备限制不能靠假号绕。X-Market-Client-Id=VSCode版本串。
- 技能:派单system <available_skills>名字+描述+完整路径(命中2-4,02+04必带),不发全文,user尾巴不再附文件名;认领读成功后记账;通用说明只新窗口发。TRAE中转把清单填原生skill_list元数据+恢复Skill工具,system进variables.global_rule,user_input只留任务原文,environment_context只放shell/仓库不塞技能名单。知识库走检索片段不拼全文。
- 熔断:停warmup假任务,同账号并发1,401/4011/429立刻暂停上报不重试(等Ha放行去标记)。
- 删账号:注册表没有=已删,heal不许按快照自动加回;刷新凭据(bind_or_update/replace)会按客户端当前登录账号重新添加,删后别在该账号登录态下刷新。残留清:快照目录/.switch-backup/last_rows/monitor文件。
