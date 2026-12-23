import subprocess, pathlib
key = str(pathlib.Path.home() / '.ssh' / 'netgui_tunnel_ed25519')
remote = r'''
cp /etc/nginx/conf.d/alone.conf /etc/nginx/conf.d/alone.conf.bak-muse-20261221
python3 << 'PYEOF'
import pathlib
p = pathlib.Path('/etc/nginx/conf.d/alone.conf'); s = p.read_text()
loc = '\tlocation /muse-relay { proxy_pass http://127.0.0.1:8443; proxy_http_version 1.1; proxy_set_header Upgrade $http_upgrade; proxy_set_header Connection "upgrade"; proxy_read_timeout 3600s; }\n'
if '/muse-relay' not in s:
    s = s.replace('location / {', loc + '\tlocation / {')
    p.write_text(s)
print('patched', '/muse-relay' in p.read_text())
PYEOF
nginx -t && systemctl reload nginx && echo RELOAD_OK
ss -tln | grep -E ':443|:8443'
'''
r = subprocess.run(['ssh','-i',key,'-o','BatchMode=yes','root@<REDACTED-TUNNEL>',remote],capture_output=True,text=True,timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
print(r.returncode); print(r.stdout[:2000]); print(r.stderr[:1000])
