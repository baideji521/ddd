# -*- coding: utf-8 -*-
"""在 WorkBuddy 主进程里挂钩 https/fetch，拦 /v2/chat/completions 的请求体。"""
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

PATCH = r"""
(function(){
  if (globalThis.__wbcap) return 'already patched (' + globalThis.__wbcap.length + ')';
  globalThis.__wbcap = [];
  let mod = null;
  try { mod = process.mainModule && process.mainModule.require ? process.mainModule.require('https') : null; } catch(e) {}
  if (!mod) { try { mod = require('https'); } catch(e) {} }
  if (!mod) return 'no https module';
  const orig = mod.request;
  mod.request = function(opts){
    let url = '';
    try {
      url = typeof opts === 'string' ? opts
          : ((opts.protocol || 'https:') + '//' + (opts.hostname || opts.host || '') + (opts.path || ''));
    } catch(e) {}
    let body = '';
    const r = orig.apply(mod, arguments);
    const w = r.write, e = r.end;
    r.write = function(chunk){ try { if (chunk) body += chunk.toString('utf8'); } catch(x){} return w.apply(r, arguments); };
    r.end = function(chunk){
      try { if (chunk) body += chunk.toString('utf8'); } catch(x){}
      try {
        if (url.indexOf('chat/completions') >= 0) {
          globalThis.__wbcap.push({url: url, len: body.length, body: body.slice(0, 400000), via: 'https'});
        }
      } catch(x) {}
      return e.apply(r, arguments);
    };
    return r;
  };
  const of = globalThis.fetch;
  if (of) {
    globalThis.fetch = function(input, init){
      try {
        const u = typeof input === 'string' ? input : ((input && input.url) || '');
        if (u.indexOf('chat/completions') >= 0) {
          let b = init && init.body;
          if (b && typeof b !== 'string') b = JSON.stringify(b);
          globalThis.__wbcap.push({url: u, len: b ? b.length : 0,
                                   body: (b || '').slice(0, 400000), via: 'fetch'});
        }
      } catch(x) {}
      return of.apply(this, arguments);
    };
  }
  return 'patched https.request + fetch';
})()
"""

READ = "JSON.stringify((globalThis.__wbcap||[]).map(c => ({url:c.url, len:c.len, via:c.via})))"
DUMP = "JSON.stringify((globalThis.__wbcap||[])[%d])"


async def wb_call(ws, holder, method, **params):
    holder[0] += 1
    i = holder[0]
    await ws.send(json.dumps({"id": i, "method": method, "params": params}))
    while True:
        m = json.loads(await ws.recv())
        if m.get("id") == i:
            return m


async def main():
    targets = json.load(urllib.request.urlopen("http://127.0.0.1:9334/json/list", timeout=5))
    node = [t for t in targets if t.get("type") == "node"][0]
    async with websockets.connect(node["webSocketDebuggerUrl"], max_size=None) as ws:
        h = [0]
        await wb_call(ws, h, "Runtime.enable")
        r = await wb_call(ws, h, "Runtime.evaluate", expression=PATCH,
                          returnByValue=True, includeCommandLineAPI=True)
        print("挂钩结果:", (r.get("result", {}).get("result") or {}).get("value"))
        r = await wb_call(ws, h, "Runtime.evaluate", expression=READ, returnByValue=True)
        print("当前已抓到:", (r.get("result", {}).get("result") or {}).get("value"))


asyncio.run(main())
