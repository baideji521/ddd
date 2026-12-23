import { completeTask } from './ai-tools.js';
const tasks = [
  ['abh-remote-server-20261221-1313', {
    result: '未开配：报告与安装包在本机均不存在，且无尼日利亚服务器登录信息。按 Ha 指令「找不到尼日利亚服务器登录信息就回执说缺什么，不要乱用别的服务器」，没有拿 169/23.94 或其它服务器顶替。',
    missing_1: '报告文件「Muse workspace your_files/给一号_AI好帮手远程版服务器配置报告_20261221.md」全盘搜索（C:/Users、D:/，含 Cherry Data/Files）不存在；本会话也没有该附件（mcp__assistant_files__read_file 返回 No attached file）。',
    missing_2: '安装包「AI好帮手远程版安装包_20261221.zip」全盘搜索不存在。',
    missing_3: '尼日利亚那台服务器的登录信息（IP/域名、用户、SSH 密钥或密码）在路由器服务器知识库里查不到：该库只记录 169.239.128.14（他人隧道）和 23.94.68.133（我的隧道），以及落地 209.250.120.74 / 206.251.13.126（只给 SOCKS5 端口、无法登录）。知识库里出现的尼日利亚 IP 196.47.98.67 / 196.47.97.137 明确标注「不是我们的服务」，不可当服务器用。',
    kb_evidence: 'kb_search(baseId=2d5bd9ae-beee-468f-857f-95dcca25a602)：「05-服务器最终状态」列出两台服务器 169/23.94 及 196.47.x「不是我们的服务」；「03-他人隧道169」写 169 为 liweichun.<REDACTED-TUNNEL>；「02-隧道与落地」写 23.94.68.133 为 RackNerd 1核957MB。',
    not_done: '合并扩展进包、服务器装 Node/上传 relay/设 PAIR_CODE+ADMIN_TOKEN/启动 18765 保活、nginx/Caddy wss 443 反代、隧道暴露、/status 与 tabs 验收 —— 全部未执行，因为前置条件（报告、安装包、目标服务器）都缺失。',
    safety: 'ADMIN_TOKEN 未生成也未写入任何回执；未发生任何投流花钱行为。',
    requested_next: '请 Ha 提供：(1)报告 md 和安装包 zip 的实际路径或重新附件；(2)尼日利亚服务器的 IP/域名+SSH 登录方式（密钥文件位置或密码）。拿到后 1号按 8443/18765 方案（见伴随单 abh-port443-20261221-1313）配置，不动现有 443 代理。',
  }],
  ['abh-port443-20261221-1313', {
    result: '已收到 443 占用约束：服务器 443 做代理在用，不能占；远程版中转换 8443 或 18765 直连 wss，防火墙开对应端口，config 与对方包同步改，不动现有代理。',
    not_done: '尚未实施：同 abh-remote-server-20261221-1313，缺目标服务器（尼日利亚）登录信息、配置报告、安装包；没有服务器可改 config/防火墙。',
    plan_recorded: '待目标服务器到位后：wss 用 8443（或 18765 直连）→ 防火墙仅放行该端口 → 服务端 config 与对方安装包同步改端口 → 验收 /status 在线 + tabs 回结果。ADMIN_TOKEN 不写明文回执、不发给对方。',
  }],
  ['abh-nigeria-server-20261221-1314', {
    result: '按 Ha 定版执行：远程版中转必须用尼日利亚那台服务器，443 代理占用换 8443。',
    missing: '在路由器服务器知识库（baseId 2d5bd9ae-beee-468f-857f-95dcca25a602）与本机全盘均未找到尼日利亚服务器的登录信息；知识库只有 169.239.128.14 与 23.94.68.133 两台非尼日利亚服务器，按 Ha 指令不得乱用它们顶替。',
    not_done: '服务器配置、端口切换、隧道、验收全部未执行；等 Ha 给尼日利亚服务器 IP/域名与 SSH 登录方式。',
  }],
  ['fb-nigeria-ads-20261221-1307', {
    result: '已收到但被后续 stop-fb-20261221-1308 明确取消：Ha 下令停掉 Facebook 远程任务，Muse 自己控制，1号不要再点远程窗口。',
    not_done: '未执行任何桌面点击、未看 Ads Manager、未创建广告/花钱/绑卡；遵守停止指令。',
  }],
  ['stop-fb-20261221-1308', {
    result: '已执行：立即停手，不再操作 ToDesk 远程窗口 Windows-Q8B3W4，未点 Facebook/Ads Manager；后续由 Muse 自己控制。',
  }],
];
for (const [id, evidence] of tasks) {
  const ok = id === 'stop-fb-20261221-1308';
  const r = completeTask(id, ok, evidence, '');
  console.log(id, '->', r.ok, r.id);
}
