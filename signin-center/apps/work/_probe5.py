import json, time, urllib.request, collections
body={"model":"轮询模型_deepseek-v4.1-flash","stream":True,"max_tokens":4000,
      "messages":[{"role":"user","content":"请逐条列出 1 到 120 的平方，格式『N -> 结果』，每行一条，不要任何解释和总结。"}]}
req=urllib.request.Request("http://127.0.0.1:8460/v1/chat/completions",
    data=json.dumps(body,ensure_ascii=False).encode(),
    headers={"Content-Type":"application/json","User-Agent":"opencode/0.1 (wb-probe)","Authorization":"<REDACTED>"})
t0=time.time(); fr=[]
with urllib.request.urlopen(req,timeout=300) as r:
    while True:
        ln=r.readline()
        if not ln: break
        s=ln.decode("utf-8","replace").strip()
        if not s.startswith("data:"): continue
        d=s[5:].strip()
        if d=="[DONE]": fr.append((time.time()-t0,0,'DONE')); continue
        try:
            o=json.loads(d); dl=(o.get("choices") or [{}])[0].get("delta") or {}
            txt=(dl.get("content") or "")+(dl.get("reasoning_content") or "")
            fr.append((time.time()-t0,len(txt),'tool' if dl.get('tool_calls') else 'txt'))
        except Exception: fr.append((time.time()-t0,0,'?'))
T=fr[-1][0] if fr else 0
print("帧 %d | 总 %.2fs | 首帧 %.2fs"%(len(fr),T,fr[0][0] if fr else 0))
print("\n按 0.5s 时间桶统计新到达的字符数（真流式应随时间近似匀速铺开）:")
b=collections.Counter()
for t,n,_ in fr: b[int(t*2)/2]+=n
tot=sum(b.values())
for k in sorted(set([int(t*2)/2 for t,_,_ in fr])):
    v=b[k]; print("  +%5.1fs  %6d 字符  %s"%(k,v,'#'*min(60,int(v/max(1,max(b.values()))*60))))
print("总输出字符:",tot)
# cumulative progress curve at 10% steps
cum=0; marks={i/10 for i in range(1,11)}; out=[]
for t,n,_ in fr:
    cum+=n
    while marks and cum>=tot*min(marks):
        pass
prev=0
print("\n输出进度 vs 已耗时:")
for p in [0.1,0.25,0.5,0.75,1.0]:
    c=0
    for t,n,_ in fr:
        c+=n
        if c>=tot*p: print("   %3d%% 完成于 +%.2fs (%.0f%% of total time)"%(p*100,t,t/T*100)); break
