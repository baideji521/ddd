# -*- coding: utf-8 -*-
import json, sys, urllib.request
sys.path.insert(0, r"D:\WorkBuddyOrch")
import wb
op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
tok, _ = wb.get_token("483")

def run(tag, content):
    body = {"model": "deepseek-v4.1-flash", "stream": True,
            "messages": [{"role": "user", "content": content}]}
    req = urllib.request.Request("https://copilot.tencent.com/v2/chat/completions",
        data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + tok,
                 "User-Agent": "codebuddy-cli/5.12.3", "Accept": "text/event-stream"})
    usage = {}
    with op.open(req, timeout=180) as r:
        for line in r:
            s = line.decode("utf-8", "replace").strip()
            if not s.startswith("data:"): continue
            b = s[5:].strip()
            if not b or b == "[DONE]": continue
            try: o = json.loads(b)
            except Exception: continue
            if isinstance(o.get("usage"), dict) and o["usage"]: usage = o["usage"]
    print("%-12s 输入 %5d 字 | prompt=%s 命中缓存=%s 未命中=%s credit=%s" % (
        tag, len(content), usage.get("prompt_tokens"),
        usage.get("prompt_cache_hit_tokens"), usage.get("prompt_cache_miss_tokens"),
        usage.get("credit")))

run("小请求", "只回复两个字：收到")
run("大前缀第1次", "这是一段用于测试前缀缓存的说明文字。" * 400 + "\n\n只回复两个字：收到")
run("大前缀第2次", "这是一段用于测试前缀缓存的说明文字。" * 400 + "\n\n只回复两个字：收到")
