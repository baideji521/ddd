# -*- coding: utf-8 -*-
"""抓 WorkBuddy 主进程发出的 /v2/chat/completions，落盘到 _cap.jsonl。
区别于前两版：1) 挂钩和执行分开做（主进程 inspector 会话活不久）；
2) 抓到的请求直接写文件，不依赖会话保活。"""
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

PATCH = r"""
(function(){
  var req = (typeof require === 'function') ? require
          : (process.mainModule && process.mainModule.require)
          ? process.mainModule.require.bind(process.mainModule) : null;
  if (!req) return 'no require';
  var fs = req('fs');
  globalThis.__capCount = globalThis.__capCount || 0;
  if (globalThis.__capHooked) return 'already hooked, count=' + globalThis.__capCount;
  globalThis.__capHooked = true;
  var done = [];
  function save(url, body, via){
    try {
      if (String(url).indexOf('chat/completions') < 0) return;
      fs.appendFileSync(CFGPATH, JSON.stringify({url:String(url),via:via,len:body.length,body:body}) + '\n');
      globalThis.__capCount++;
    } catch(e) {}
  }
  function wrap(mod, name, mkUrl){
    try {
      if (!mod || typeof mod.request !== 'function' || mod.__capW) return;
      var orig = mod.request;
      mod.request = function(opts, cb){
        var url = '';
        try { url = mkUrl(opts); } catch(e) {}
        var body = '';
        var r = orig.apply(mod, arguments);
        if (r && typeof r.write === 'function') {
          var w = r.write, e = r.end;
          r.write = function(c){ try { if (c) body += c.toString('utf8'); } catch(x){} return w.apply(r, arguments); };
          r.end = function(c){ try { if (c) body += c.toString('utf8'); } catch(x){}
            save(url, body, name); return e.apply(r, arguments); };
        }
        return r;
      };
      mod.__capW = true;
      done.push(name);
    } catch(e) { done.push(name + ':' + e.message); }
  }
  var hp = function(o){
    var h = (typeof o === 'string') ? o : ((o.hostname || o.host || '') + (o.path || ''));
    return 'https://' + h;
  };
  wrap(req('https'), 'https', hp);
  wrap(req('http'), 'http', hp);
  try {
    var enet = req('electron').net;
    if (enet && enet.request && !enet.__capW) {
      var o2 = enet.request;
      enet.request = function(opts){
        var url = '';
        try { url = (typeof opts === 'string') ? opts : ((opts.method || 'GET') + ' ' + (opts.url || '')); } catch(e) {}
        var r = o2.apply(enet, arguments);
        try {
          if (r && typeof r.write === 'function') {
            var w2 = r.write, e2 = r.end, b2 = '';
            r.write = function(c){ try { if (c) b2 += c.toString('utf8'); } catch(x){} return w2.apply(r, arguments); };
            r.end = function(c){ try { if (c) b2 += c.toString('utf8'); } catch(x){}
              save(url, b2, 'electron.net'); return e2.apply(r, arguments); };
          }
        } catch(e) {}
        return r;
      };
      enet.__capW = true;
      done.push('electron.net');
    }
  } catch(e) { done.push('electron.net:' + e.message); }
  return 'hooked [' + done.join(', ') + '] file=' + CFGPATH;
})()
""".replace("CFGPATH", json.dumps(CAPFILE))

READ = "String(globalThis.__capCount || 0)"


async def call(ws, holder, method, **params):
    holder[0] += 1
    i = holder[0]
    await ws.send(json.dumps({"id": i, "method": method, "params": params}))
    while True:
        m = json.loads(await ws.recv())
        if m.get("id") == i:
            return m


async def eval_node(expr, cli=True):
    node = [t for t in json.load(urllib.request.urlopen(
        "http://127.0.0.1:9334/json/list", timeout=5)) if t.get("type") == "node"][0]
    async with websockets.connect(node["webSocketDebuggerUrl"], max_size=None) as ws:
        h = [0]
        await call(ws, h, "Runtime.enable")
        r = await call(ws, h, "Runtime.evaluate", expression=expr, returnByValue=True,
                       includeCommandLineAPI=cli)
        o = r.get("result", {}).get("result") or {}
        if "value" not in o and r.get("result", {}).get("exceptionDetails"):
            return "EXC:" + json.dumps(r["result"]["exceptionDetails"])[:300]
        return o.get("value")


async def send(ws, h, text):
    box = await (async_js(ws, h, """
(() => { const e=document.querySelector('[contenteditable="true"]');
  if(!e) return null; const r=e.getBoundingClientRect();
  return JSON.stringify({x:r.x+r.width/2, y:r.y+r.height/2}); })()"""))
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


async def async_js(ws, h, expr):
    r = await call(ws, h, "Runtime.evaluate", expression=expr, returnByValue=True,
                   awaitPromise=True)
    return (r.get("result", {}).get("result") or {}).get("value")


async def page_phase():
    pages = json.load(urllib.request.urlopen("http://127.0.0.1:9333/json/list", timeout=5))
    page = [t for t in pages if t.get("type") == "page"][0]
    async with websockets.connect(page["webSocketDebuggerUrl"], max_size=None) as pws:
        ph = [0]
        await call(pws, ph, "Runtime.enable")
        await async_js(pws, ph, "(() => { const b=[...document.querySelectorAll('button')]"
                                 ".find(e=>(e.innerText||'').includes('新建任务')); if(b) b.click(); return !!b; })()")
        await asyncio.sleep(2.0)
        print("发第 1 条…")
        await send(pws, ph, "记住暗号：蓝色-77。只回复 OK。")
        await asyncio.sleep(24)
        print("发第 2 条…")
        await send(pws, ph, "刚才的暗号是什么？只回答暗号本身。")
        await asyncio.sleep(30)


async def main():
    open(CAPFILE, "w", encoding="utf-8").close()
    print("挂钩:", await eval_node(PATCH))
    await page_phase()
    print("累计抓到:", await eval_node(READ))

    rows = []
    with open(CAPFILE, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    print("\n抓到 %d 条 chat/completions" % len(rows))
    for i, c in enumerate(rows):
        print("  第%d条 %d 字节 via=%s" % (i + 1, c["len"], c["via"]))
        try:
            body = json.loads(c["body"])
        except Exception:
            print("    body 非 JSON：", c["body"][:160])
            continue
        msgs = body.get("messages") or []
        roles = {}
        for m in msgs:
            roles[m.get("role")] = roles.get(m.get("role"), 0) + 1
        print("    字段:", sorted(body.keys()))
        print("    messages %d 条 %s 总字符 %d" % (
            len(msgs), roles, sum(len(str(m.get("content") or "")) for m in msgs)))
        for m in msgs[-3:]:
            c2 = m.get("content")
            c2 = c2 if isinstance(c2, str) else json.dumps(c2, ensure_ascii=False)
            print("      [%s] %s" % (m.get("role"), c2[:150].replace("\n", " ")))


asyncio.run(main())
