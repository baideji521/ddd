# -*- coding: utf-8 -*-
"""抓一条 WorkBuddy 自己发出的 /v2/chat/completions，看它到底发了多少历史。"""
import asyncio
import json
import sys
import time
import urllib.request

import websockets

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

TARGETS = json.load(urllib.request.urlopen("http://127.0.0.1:9333/json/list", timeout=5))


async def main():
    page = [t for t in TARGETS if t.get("type") == "page"][0]
    async with websockets.connect(page["webSocketDebuggerUrl"], max_size=None) as ws:
        seq = {"i": 0}
        events = []

        async def pump(timeout=0.5):
            end = time.time() + timeout
            while time.time() < end:
                try:
                    m = json.loads(await asyncio.wait_for(ws.recv(), timeout=max(0.05, end - time.time())))
                except asyncio.TimeoutError:
                    return
                events.append(m)

        async def call(method, **params):
            seq["i"] += 1
            i = seq["i"]
            await ws.send(json.dumps({"id": i, "method": method, "params": params}))
            while True:
                m = json.loads(await ws.recv())
                if m.get("id") == i:
                    return m
                events.append(m)

        async def js(expr):
            r = await call("Runtime.evaluate", expression=expr, returnByValue=True,
                           awaitPromise=True)
            return (r.get("result", {}).get("result") or {}).get("value")

        await call("Runtime.enable")
        await call("Network.enable")

        # 1) 新建任务，别污染现有会话
        await js("(() => { const b=[...document.querySelectorAll('button')]"
                 ".find(e=>(e.innerText||'').includes('新建任务')); if(b) b.click(); return !!b; })()")
        await pump(2.0)

        # 2) 点输入框并输入
        box = await js("""
(() => { const e=document.querySelector('[contenteditable="true"]');
  if(!e) return null; const r=e.getBoundingClientRect();
  return JSON.stringify({x:r.x+r.width/2, y:r.y+r.height/2}); })()""")
        if not box:
            print("找不到输入框")
            return
        b = json.loads(box)
        for ty in ("mousePressed", "mouseReleased"):
            await call("Input.dispatchMouseEvent", type=ty, x=b["x"], y=b["y"],
                       button="left", clickCount=1)
        await pump(0.3)
        # 清空 + 输入
        for ty in ("keyDown", "keyUp"):
            await call("Input.dispatchKeyEvent", type=ty, key="a", code="KeyA",
                       windowsVirtualKeyCode=65, nativeVirtualKeyCode=65, modifiers=2)
        for ty in ("keyDown", "keyUp"):
            await call("Input.dispatchKeyEvent", type=ty, key="Delete", code="Delete",
                       windowsVirtualKeyCode=46, nativeVirtualKeyCode=46)
        await call("Input.insertText", text="1+1=? 只回复数字")
        await pump(0.4)

        # 3) 回车发送
        for ty in ("keyDown", "keyUp"):
            await call("Input.dispatchKeyEvent", type=ty, key="Enter", code="Enter",
                       windowsVirtualKeyCode=13, nativeVirtualKeyCode=13,
                       text="\r" if ty == "keyDown" else "")
        print("已发送，等请求…")

        # 4) 抓请求
        hit = None
        t0 = time.time()
        while time.time() - t0 < 90 and not hit:
            await pump(1.0)
            for m in events:
                p = m.get("params") or {}
                if m.get("method") == "Network.requestWillBeSent":
                    url = (p.get("request") or {}).get("url") or ""
                    if "chat/completions" in url:
                        hit = p
                        break

        if not hit:
            print("没抓到 chat/completions 请求")
            return

        req = hit["request"]
        post = req.get("postData")
        if not post:
            r = await call("Network.getRequestPostData", requestId=hit["requestId"])
            post = (r.get("result") or {}).get("postData")
        print("URL:", req["url"])
        print("POST 大小: %s 字节" % len(post.encode("utf-8") if post else b""))
        if not post:
            print("(没拿到请求体)")
            return
        body = json.loads(post)
        msgs = body.get("messages") or []
        print("顶层字段:", sorted(body.keys()))
        print("messages 条数:", len(msgs))
        roles = {}
        for mm in msgs:
            roles[mm.get("role")] = roles.get(mm.get("role"), 0) + 1
        print("角色分布:", roles)
        print("system 长度:", [len(str(mm.get("content"))) for mm in msgs if mm.get("role") == "system"])
        print("\n--- 最后 3 条 ---")
        for mm in msgs[-3:]:
            c = mm.get("content")
            c = c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
            print("[%s] %s" % (mm.get("role"), c[:220].replace("\n", " ")))
        print("\n--- 第一条 ---")
        c = msgs[0].get("content") if msgs else ""
        c = c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
        print("[%s] %s" % (msgs[0].get("role") if msgs else "?", c[:400].replace("\n", " ")))


asyncio.run(main())
