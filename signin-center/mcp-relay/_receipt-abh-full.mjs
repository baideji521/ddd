import { completeTask } from './ai-tools.js';
const r = completeTask('abh-scheme-full-20261221-1344', true, {
  summary: 'Ha 方案已落地并验收通过：服务器 169.239.128.14（liweichun.<REDACTED-TUNNEL>，尼日利亚方向）远程版 8443 wss + 18765 relay 全部在线；局域网原版 D:\\ai-browser-helper 未动；对方包已预填 PAIR_CODE、不含 ADMIN_TOKEN。注：服务器主体部署由 Muse 在 07:57 SAST 完成，我（1号）接手后做了完整只读复核 + 补上缺失的证书续期 nginx reload 钩子 + 跑通端到端验收。',
  server: '169.239.128.14 / liweichun.<REDACTED-TUNNEL>，Ubuntu 22.04，Node v20.20.2（NodeSource 装），SSH 密钥 C:\\Users\\Administrator\\.ssh\\liweichun_ed25519（不回明文）。',
  what_is_running: 'systemctl is-active xray nginx abh-relay 三个全部 active。ss 监听：*:443 = xray(pid 28208, NRestarts=0, ActiveEnterTimestamp 2026-12-16 09:37:42，从头没重启过)；0.0.0.0:8443 = nginx；127.0.0.1:18765 = node /opt/abh-relay/relay.js(pid 56272)。',
  nginx_8443: '/etc/nginx/sites-enabled/abh-relay8443.conf -> sites-available，listen 8443 ssl; server_name liweichun.<REDACTED-TUNNEL>; location /abh-relay proxy_pass http://127.0.0.1:18765 + Upgrade/Connection 头 + 3600s 超时；location / return 404。证书复用 /usr/local/etc/xray/cert/fullchain.pem + privkey.pem，CN=liweichun.<REDACTED-TUNNEL>，notAfter=Mar 14 06:18:12 2027 GMT。',
  ufw: '只新增 8443/tcp（v4+v6）ALLOW；443 代理、22、80、两个 SOCKS5 落地 IP 原规则未动；18765 未对外开放（仅 127.0.0.1 监听）。',
  relay_service: '/etc/systemd/system/abh-relay.service（enabled, Restart=always），EnvironmentFile=/etc/abh-relay.env（模式 600，169 字节，含 PAIR_CODE+ADMIN_TOKEN，密钥不回明文、未发给对方），WorkingDirectory=/opt/abh-relay，ExecStart=/usr/bin/node /opt/abh-relay/relay.js。relay.js 只转发扩展命令不执行本机命令，用 timingSafeEqual 校验 agent/controller 凭据。',
  cert_renew_gap_fixed: '发现缺口：acme.sh 每 6 小时续期到 /root/.acme.sh/liweichun.<REDACTED-TUNNEL>_ecc/，但 nginx/xray 读的是 /usr/local/etc/xray/cert/，原配置没有 copy 与 reload 钩子。已备份 liweichun.<REDACTED-TUNNEL>.conf.bak-before-nginx-reload-20261221，追加 Le_RenewHook=/usr/local/etc/xray/cert/renew-nginx-hook.sh（脚本 497 字节，bash -n 通过）：只 cp 新证书到 xray cert 目录 + nginx -t && systemctl reload nginx，明确不重启 xray、不动 443。',
  peer_package: 'D:\\签到中心\\abh-remote-20261221\\AI好帮手远程版_对方安装包_预填.zip（300078 字节，42 项）—— extension 完整合并自 D:\\ai-browser-helper（本地当前 v2.3.0、manifest/src/popup/icons 齐全）+ agent/agent.js + agent/config.json（预填 relayUrl=wss://liweichun.<REDACTED-TUNNEL>:8443/abh-relay、pairCode=PAIR_CODE、name=对方Chrome）+ 一键启动 bat。已用 secrets-local.json 全包字节扫描：PAIR_CODE 命中（预填，符合方案），ADMIN_TOKEN 零命中（绝不进对方包）。另存在 AI好帮手远程版_对方包_20261221.zip（301057 字节，内含 config.example.json）。',
  acceptance: 'python accept.py 全过：node v26.13.1；controller /status {"ok":true,"agentOnline":false}；agent 与 controller 两条 wss 握手均 HTTP/1.1 101 + auth-ok（agent/controller 分别正确识别角色）；LAN 17601/17602 均 True（局域网原版未受影响）；远端 443/8443/18765 三端口在听、xray/nginx/abh-relay 三服务 active、Node v20.20.2、ufw 8443 放行；ssh rc 0；末行 ALL_OK。',
  acceptance_443_untouched: 'xray NRestarts=0、ActiveEnterTimestamp 仍是 2026-12-16 09:37:42（本次全程未重启 xray）；443 当前 established 连接 16 条正常。',
  not_verified: '对方真实 Chrome 装包后 tabs 回结果没法由我单方验证——需要对方运行一键启动.bat，controller 侧 status 才会显示 agentOnline=true；当前 agentOnline=false 是因为验收脚本 agent 连上后立刻断开（日志有 agent online/offline 验收测试）。',
  next: '按 Ha 指令做完详细回执后进入 wait.py a01 --timeout 86400 阻塞等待。'
}, '');
console.log('receipt ok=', r.ok, 'id=', r.id);
