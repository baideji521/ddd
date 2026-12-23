import subprocess, secrets, json, os, base64
base=r'D:\签到中心\abh-remote-20261221'
os.makedirs(base+r'\controller',exist_ok=True); os.makedirs(base+r'\agent',exist_ok=True)
cfgp=base+r'\secrets-local.json'
if os.path.exists(cfgp):
    s=json.load(open(cfgp))
else:
    s={'pair':secrets.token_hex(32),'admin':secrets.token_hex(32)}
    json.dump(s,open(cfgp,'w'))
url='wss://liweichun.<REDACTED-TUNNEL>:8443/abh-relay'
json.dump({'relayUrl':url,'adminToken':s['admin']},open(base+r'\controller\config.json','w'))
json.dump({'relayUrl':url,'pairCode':s['pair'],'name':'对方Chrome'},open(base+r'\agent\config.json','w'))
relay_b64=open(r'D:\签到中心\abh-remote-20261221\relay.js.b64').read().strip()
bash=f'''set -e
ts=$(date +%Y%m%d%H%M%S); mkdir -p /root/abh-backup-$ts; cp -a /etc/nginx /root/abh-backup-$ts/; cp -a /root/.acme.sh/liweichun.<REDACTED-TUNNEL>_ecc/liweichun.<REDACTED-TUNNEL>.conf /root/abh-backup-$ts/ 2>/dev/null || true; ufw status verbose > /root/abh-backup-$ts/ufw.txt; echo backup=/root/abh-backup-$ts
if ! command -v node >/dev/null || [ "$(node -v | cut -d. -f1 | tr -d v)" -lt 18 ]; then curl -fsSL https://deb.nodesource.com/setup_20.x | bash - >/tmp/nodesource.log 2>&1; DEBIAN_FRONTEND=noninteractive apt-get install -y nodejs >/tmp/nodeinstall.log 2>&1; fi
node -v; npm -v
mkdir -p /opt/abh-relay
echo '{relay_b64}' | base64 -d > /opt/abh-relay/relay.js
cat > /opt/abh-relay/package.json <<'JSON'
{{"name":"abh-remote-relay","private":true,"type":"module","dependencies":{{"ws":"^8.18.0"}}}}
JSON
cd /opt/abh-relay && npm install --omit=dev --no-audit --no-fund >/tmp/abh-npm.log 2>&1; tail -2 /tmp/abh-npm.log
umask 077; cat > /etc/abh-relay.env <<EOF
RELAY_PORT=18765
PAIR_CODE={s['pair']}
ADMIN_TOKEN={s['admin']}
EOF
chmod 600 /etc/abh-relay.env
cat > /etc/systemd/system/abh-relay.service <<'UNIT'
[Unit]
Description=AI helper remote relay
After=network.target
[Service]
EnvironmentFile=/etc/abh-relay.env
WorkingDirectory=/opt/abh-relay
ExecStart=/usr/bin/node /opt/abh-relay/relay.js
Restart=always
RestartSec=3
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload; systemctl enable --now abh-relay; sleep 2; systemctl is-active abh-relay; ss -tlnp | grep 18765
cat > /etc/nginx/sites-available/abh-relay8443.conf <<'NGINX'
server {{
    listen 8443 ssl;
    server_name liweichun.<REDACTED-TUNNEL>;
    ssl_certificate /usr/local/etc/xray/cert/fullchain.pem;
    ssl_certificate_key /usr/local/etc/xray/cert/privkey.pem;
    location /abh-relay {{
        proxy_pass http://127.0.0.1:18765;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
        proxy_buffering off;
    }}
    location / {{ return 404; }}
}}
NGINX
ln -sf /etc/nginx/sites-available/abh-relay8443.conf /etc/nginx/sites-enabled/abh-relay8443.conf
nginx -t
systemctl reload nginx
ufw allow 8443/tcp comment 'abh-relay wss'
ufw status | grep 8443
# acme reloadcmd add nginx reload (keep xray restart)
python3 - <<'PY'
import base64,re
p='/root/.acme.sh/liweichun.<REDACTED-TUNNEL>_ecc/liweichun.<REDACTED-TUNNEL>.conf'
t=open(p).read()
cmd="systemctl restart xray 2>/dev/null || true; systemctl reload nginx 2>/dev/null || true"
enc=base64.b64encode(cmd.encode()).decode()
t2=re.sub(r"Le_ReloadCmd='[^']*'", f"Le_ReloadCmd='__ACME_BASE64__START_{enc}__ACME_BASE64__END_'", t)
open(p,'w').write(t2); print('acme reloadcmd updated', t!=t2)
PY
sleep 1; ss -tlnp | grep -E ':(443|8443|18765) '; systemctl is-active xray nginx abh-relay; curl -sk -o /dev/null -w '8443 https code %{{http_code}}\\n' https://liweichun.<REDACTED-TUNNEL>:8443/ || true
echo DEPLOY_OK
'''
cmd=['ssh','-i',r'C:\Users\Administrator\.ssh\liweichun_ed25519','-o','BatchMode=yes','-o','StrictHostKeyChecking=accept-new','root@169.239.128.14','bash -s']
r=subprocess.run(cmd,input=bash,capture_output=True,text=True,timeout=280, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
print(r.stdout[-4000:]); print(r.stderr[-2000:]); print('rc',r.returncode)
