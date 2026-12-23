# -*- coding: utf-8 -*-
"""测试 web-chatgpt 中转的逐字流式：发 UTF-8 请求，实时打印每个 delta 的时间戳。"""
import json, time, urllib.request, sys

msg = sys.argv[1] if len(sys.argv) > 1 else "写一段10个字的中文自我介绍，不要换行。"
sid = sys.argv[2] if len(sys.argv) > 2 else "py-test-%d" % int(time.time())
body = json.dumps({"model": "web-chatgpt", "stream": True,
                   "messages": [{"role": "user", "content": msg}]}, ensure_ascii=False).encode("utf-8")
req = urllib.request.Request("http://127.0.0.1:8461/v1/chat/completions", data=body,
                             headers={"Content-Type": "application/json; charset=utf-8",
                                      "x-opencode-session": sid}, method="POST")
t0 = time.time()
n = 0; chars = 0; first = None; content = ""
with urllib.request.urlopen(req, timeout=180) as resp:
    for raw in resp:
        line = raw.decode("utf-8").strip()
        if not line.startswith("data:"):
            continue
        d = line[5:].strip()
        if d == "[DONE]":
            print("[%.2fs] DONE" % (time.time() - t0))
            break
        try:
            o = json.loads(d)
        except Exception:
            continue
        delta = o["choices"][0]["delta"].get("content", "")
        if delta:
            n += 1; chars += len(delta); content += delta
            if first is None:
                first = time.time() - t0
            if n <= 25:
                print("[%.2fs] #%02d %r" % (time.time() - t0, n, delta))
print("FIRST_CHAR=%.2fs  deltas=%d  chars=%d  total=%.2fs" % (first or 0, n, chars, time.time() - t0))
print("CONTENT:", content)
