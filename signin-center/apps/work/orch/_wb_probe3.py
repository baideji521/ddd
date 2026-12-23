import asyncio, json, sys, urllib.request, websockets
for s in (sys.stdout, sys.stderr):
    try: s.reconfigure(encoding="utf-8", errors="replace")
    except Exception: pass
nodes = json.load(urllib.request.urlopen("http://127.0.0.1:9334/json/list", timeout=5))
EXPR = r"""
(function(){
  var out = {};
  try { out.processType = process.type; } catch(e) { out.processType = 'err'; }
  try {
    var mods = Object.keys(require.cache).filter(function(p){
      return /undici|node-fetch|axios|got|http2|\/net\.js|electron[\\\/]/.test(p);
    }).slice(0,40);
    out.mods = mods;
  } catch(e) { out.mods = String(e); }
  try { var net = require('electron').net; out.hasElectronNet = !!net; } catch(e) { out.hasElectronNet = String(e).slice(0,80); }
  try { out.hasUndici = !!require('undici'); } catch(e) { out.hasUndici = false; }
  try { out.hasHttp2 = !!require('http2'); } catch(e) { out.hasHttp2 = false; }
  try { out.fetchType = typeof globalThis.fetch; } catch(e) {}
  return JSON.stringify(out);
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
        print((r.get("result",{}).get("result") or {}).get("value"))
asyncio.run(main())
