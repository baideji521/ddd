
from winmcp_client import WinMCP
import json
w=WinMCP()
tools=w.call("tools/list",{})["tools"]
for t in tools:
    if t["name"] in ("Snapshot","Click","Type","App","Screenshot","WaitFor"):
        print(t["name"], json.dumps(t.get("inputSchema",{}))[:1100])
w.p.kill()
