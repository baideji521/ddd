# -*- coding: utf-8 -*-
"""逐帧打时间戳，看是不是真增量。"""
import json, time, urllib.request

body={"model":"glm-5.4","stream":True,
      "messages":[{"role":"user","content":"写一段 400 字的短文，讲清晨的城市，直接正文。"}]}
req=urllib.request.Request("http://127.0.0.1:8460/v1/chat/completions",
    data=json.dumps(body).encode(), method="POST",
    headers={"Content-Type":"application/json","Accept":"text/event-stream"})
t0=time.time(); marks=[]
with urllib.request.urlopen(req, timeout=300) as r:
    for line in r:
        s=line.decode("utf-8","replace").strip()
        if not s.startswith("data:"): continue
        b=s[5:].strip()
        if not b or b=="[DONE]": continue
        try: o=json.loads(b)
        except Exception: continue
        for ch in o.get("choices") or []:
            d=(ch.get("delta") or {}).get("content")
            if d: marks.append((time.time()-t0, len(d)))
print("帧数:", len(marks))
if marks:
    print("首帧: %.2fs, 末帧: %.2fs, 跨度: %.2fs" % (marks[0][0], marks[-1][0], marks[-1][0]-marks[0][0]))
    print("前 8 帧时间:", ", ".join("%.2fs" % t for t,_ in marks[:8]))
    print("中间 8 帧:", ", ".join("%.2fs" % t for t,_ in marks[len(marks)//2:len(marks)//2+8]))
    print("总字数:", sum(n for _,n in marks))
