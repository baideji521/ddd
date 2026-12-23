# -*- coding: utf-8 -*-
"""设置窗口：真实鼠标点「模型」→「添加模型」，打印弹窗字段。"""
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
                return "EXC " + json.dumps(res["exceptionDetails"])[:300]
            return (res.get("result") or {}).get("value")

        async def click_text(label):
            rect = await js("""
(() => { const b=[...document.querySelectorAll('button')].find(e=>(e.innerText||'').trim()===%s && e.offsetParent);
  if(!b) return ''; const r=b.getBoundingClientRect();
  return JSON.stringify({x:r.x+r.width/2, y:r.y+r.height/2}); })()
""" % json.dumps(label))
            if not rect:
                return "找不到按钮 " + label
            p = json.loads(rect)
            for ty in ("mousePressed", "mouseReleased"):
                await call(ws, h, "Input.dispatchMouseEvent", type=ty, x=p["x"], y=p["y"],
                           button="left", clickCount=1)
            return "点击 %s @(%.0f,%.0f)" % (label, p["x"], p["y"])

        print(await click_text("模型"))
        await asyncio.sleep(2.0)
        print("active:", await js("(() => { const a=document.querySelector('.settings-navigation__item--active'); return a ? a.innerText : '?'; })()"))
        print("面板:", await js("(document.querySelector('.settings-content, main')||document.body).innerText.slice(0,400)"))
        print(await click_text("添加模型"))
        await asyncio.sleep(2.0)
        print(await js("""
(() => {
  const dlg = document.querySelector('[role="dialog"], .wb-dialog, .wb-modal') || document.body;
  const items = [];
  dlg.querySelectorAll('input,textarea,select,[role="combobox"],button').forEach(el=>{
    if (el.offsetParent === null) return;
    const r = el.getBoundingClientRect();
    items.push({tag: el.tagName, type: el.type || el.getAttribute('role') || '',
      ph: el.getAttribute('placeholder')||'', txt: (el.innerText||'').trim().slice(0,30),
      xy: [Math.round(r.x+r.width/2), Math.round(r.y+r.height/2)],
      cls: (el.className||'').toString().slice(0,50)});
  });
  return JSON.stringify(items, null, 0);
})()
"""))


asyncio.run(main())
