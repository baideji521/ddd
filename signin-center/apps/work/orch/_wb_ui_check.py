# -*- coding: utf-8 -*-
"""检查设置→模型 面板是否读到了新的 models.json。"""
import asyncio
import json
import sys
import urllib.request

import websockets

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


async def call(ws, holder, method, **params):
    holder[0] += 1
    i = holder[0]
    await ws.send(json.dumps({"id": i, "method": method, "params": params}))
    while True:
        m = json.loads(await ws.recv())
        if m.get("id") == i:
            return m


async def main():
    pages = json.load(urllib.request.urlopen("http://127.0.0.1:9333/json/list", timeout=5))
    page = [t for t in pages if t.get("type") == "page" and "settings" in (t.get("url") or "")][0]
    async with websockets.connect(page["webSocketDebuggerUrl"], max_size=None) as ws:
        h = [0]
        await call(ws, h, "Runtime.enable")

        async def js(expr):
            r = await call(ws, h, "Runtime.evaluate", expression=expr, returnByValue=True,
                           awaitPromise=True)
            res = r.get("result", {})
            if res.get("exceptionDetails"):
                return "EXC " + json.dumps(res["exceptionDetails"])[:400]
            return (res.get("result") or {}).get("value")

        # 先切到别的面板再切回来，强制重新拉取
        for label in ("通用", "模型"):
            rect = await js("""
(() => { const b=[...document.querySelectorAll('button')].find(e=>(e.innerText||'').trim()===%s && e.offsetParent);
  if(!b) return ''; const r=b.getBoundingClientRect(); return JSON.stringify({x:r.x+r.width/2,y:r.y+r.height/2}); })()
""" % json.dumps(label))
            if not rect:
                print("跳过", label)
                continue
            p = json.loads(rect)
            for ty in ("mousePressed", "mouseReleased"):
                await call(ws, h, "Input.dispatchMouseEvent", type=ty, x=p["x"], y=p["y"],
                           button="left", clickCount=1)
            await asyncio.sleep(1.0)
        await asyncio.sleep(2.0)
        txt = await js("(document.querySelector('.settings-content, main')||document.body).innerText")
        print(txt[:2000])


asyncio.run(main())
