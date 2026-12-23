# -*- coding: utf-8 -*-
"""决定性实验：不给历史，只问「刚才的暗号」，看上游自己记不记得。"""
import json, sys, urllib.request
sys.path.insert(0, r"D:\WorkBuddyOrch")
import wb
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
tok, _ = wb.get_token("483")

def ask(messages):
    body = {"model": "deepseek-v4.1-flash", "stream": True, "messages": messages}
    req = urllib.request.Request("https://copilot.tencent.com/v2/chat/completions",
        data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + tok,
                 "User-Agent": "codebuddy-cli/5.12.3", "Accept": "text/event-stream"})
    out=[]
    with op.open(req, timeout=180) as r:
        for line in r:
            s=line.decode("utf-8","replace").strip()
            if not s.startswith("data:"): continue
            b=s[5:].strip()
            if not b or b=="[DONE]": continue
            try: o=json.loads(b)
            except Exception: continue
            for ch in o.get("choices") or []:
                d=(ch.get("delta") or {}).get("content")
                if d: out.append(d)
    return "".join(out)

r1 = ask([{"role":"user","content":"记住暗号：紫色-88。只回复 OK。"}])
print("第1轮（告知暗号）:", r1[:40])
r2 = ask([{"role":"user","content":"刚才的暗号是什么？只回答暗号。"}])
print("第2轮（不带历史）:", r2[:80])
print("不带历史还能记住:", "紫色-88" in r2 or "紫" in r2)
