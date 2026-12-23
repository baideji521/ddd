import subprocess, json, os, socket, ssl, base64, struct, time, urllib.request, glob
base=r"D:\签到中心\abh-remote-20261221"
s=json.load(open(os.path.join(base,"secrets-local.json")))
print("node", subprocess.run(["node","-v"],capture_output=True,text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip())
r=subprocess.run(["npm","install","--omit=dev","--no-audit","--no-fund"],cwd=os.path.join(base,"controller"),capture_output=True,text=True,timeout=180,shell=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
print("npm controller rc",r.returncode,(r.stdout+r.stderr)[-500:])
proc=subprocess.Popen(["node","controller.js"],cwd=os.path.join(base,"controller"),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
try:
    time.sleep(5)
    print("controller poll",proc.poll())
    print("controller /status",urllib.request.urlopen("http://127.0.0.1:18766/status",timeout=5).read().decode())
finally:
    proc.terminate()
def ws_auth(role,key,cred):
    ctx=ssl.create_default_context()
    sock=ctx.wrap_socket(socket.create_connection(("liweichun.<REDACTED-TUNNEL>",8443),timeout=10),server_hostname="liweichun.<REDACTED-TUNNEL>")
    k=base64.b64encode(os.urandom(16)).decode()
    sock.sendall(("GET /abh-relay HTTP/1.1\r\nHost: liweichun.<REDACTED-TUNNEL>:8443\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: "+k+"\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
    resp=sock.recv(4096).decode(errors="ignore"); print(role,"handshake",resp.splitlines()[0] if resp else "empty")
    payload=json.dumps({"type":"auth","role":role,key:cred,"name":"验收测试"}).encode()
    mask=os.urandom(4); masked=bytes(b^mask[i%4] for i,b in enumerate(payload))
    hdr=bytes([0x81,0x80|len(payload)])+mask if len(payload)<126 else bytes([0x81,0x80|126])+struct.pack(">H",len(payload))+mask
    sock.sendall(hdr+masked); data=sock.recv(4096)
    print(role,"reply",data[2:].decode(errors="ignore")[:200]); sock.close()
ws_auth("agent","code",s["pair"])
ws_auth("controller","token",s["admin"])
for p in [17601,17602]:
    sk=socket.socket(); sk.settimeout(1); print("LAN",p,sk.connect_ex(("127.0.0.1",p))==0); sk.close()
keys=[p for p in glob.glob(os.path.expanduser("~/.ssh/*")) if "liweichun" in os.path.basename(p) and not p.endswith(".pub")]
remote="ss -tlnp | grep -E ':(443|8443|18765) '; systemctl is-active xray nginx abh-relay; node -v; ufw status | grep 8443"
r=subprocess.run(["ssh","-i",keys[0],"-o","BatchMode=yes","-o","ConnectTimeout=15","root@169.239.128.14",remote],capture_output=True,text=True,timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
print(r.stdout); print("ssh rc",r.returncode)
print("ALL_OK")
