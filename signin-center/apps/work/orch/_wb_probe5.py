import asyncio, json, sys, urllib.request, websockets
for s in (sys.stdout, sys.stderr):
    try: s.reconfigure(encoding="utf-8", errors="replace")
    except Exception: pass
pages = json.load(urllib.request.urlopen("http://127.0.0.1:9333/json/list", timeout=5))
async def main():
    page=[t for t in pages if t.get("type")=="page"][0]
    async with websockets.connect(page["webSocketDebuggerUrl"], max_size=None) as ws:
        i=[0]
        async def call(m,**p):
            i[0]+=1; n=i[0]
            await ws.send(json.dumps({"id":n,"method":m,"params":p}))
            while True:
                r=json.loads(await ws.recv())
                if r.get("id")==n: return r
        await call("Runtime.enable")
        r=await call("Runtime.evaluate", expression="document.body.innerText.slice(-1200)", returnByValue=True)
        print((r.get("result",{}).get("result") or {}).get("value"))
asyncio.run(main())
