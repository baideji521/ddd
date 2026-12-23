import { completeTask } from './ai-tools.js';
const r = completeTask('merge-overlay-v230-pick-20261220', true, {
  extract_location: '解压到 D:\\tmp\\unz-v230（扩展目录之外、非下划线开头），zip 18085 字节。',
  backup: 'manifest.json.bak-v230-20261220（旧 v2.2.9 = 1451 字节）、src/overlay/webai-overlay.js.bak-v230-20261220（旧 = 37986 字节）。',
  overwrite_scope: '只覆盖 manifest.json 与 src\\overlay\\webai-overlay.js 两个文件，未替换整个目录。',
  version: 'manifest.json:57 "version": "2.3.0"；python json.load 校验通过。',
  matches: 'content_scripts matches 仍为 4 项（deepseek / gemini / chatgpt.com / chat.openai.com），ChatGPT 注入未丢。',
  overlay_bytes: 'src/overlay/webai-overlay.js = 46318 字节（v2.2.9 的 37986 → 增加约 8.3KB 框选逻辑）。',
  pick_feature: '框选回答 / enumerate_answers / pick_answer 合计命中 8 处，功能代码在位。',
  node_check: 'node --check src\\overlay\\webai-overlay.js => OK（通过）。',
  root_clean: 'ls -a 确认扩展根目录无任何下划线开头文件或目录。',
  next: '回执完成，立刻用 python wait.py a01 --timeout 86400 重新挂住等下一单。'
}, '');
console.log('receipt ok=', r.ok, 'id=', r.id);
