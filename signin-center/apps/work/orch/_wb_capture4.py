# -*- coding: utf-8 -*-
"""第三版抓包：钩 net.Socket.prototype.write（TLS 明文在加密前经过这里），
按 Content-Length 拼出完整请求体，落盘 _cap.jsonl。"""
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

CAPFILE = r"D:\WorkBuddyOrch\_cap.jsonl"

TEMPLATE = r"""
(function(){
  var req = (typeof require === 'function') ? require
          : (process.mainModule && process.mainModule.require)
          ? process.mainModule.require.bind(process.mainModule) : null;
  if (!req) return 'no require';
  var fs = req('fs');
  if (globalThis.__sockHooked) return 'already, hits=' + (globalThis.__hits || 0);
  var net = req('net');
  var proto = net.Socket.prototype;
  var origWrite = proto.write;
  globalThis.__hits = 0;
  globalThis.__pending = new WeakMap();
  proto.write = function(chunk, enc, cb){
    try {
      if (chunk) {
        var s = (typeof chunk === 'string') ? chunk : chunk.toString('latin1');
        var st = globalThis.__pending.get(this);
        if (!st && s.indexOf('chat/completions') >= 0 && /^(POST|GET|PUT)/.test(s)) {
          st = {buf: '', want: -1};
          globalThis.__pending.set(this, st);
        }
        if (st) {
          st.buf += s;
          if (st.want < 0) {
            var i = st.buf.indexOf('\r\n\r\n');
            if (i >= 0) {
              var head = st.buf.slice(0, i);
              var m = /content-length:\s*(\d+)/i.exec(head);
              st.want = i + 4 + (m ? parseInt(m[1], 10) : 0);
              if (!m) st.want = i + 4;
            }
          }
          if (st.want >= 0 && st.buf.length >= st.want) {
            var raw = st.buf.slice(0, st.want);
            var cut = raw.indexOf('\r\n\r\n');
            var header = raw.slice(0, cut);
            var body = raw.slice(cut + 4);
            var line = header.split('\r\n')[0];
            try {
              fs.appendFileSync(CFGPATH, JSON.stringify({
                url: line, len: body.length, body: body
              }) + '\n');
              globalThis.__hits++;
            } catch(e) {}
            globalThis.__pending.delete(this);
          }
        }
      }
    } catch(e) {}
    return origWrite.apply(this, arguments);
  };
  globalThis.__sockHooked = true;
  return 'socket hooked';
})()
""".replace("CFGPATH", json.dumps(CAPFILE))

PAGE_HOOK = r"""
(function(){
  if (window.__pageCap) return 'already';
  window.__pageCap = [];
  var of = window.fetch;
  if (of) window.fetch = function(input, init){
    try {
      var u = typeof input === 'string' ? input : (input && input.url);
      if (u && u.indexOf('chat/completions') >= 0) {
        var b = init && init.body;
        window.__pageCap.push({url: u, len: b ? b.length : 0, body: String(b||'')});
      }
    } catch(e){}
    return of.apply(this, arguments);
  };
  var os = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function(b){
    try {
      if (b && String(b).indexOf('chat/completions') >= 0) {
        window.__pageCap.push({url: this.__url || 'xhr', len: String(b).length, body: String(b)});
      }
    } catch(e){}
    return os.apply(this, arguments);
  };
  var oo = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function(m, u){ this.__url = u; return oo.apply(this, arguments); };
  return 'page hooked';
})()
"""


async def call(ws, holder, method, **params):
    holder[0] += 1
    i = holder[0]
    await ws.send(json.dumps({"id": i, "method": method, "params": params}))
    while True:
        m = json.loads(await ws.recv())
        if m.get("id") == i:
            return m


async def eval_node(expr):
    node = [t for t in json.load(urllib.request.urlopen(
        "http://127.0.0.1:9334/json/list", timeout=5)) if t.get("type") == "node"][0]
    async with websockets.connect(node["webSocketDebuggerUrl"], max_size=None) as ws:
        h = [0]
        await call(ws, h, "Runtime.enable")
        r = await call(ws, h, "Runtime.evaluate", expression=expr, returnByValue=True,
                       includeCommandLineAPI=True)
        res = r.get("result", {})
        if res.get("exceptionDetails"):
            return "EXC:" + json.dumps(res["exceptionDetails"])[:400]
        return (res.get("result") or {}).get("value")


async def page_eval(expr):
    pages = json.load(urllib.request.urlopen("http://127.0.0.1:9333/json/list", timeout=5))
    page = [t for t in pages if t.get("type") == "page"][0]
    async with websockets.connect(page["webSocketDebuggerUrl"], max_size=None) as ws:
        h = [0]
        await call(ws, h, "Runtime.enable")
        r = await call(ws, h, "Runtime.evaluate", expression=expr, returnByValue=True,
                       awaitPromise=True)
        return (r.get("result", {}).get("result") or {}).get("value")


async def send(text):
    pages = json.load(urllib.request.urlopen("http://127.0.0.1:9333/json/list", timeout=5))
    page = [t for t in pages if t.get("type") == "page"][0]
    async with websockets.connect(page["webSocketDebuggerUrl"], max_size=None) as ws:
        h = [0]
        await call(ws, h, "Runtime.enable")

        async def js(expr):
            r = await call(ws, h, "Runtime.evaluate", expression=expr, returnByValue=True,
                           awaitPromise=True)
            return (r.get("result", {}).get("result") or {}).get("value")

        box = await js("""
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
    open(CAPFILE, "w", encoding="utf-8").close()
    print("主进程:", await eval_node(TEMPLATE))
    print("渲染进程:", await page_eval(PAGE_HOOK))

    await page_eval("(() => { const b=[...document.querySelectorAll('button')]"
                    ".find(e=>(e.innerText||'').includes('新建任务')); if(b) b.click(); return !!b; })()")
    await asyncio.sleep(2.0)
    print("发第 1 条…")
    await send("记住暗号：橙色-31。只回复 OK。")
    await asyncio.sleep(24)
    print("发第 2 条…")
    await send("刚才的暗号是什么？只回答暗号本身。")
    await asyncio.sleep(30)

    print("主进程命中:", await eval_node("String(globalThis.__hits||0)"))
    pc = await page_eval("JSON.stringify((window.__pageCap||[]).map(c=>({url:c.url,len:c.len})))")
    print("渲染进程命中:", pc)

    rows = []
    with open(CAPFILE, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    print("\n抓到 %d 条 chat/completions" % len(rows))
    for i, c in enumerate(rows):
        print("  第%d条 %s  body %d 字节" % (i + 1, c["url"], c["len"]))
        try:
            body = json.loads(c["body"])
        except Exception:
            print("    body 前缀:", c["body"][:200])
            continue
        msgs = body.get("messages") or []
        roles = {}
        for m in msgs:
            roles[m.get("role")] = roles.get(m.get("role"), 0) + 1
        print("    字段:", sorted(body.keys()))
        print("    messages %d 条 %s 总字符 %d" % (
            len(msgs), roles, sum(len(str(m.get("content") or "")) for m in msgs)))
        for m in msgs[:2] + msgs[-2:]:
            c2 = m.get("content")
            c2 = c2 if isinstance(c2, str) else json.dumps(c2, ensure_ascii=False)
            print("      [%s] %s" % (m.get("role"), c2[:120].replace("\n", " ")))


asyncio.run(main())
