# 11 搜GitHub（必读）
## 正常顺序
1. 多角度关键词搜(功能词+star/awesome/中文别名),官方仓库优先。
2. 看星数/forks/最近更新/license/issues,高星高评论优先;多榜交叉核星数不单信一处。
3. 读README+关键代码再下结论,不整库塞模型,只取相关技能文件夹进本地库并登记技能列表。
4. 回执:仓库名+星数+license+为什么选+落点。
## 已知坑
- 星数会变,报数带日期;同名仿冒仓库核owner。
- 搜索结果跑偏时换英文关键词+site限定。
## 浏览器操作规矩(2026-12-22 a03补,与01对齐)
- **复用旧标签、新建前先数**:同站已有 github.com 标签直接复用置前(`reused_tab/broughtFront/focusedWindow/foreground` 四项缺一不算完成);**标签总数≤5 硬闸**,新标签前 `browser_tabs` 数一遍,≥5 不许再开,先关无关/重复标签;每单收尾自查并在回执写"收尾tab数=N"。别为每个仓库各开一标签,同一标签内跳 URL 即可。
- **DOM直读优先,别靠 snapshot ref 猜**:仓库页拿 star/license/更新时间用 `hub_cmd kind=browser tool=evaluate`(ES5写法,var+function,**禁箭头函数+正则否则 E9999 missing ) after argument list**),例:读 `#repo-stars-counter-star` 的 textContent、`[data-testid="license-link"]`、`relative-time` 的 datetime。snapshot 只当次有 ref,过期 E2006 重抓,不拿旧ref重试。
- **懒渲染/虚拟列表**:搜索页结果边滚边出,一次 innerText 拿不全。判"没结果"前必须滚动容器 `scrollTop=scrollHeight` 后再读一次;**读不到内容不许直接判"没有这个仓库",走 desktop screenshot 看图确认是真空列表还是限流/登录墙/JS没跑完**(同10-问Grok「截图兜底」口径)。
- **净正文与整页分开报**:回执字数写清"整页N字 / 净正文M字(M<N)"。GitHub 页面 body.innerText 含导航栏、侧栏、页脚(Facts/Releases/Languages),实测远大于 README 本身,把整页数当 README 字数会虚高(参照 Grok 整页6772 vs 净正文4046)。
- **拉文件/成品**:落地一律 `pull_file(src_executor,src_path)` 或 `kind=file tool=write`,统一 UTF8 无 BOM;跨执行器别自己拼分块拉。
- **接口比页面稳**:只要 star/description/language,优先 `https://api.github.com/search/repositories?q=...&sort=stars` 走 `kind=web tool=fetch`(合法组合),JSON 里 `stargazers_count`/`license.spdx_id`/`pushed_at` 直接就是数,省掉渲染等待;未授权 API 限 60次/小时,超了回页面法。**别把这些工具名塞进 hub kind**(E1003)。
- **中文检索/计数**:核文件内容用 `kind=file tool=read` 读全文,**别用 exec cmd findstr 数中文关键词**(cmd GBK vs 文件 UTF-8,匹配不上返 exit 1 = E2003,dir /b 也乱码)。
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
