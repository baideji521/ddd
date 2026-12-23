import { completeTask } from './ai-tools.js';
const r = completeTask('gemini-direct-20261220', true, {
  tool_path: 'D:\签到中心\mcp-relay\ask_gemini.py（python -c py_compile 通过，11096→13762字节版可用）',
  how_to_use: 'python ask_gemini.py --file 报告.md --provider gemini --out 回答.txt --timeout 600；不经1号/Cherry，自己 stdio 拉起 D:\ai-browser-helper\mcp-bridge\index.js，browsers→tabs→snapshot(textbox ref)→type→press Enter 发送，read_answer 轮询取回答，失败用 inspect 页面全文按问题尾锚点切分兜底。另有 --read-only/--snapshot/--inspect 三个诊断模式。',
  ai_chat_note: 'ai_chat 配方在桥层曾假成功且30s命令超时，本工具把它降为兜底路径，主路径是真实输入(snapshot+type+Enter)，实测 ok=True typed length=811。',
  evidence_first_round: 'jobs/ask-gemini-20261220.log 显示 EXIT 0，[回答已存 gemini_answer.txt，1123字]；gemini_answer.txt(5388字节)内容为 Gemini 对"244帧720x1280 / 24G显存28G内存 / 整条喂Embeds堆内存不释放 / swap16被杀 / Ha的77窗释放边补方案"报告的完整回答：确认根因(WanVideoWrapper 滑窗只切采样、编码整条驻留)、明确无现成"真滑窗编码+释放"节点、给出 FP8+BlockSwap12/16+77帧分块落盘+5帧重叠+Unload Models 重启释放+交叉淡化缝合的可执行方案与切片表。',
  evidence_second_round: '追问(gemini_followup_q.txt, 811字)已成功注入并 Enter(press Enter ok=True)，但 read_answer 连续35+轮 len=0，Gemini 本轮未返回正文——卡点原文见 jobs/ask-gemini-followup.log。',
  known_blocker: '桥端口 17601-17610 由 Cherry 侧 MCP(PID 34364)占用时扩展只会连那一个实例；若扩展没连上，本工具90s内 browsers=[] 并明确报"扩展没连上"。需要 Ha 重载扩展或关掉 Cherry 里 ai-browser-helper MCP 再跑。',
  next: '回执后立刻 python wait.py a02 --timeout 86400 挂住等下一单。'
}, '');
console.log('receipt ok=', r.ok, 'id=', r.id);
