# -*- coding: utf-8 -*-
"""主窗口：选自定义模型 → 发一条消息 → 看回显。

用法：python _wb_ui_pick_send.py "[483] Hy4 flash" "只回复 CUSTOMOK"
"""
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
    want = sys.argv[1] if len(sys.argv) > 1 else ""
    text = sys.argv[2] if len(sys.argv) > 2 else ""
    pages = json.load(urllib.request.urlopen("http://127.0.0.1:9333/json/list", timeout=5))
    target = [t for t in pages if t.get("type") == "page"
              and "windowAppId=settings" not in (t.get("url") or "")][0]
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

        async def click_xy(x, y):
            for ty in ("mousePressed", "mouseReleased"):
                await call(ws, h, "Input.dispatchMouseEvent", type=ty, x=x, y=y,
                           button="left", clickCount=1)

        async def key(k, code, vk, mods=0):
            for ty in ("keyDown", "keyUp"):
                await call(ws, h, "Input.dispatchKeyEvent", type=ty, key=k, code=code,
                           windowsVirtualKeyCode=vk, nativeVirtualKeyCode=vk, modifiers=mods)

        # 关掉可能已经打开的下拉
        await key("Escape", "Escape", 27)
        await asyncio.sleep(0.5)

        rect = await js("""
(() => { const b=document.querySelector('.cr-model-selector__trigger'); if(!b) return '';
  b.scrollIntoView({block:'center'});
  const r=b.getBoundingClientRect(); return JSON.stringify({x:r.x+r.width/2,y:r.y+r.height/2}); })()
""")
        if not rect:
            print("找不到模型选择器")
            return
        p = json.loads(rect)
        await click_xy(p["x"], p["y"])
        await asyncio.sleep(1.5)
        print("当前模型:", await js("(document.querySelector('.cr-model-selector__trigger')||{}).innerText"))

        if not want or not text:
            print("（只列选项）")
            return

        hit = await js("""
(() => {
  const want = %s;
  const nodes = [...document.querySelectorAll('*')].filter(el => {
    if (!el.offsetParent) return false;
    const t = (el.innerText || '').trim();
    return t.includes(want) && t.length < 80;
  });
  if (!nodes.length) return '';
  nodes.sort((a,b) => a.getBoundingClientRect().width * a.getBoundingClientRect().height -
                      b.getBoundingClientRect().width * b.getBoundingClientRect().height);
  const el = nodes[0];
  el.scrollIntoView({block: 'center'});
  const r = el.getBoundingClientRect();
  return JSON.stringify({x:r.x+r.width/2, y:r.y+r.height/2, t:(el.innerText||'').trim().slice(0,50),
                         w:Math.round(r.width), h:Math.round(r.height)});
})()
""" % json.dumps(want))
        if not hit:
            print("下拉里没找到", want)
            return
        hp = json.loads(hit)
        print("选项:", hp)
        await asyncio.sleep(0.3)
        await click_xy(hp["x"], hp["y"])
        await asyncio.sleep(1.5)
        print("选中后:", await js("(document.querySelector('.cr-model-selector__trigger')||{}).innerText"))

        box = await js("""
(() => { const e=document.querySelector('[contenteditable="true"]');
  if(!e) return null; e.focus(); const r=e.getBoundingClientRect();
  return JSON.stringify({x:r.x+r.width/2, y:r.y+r.height/2}); })()
""")
        if not box:
            print("找不到输入框")
            return
        b = json.loads(box)
        await click_xy(b["x"], b["y"])
        await asyncio.sleep(0.2)
        await key("a", "KeyA", 65, 2)
        await key("Delete", "Delete", 46)
        await call(ws, h, "Input.insertText", text=text)
        await asyncio.sleep(0.3)
        for ty in ("keyDown", "keyUp"):
            await call(ws, h, "Input.dispatchKeyEvent", type=ty, key="Enter", code="Enter",
                       windowsVirtualKeyCode=13, nativeVirtualKeyCode=13,
                       text="\r" if ty == "keyDown" else "")
        print("已发送，等 20s…")
        await asyncio.sleep(20)
        print((await js("document.body.innerText.slice(-700)") or ""))


asyncio.run(main())
