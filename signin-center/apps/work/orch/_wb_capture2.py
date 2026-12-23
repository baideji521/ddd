# -*- coding: utf-8 -*-
"""在同一个会话里连发两条消息，看点第二次请求是否把第一次的历史也带上。"""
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


async def call(ws, holder, method, **params):
    holder[0] += 1
    i = holder[0]
    await ws.send(json.dumps({"id": i, "method": method, "params": params}))
    while True:
        m = json.loads(await ws.recv())
        if m.get("id") == i:
            return m


async def js(ws, h, expr):
    r = await call(ws, h, "Runtime.evaluate", expression=expr, returnByValue=True,
                   awaitPromise=True)
    return (r.get("result", {}).get("result") or {}).get("value")


async def send_message(ws, h, text):
    box = await js(ws, h, """
(() => { const e=document.querySelector('[contenteditable="true"]');
  if(!e) return null; const r=e.getBoundingClientRect();
  return JSON.stringify({x:r.x+r.width/2, y:r.y+r.height/2}); })()""")
    if not box:
        raise RuntimeError("找不到输入框")
    b = json.loads(box)
    for ty in ("mousePressed", "mouseReleased"):
        await call(ws, h, "Input.dispatchMouseEvent", type=ty, x=b["x"], y=b["y"],
                   button="left", clickCount=1)
    await asyncio.sleep(0.2)
    for ty in ("keyDown", "keyUp"):
        await call(ws, h, "Input.dispatchKeyEvent", type=ty, key="a", code="KeyA",
                   windowsVirtualKeyCode=65, nativeVirtualKeyCode=65, modifiers=2)
    for ty in ("keyDown", "keyUp"):
        await call(ws, h, "Input.dispatchKeyEvent", type=ty, key="Delete", code="Delete",
                   windowsVirtualKeyCode=46, nativeVirtualKeyCode=46)
    await call(ws, h, "Input.insertText", text=text)
    await asyncio.sleep(0.3)
    for ty in ("keyDown", "keyUp"):
        await call(ws, h, "Input.dispatchKeyEvent", type=ty, key="Enter", code="Enter",
                   windowsVirtualKeyCode=13, nativeVirtualKeyCode=13,
                   text="\r" if ty == "keyDown" else "")


async def main():
    pages = json.load(urllib.request.urlopen("http://127.0.0.1:9333/json/list", timeout=5))
    page = [t for t in pages if t.get("type") == "page"][0]
    nodes = json.load(urllib.request.urlopen("http://127.0.0.1:9334/json/list", timeout=5))
    node = [t for t in nodes if t.get("type") == "node"][0]

    async with websockets.connect(page["webSocketDebuggerUrl"], max_size=None) as pws, \
               websockets.connect(node["webSocketDebuggerUrl"], max_size=None) as nws:
        ph, nh = [0], [0]
        await call(pws, ph, "Runtime.enable")
        await call(nws, nh, "Runtime.enable")

        # 新会话
        await js(pws, ph, "(() => { const b=[...document.querySelectorAll('button')]"
                          ".find(e=>(e.innerText||'').includes('新建任务')); if(b) b.click(); return !!b; })()")
        await asyncio.sleep(2.0)
        await call(nws, nh, "Runtime.evaluate",
                   expression="globalThis.__wbcap = []; 'cleared'", returnByValue=True)

        print("第 1 条…")
        await send_message(pws, ph, "记住暗号：蓝色-77。只回复 OK。")
        await asyncio.sleep(25)

        print("第 2 条…")
        await send_message(pws, ph, "刚才的暗号是什么？只回答暗号本身。")
        await asyncio.sleep(30)

        raw = await js(nws, nh, "JSON.stringify((globalThis.__wbcap||[]).map(c=>({len:c.len,via:c.via,url:c.url})))")
        caps = json.loads(raw or "[]")
        print("\n抓到 %d 条 chat/completions 请求：" % len(caps))
        for i, c in enumerate(caps):
            print("  第%d条: %d 字节 via=%s" % (i + 1, c["len"], c["via"]))

        for i in range(len(caps)):
            raw = await js(nws, nh, "JSON.stringify((globalThis.__wbcap||[])[%d])" % i)
            if not raw:
                continue
            obj = json.loads(raw)
            try:
                body = json.loads(obj["body"])
            except Exception:
                print("第%d条解析失败" % (i + 1))
                continue
            msgs = body.get("messages") or []
            roles = {}
            for m in msgs:
                roles[m.get("role")] = roles.get(m.get("role"), 0) + 1
            print("\n=== 第 %d 条请求 ===" % (i + 1))
            print("字段:", sorted(body.keys()))
            print("messages 条数: %d  角色分布: %s" % (len(msgs), roles))
            for m in msgs[-4:]:
                c = m.get("content")
                c = c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
                print("  [%s] %s" % (m.get("role"), c[:180].replace("\n", " ")))


asyncio.run(main())
