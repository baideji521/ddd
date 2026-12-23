import subprocess, os, glob, socket
keys=[p for p in glob.glob(os.path.expanduser('~/.ssh/*')) if 'liweichun' in os.path.basename(p) and not p.endswith('.pub')]
print('ssh_keys', [os.path.basename(k) for k in keys])
for p in [17601,17602,18765,18766]:
    s=socket.socket(); s.settimeout(1)
    print('local', p, s.connect_ex(('127.0.0.1',p))==0); s.close()
remote = "echo HOST $(hostname); ss -tlnp | grep -E ':(443|8443|18765|80) ' || true; systemctl is-active xray nginx abh-relay 2>&1; node -v 2>&1; ls -la /opt/abh-relay 2>&1; ls -l /etc/abh-relay.env /etc/systemd/system/abh-relay.service /etc/nginx/sites-enabled/abh-relay8443.conf 2>&1; ufw status 2>&1 | head -30; nginx -T 2>/dev/null | grep -E 'listen|server_name' | head -20"
if keys:
    r=subprocess.run(['ssh','-i',keys[0],'-o','BatchMode=yes','-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=15','root@169.239.128.14',remote],capture_output=True,text=True,timeout=90, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    print(r.stdout); print('ERR', r.stderr[-1000:]); print('rc', r.returncode)
