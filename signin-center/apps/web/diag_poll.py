# -*- coding: utf-8 -*-
import time, json, urllib.request, threading
stop = False
def poll():
    t0=time.time()
    last=-1
    while not stop:
        try:
            d=json.load(urllib.request.urlopen("http://127.0.0.1:8461/diag/answer",timeout=5))
            if d["len"]!=last:
                print("[%.2fs] len=%d stream=%s tail=%r"%(time.time()-t0,d["len"],d["streaming"],d["tail"]))
                last=d["len"]
        except Exception as e: print("poll err",e)
        time.sleep(0.2)
t=threading.Thread(target=poll,daemon=True); t.start()
# 发一个长问题（非流式，让后台采样）
body=json.dumps({"model":"web-chatgpt","stream":False,"messages":[{"role":"user","content":"请写一篇120字左右的中文短文，主题是人工智能的发展历史。"}]},ensure_ascii=False).encode()
req=urllib.request.Request("http://127.0.0.1:8461/v1/chat/completions",data=body,headers={"Content-Type":"application/json","x-opencode-session":"diag-poll-1"})
try:
    r=urllib.request.urlopen(req,timeout=120).read()
    print("RESP:",r[:120])
except Exception as e: print("req err",e)
stop=True; time.sleep(0.5)
