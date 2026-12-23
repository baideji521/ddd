import asyncio, json, sys, urllib.request, websockets
for s in (sys.stdout, sys.stderr):
    try: s.reconfigure(encoding="utf-8", errors="replace")
    except Exception: pass
nodes = json.load(urllib.request.urlopen("http://127.0.0.1:9334/json/list", timeout=5))
EXPR = r"""
(function(){
  var out = {};
  try {
    var a = require('D:\\WorkBuddy\\versions\\5.12.3\\resources\\app.asar\\main\\axios.js');
    out.keys = Object.keys(a).slice(0,20);
    out.typeOf = typeof a;
    try {
      var inst = a.default || a;
      out.isFn = typeof inst;
      out.instanceKeys = Object.keys(inst).slice(0,25);
      out.defaults = inst.defaults ? Object.keys(inst.defaults).slice(0,25) : null;
      out.baseURL = inst.defaults && inst.defaults.baseURL;
      out.adapter = inst.defaults && inst.defaults.adapter ? (inst.defaults.adapter.name || typeof inst.defaults.adapter) : null;
    } catch(e) { out.instErr = String(e).slice(0,120); }
  } catch(e) { out.err = String(e).slice(0,200); }
  return JSON.stringify(out, null, 1);
})()
"""
async def main():
    node=[t for t in nodes if t.get("type")=="node"][0]
    async with websockets.connect(node["webSocketDebuggerUrl"], max_size=None) as ws:
        i=[0]
        async def call(m,**p):
            i[0]+=1; n=i[0]
            await ws.send(json.dumps({"id":n,"method":m,"params":p}))
            while True:
                r=json.loads(await ws.recv())
                if r.get("id")==n: return r
        await call("Runtime.enable")
        r=await call("Runtime.evaluate", expression=EXPR, returnByValue=True, includeCommandLineAPI=True)
        o = r.get("result",{}).get("result") or {}
        print(o.get("value") or o)
asyncio.run(main())
