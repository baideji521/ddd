# -*- coding: utf-8 -*-
"""看主窗口的模型选择器长什么样。"""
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
    target = [t for t in pages if t.get("type") == "page" and "windowAppId=settings" not in (t.get("url") or "")][0]
    async with websockets.connect(target["webSocketDebuggerUrl"], max_size=None) as ws:
        h = [0]
        await call(ws, h, "Runtime.enable")

        async def js(expr):
            r = await call(ws, h, "Runtime.evaluate", expression=expr, returnByValue=True,
                           awaitPromise=True)
            res = r.get("result", {})
            if res.get("exceptionDetails"):
                return "EXC " + json.dumps(res["exceptionDetails"])[:400]
            return (res.get("result") or {}).get("value")

        print("标题:", await js("document.title"))
        print("文本尾:", (await js("document.body.innerText.slice(-500)") or "")[:500])
        print("含模型名的元素:", await js("""
(() => {
  const out = [];
  document.querySelectorAll('button,[role="button"],div').forEach(el=>{
    const t = (el.innerText||'').trim();
    if (!t || t.length > 40) return;
    if (/DeepSeek|Hy4|GLM|模型/i.test(t) && el.offsetParent) {
      const r = el.getBoundingClientRect();
      out.push({t, tag: el.tagName, xy:[Math.round(r.x+r.width/2), Math.round(r.y+r.height/2)],
                cls:(el.className||'').toString().slice(0,50)});
    }
  });
  return JSON.stringify(out.slice(-25), null, 0);
})()
"""))


asyncio.run(main())
