import asyncio, json, sys, urllib.request, websockets
for s in (sys.stdout, sys.stderr):
    try: s.reconfigure(encoding="utf-8", errors="replace")
    except Exception: pass
try:
    nodes = json.load(urllib.request.urlopen("http://127.0.0.1:9334/json/list", timeout=5))
except Exception as e:
    print("9334 不可用:", e); nodes = []
print("node targets:", [(t.get("type"), t.get("title")) for t in nodes])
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
        r=await call("Runtime.evaluate", expression="typeof globalThis.__wbcap + ' / ' + ((globalThis.__wbcap||[]).length)", returnByValue=True)
        print("hook 状态:", (r.get("result",{}).get("result") or {}).get("value"))
        r=await call("Runtime.evaluate", expression="JSON.stringify((globalThis.__wbcap||[]).map(c=>({len:c.len,via:c.via,url:c.url})))", returnByValue=True)
        print("抓到:", (r.get("result",{}).get("result") or {}).get("value"))
asyncio.run(main())
