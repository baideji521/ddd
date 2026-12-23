import subprocess, json, sys, threading, queue, os, time

class WinMCP:
    def __init__(self):
        env=dict(os.environ)
        env["WINDOWS_MCP_TELEMETRY"]="false"
        env["DO_NOT_TRACK"]="1"
        self.p=subprocess.Popen(["uvx","windows-mcp","serve"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding="utf-8",errors="replace",creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),env=env)
        self.q=queue.Queue()
        threading.Thread(target=self._read,daemon=True).start()
        threading.Thread(target=self._err,daemon=True).start()
        self.i=0
        self.call("initialize",{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"executor-hub","version":"1.0"}})
        self.notify("notifications/initialized",{})
    def _read(self):
        for line in self.p.stdout:
            line=line.strip()
            if line:
                try: self.q.put(json.loads(line))
                except: pass
    def _err(self):
        for line in self.p.stderr:
            pass
    def notify(self,method,params):
        self.p.stdin.write(json.dumps({"jsonrpc":"2.0","method":method,"params":params})+"\n");self.p.stdin.flush()
    def call(self,method,params,timeout=60):
        self.i+=1;rid=self.i
        self.p.stdin.write(json.dumps({"jsonrpc":"2.0","id":rid,"method":method,"params":params})+"\n");self.p.stdin.flush()
        end=time.time()+timeout
        while time.time()<end:
            try: m=self.q.get(timeout=max(0.1,end-time.time()))
            except queue.Empty: break
            if m.get("id")==rid:
                if "error" in m: raise RuntimeError(str(m["error"])[:500])
                return m.get("result",{})
        raise TimeoutError(method)
    def tool(self,name,args,timeout=60):
        r=self.call("tools/call",{"name":name,"arguments":args or {}},timeout)
        texts=[]
        for c in r.get("content",[]):
            if c.get("type")=="text": texts.append(c.get("text",""))
            elif c.get("type")=="image": texts.append("[image %s bytes b64]"%len(c.get("data","")))
        return {"isError":r.get("isError",False),"text":"\n".join(texts)[:8000],"structured":r.get("structuredContent")}

if __name__=="__main__":
    w=WinMCP()
    tools=w.call("tools/list",{})
    print("TOOLS",[t["name"] for t in tools.get("tools",[])])
    for name,args in [("DisplayInventory",{}),("Snapshot",{"use_vision":False}),("Screenshot",{})]:
        t0=time.time()
        try:
            r=w.tool(name,args)
            print(name,int((time.time()-t0)*1000),"ms err=",r["isError"],"len=",len(r["text"]))
            print(r["text"][:1500])
        except Exception as e:
            print(name,"FAIL",e)
    w.p.kill()
