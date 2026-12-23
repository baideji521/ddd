import { completeTask } from './ai-tools.js';
let r = completeTask('stop-all-20261221-1321', true, {
  result: '已执行 Ha 的停止令：立即停手，不再配服务器、不再打包、不再点远程窗口。',
  stopped_at: '收到本单时，abh-all-to-a01-20261221-1334（服务器配置总方案）刚在 05:34:36Z 被 claim，尚未做任何实际操作；abh-remote-server / abh-port443 / abh-nigeria-server 三单已在 05:31 左右以 ok=false 回执，写明缺报告/安装包/尼日利亚服务器登录信息。',
  state: '无服务器改动、无包打包、无进程启动、无远程桌面点击。a01 队列已清空，准备进入 wait.py 阻塞等待。',
}, '');
console.log('stop-all ->', r.ok);
r = completeTask('abh-all-to-a01-20261221-1334', false, {
  result: '收到「所有方案交一号做」的详细方案后，紧接着收到 stop-all-20261221-1321 停止令（Ha 下令立即停手所有任务），按最新指令停止，未开配。',
  plan_received: 'Ha 的方案要点已记录待用：局域网+远程双用分开，局域网原版 D:\\ai-browser-helper 不动 17601-17610；远程独立包独立端口；尼日利亚服务器 Ubuntu22.04 主域名 liweichun.<REDACTED-TUNNEL>，443 xray VLESS 不许破坏不重启 xray，只新增 8443 wss /abh-relay，复用现有 LE 证书到 2027-03-14 并在续期补 reload nginx，ufw 只开 8443 不开 18765，Node 用 NodeSource 20/22；打包对方包预填 relay+PAIR_CODE，ADMIN_TOKEN 绝不进对方包；验收局域网 tabs 通、远程 /status 在线 + tabs 回、443 还通。',
  stopped_before: '未合并扩展、未打包、未连服务器、未改 nginx/ufw/xray、未设 PAIR_CODE/ADMIN_TOKEN、未写任何回执明文密钥。',
  missing_from_earlier_check: '此前核对：报告 md、远程版安装包 zip 在本机均不存在；路由器服务器知识库只有 169.239.128.14 与 23.94.68.133 两台服务器，没有独立的尼日利亚服务器登录信息；知识库里 196.47.x 尼日利亚 IP 明确「不是我们的服务」。本单给出 liweichun.<REDACTED-TUNNEL> 域名线索，但 SSH 登录密钥/密码仍未确认，且 stop 令已到。',
  next: '按 stop-all 指令停手，立刻 python wait.py a01 --timeout 86400 挂住等下一单。',
}, '');
console.log('abh-all-to-a01 ->', r.ok);
