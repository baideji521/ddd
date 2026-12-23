import subprocess, pathlib
key = str(pathlib.Path.home() / '.ssh' / 'netgui_tunnel_ed25519')
remote = r'''
python3 << 'PYEOF'
import pathlib
p = pathlib.Path('/etc/nginx/conf.d/alone.conf'); s = p.read_text()
s = s.replace('server_name www.<REDACTED-TUNNEL>;', 'server_name www.<REDACTED-TUNNEL> <REDACTED-TUNNEL>;')
p.write_text(s); print('bare added', s.count('<REDACTED-TUNNEL>;'))
PYEOF
nginx -t && systemctl reload nginx && echo RELOAD_OK
'''
r = subprocess.run(['ssh','-i',key,'-o','BatchMode=yes','root@<REDACTED-TUNNEL>',remote],capture_output=True,text=True,timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
print(r.returncode); print(r.stdout[:1000]); print(r.stderr[:500])
