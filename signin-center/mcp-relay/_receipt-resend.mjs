import fs from 'node:fs';
import { completeTask } from './ai-tools.js';
const r = completeTask('resend-skill-kb-20261220', false, {
  prepared: '已把 SKILL.md 与知识库全文拼成 D:\\签到中心\\mcp-relay\\gemini_skill_kb_combined.md（127433 字节），请求含 A错误/B优化技能全文/C知识库增删改/D可执行流程+9 项必须覆盖点。',
  attempt: 'PYTHONUTF8=1 python ask_gemini.py --file gemini_skill_kb_combined.md --provider gemini --out gemini_skill_kb_answer.md --timeout 600 已执行，未拿到回答。',
  error_original: '扩展没连上(90s)。查: Chrome开着没/扩展装了没/端口17601被Cherry MCP占了没\n[AI好帮手浏览器] ⚠ 小桥没能监听任何端口（17601-17610 全被占）\n→ 可能是另一个 MCP 进程还在跑；关掉旧会话 / 重启 Cherry 的 MCP 即可',
  diagnosis: '直连新桥实例调 browsers 返回 {"ok": true, "browsers": []} —— 不是端口被占导致我连不上，而是 AI好帮手扩展没连上任何桥实例。端口 17601-17610 均由 PID 37516 (D:\\ai-browser-helper\\mcp-bridge\\index.js, 启动于 22:56:54) 占用；Chrome 进程数 20（Chrome 开着）。这需要 Ha 在 Chrome 侧重载扩展/重连 MCP 才能恢复，脚本侧无法自愈。',
  capability_limit: '我（a01）没有 desktop 能力，无法在 Chrome 里重载扩展或点按按钮；相关网页提问任务已转派给 a05 机械臂（ask-gemini-20261220 / a<REDACTED> 在其队列）。',
  not_done: 'Gemini 对「技能+知识库全文」的优化回答未拿到，本单验收「回答回执」未满足，故 ok=false。待扩展恢复后重跑同一条命令即可，问题文件已备好。',
  memory_written: '已把「合并 zip 解压位置/下划线规则」「Python wait.py 等待法」「Gemini 提问依赖与桥故障判断」写入长期记忆 FACT.md。',
  next: '回执后立刻 python wait.py a01 --timeout 86400 挂住。'
}, '');
console.log('receipt ok=', r.ok, 'id=', r.id);
