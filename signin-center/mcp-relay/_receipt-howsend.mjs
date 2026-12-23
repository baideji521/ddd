import { completeTask } from './ai-tools.js';
const r = completeTask('how-send-gemini-20261220', false, {
  method_confirmed: '发法已核对：python D:\\签到中心\\mcp-relay\\ask_gemini.py --file 报告.md --provider gemini --out 回答.txt；技能+知识库先拼成一个 md 再发（已拼成 gemini_skill_kb_combined.md，127433 字节）；回答预期落 gemini_answer.txt。',
  attempt: '上一单 resend-skill-kb-20261220 已严格照此法执行：python ask_gemini.py --file gemini_skill_kb_combined.md --provider gemini --out gemini_skill_kb_answer.md --timeout 600。',
  current_bridge_state: '本单再次探桥：browsers = {"ok": true, "browsers": []}，扩展仍未连上任何桥实例。Chrome 进程 20 个在运行，端口 17601-17610 由 PID 37516 的 mcp-bridge/index.js 占用。',
  error_original: '扩展没连上(90s)。查: Chrome开着没/扩展装了没/端口17601被Cherry MCP占了没 / 小桥没能监听任何端口（17601-17610 全被占）',
  blocker: '需 Ha 在 Chrome 侧重载 AI好帮手扩展或重连 MCP，使扩展连上桥实例；我（a01）无 desktop 能力，做不了这一步。任务已转派 a05 机械臂处理网页侧提问。',
  not_done: 'gemini_answer.txt 里是旧任务（244帧/内存/滑窗问题）的回答，不是本单技能+知识库优化的 answer，故不冒充回执，ok=false。',
  next: '回执后立刻 python wait.py a01 --timeout 86400 挂住。'
}, '');
console.log('receipt ok=', r.ok, 'id=', r.id);
