import subprocess, json, base64, hashlib, os, sys, time
SRC=r'C:\Users\ADMINI~1\AppData\Local\Temp\desktop-shot-20261222150119.jpg'
OUT=sys.argv[1]
def relay(code):
    cmd={'id':'pull-'+str(int(time.time()*1000)),'kind':'python','code':code,'target':'建总','_timeoutMs':60000}
    p=subprocess.run(['node',r'D:\签到中心\local-agent\relay_client.mjs'],input=json.dumps(cmd).encode(),capture_output=True,timeout=70, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    lines=[l for l in p.stdout.decode().strip().splitlines() if l.strip()]
    return json.loads(lines[-1])
r=relay(f"import os,hashlib;p=r'{SRC}';d=open(p,'rb').read();print(len(d));print(hashlib.md5(d).hexdigest())")
lines=r['stdout'].strip().splitlines(); size=int(lines[0]); md5=lines[1].strip()
data=b''
for off in range(0,size,4500):
    r=relay(f"import base64;p=r'{SRC}';d=open(p,'rb').read()[{off}:{off+4500}];print(base64.b64encode(d).decode())")
    data+=base64.b64decode(r['stdout'].strip())
assert len(data)==size and hashlib.md5(data).hexdigest()==md5, (len(data),size)
os.makedirs(os.path.dirname(OUT),exist_ok=True)
assert not os.path.exists(OUT), 'exists'
open(OUT,'wb').write(data)
print(json.dumps({'out':OUT,'bytes':len(data),'md5':md5}))
