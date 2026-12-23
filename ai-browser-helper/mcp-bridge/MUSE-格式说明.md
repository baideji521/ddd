# AI好帮手 + 实时多口通道（2026-12-21 v4）

## 实时多口（内存互交，不落硬盘）
- D:\签到中心\hub\realtime_hub.py 常驻，端口 17701-17708 并行，每口多线程。
- POST http://127.0.0.1:1770X/cmd 同步执行、结果直接回请求者，id/agent 原样回。
  - 浏览器 {id,agent,kind:browser,tool,args}；执行器 {kind:python,code} 或 {kind:shell,command}
- 实测8口并发总2268ms，浏览器类约160ms。
- Muse云端够不到PC本地端口，只能经签到中心inbox进门，进门后一趟走内存多步跑完。8491/task只是写inbox排队。

## daemon v4（17699/cmd）
- goto默认newTab=true；snapshot {text:true,limit:400}读正文；type过期自动重试。
- actions.js已修输入框名字误判。关标签：goto激活+press Control+w。
- 耗时 tabs3-7ms snapshot130-280ms goto约1240ms type110-290ms。
