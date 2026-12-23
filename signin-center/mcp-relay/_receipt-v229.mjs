import { completeTask } from './ai-tools.js';
const r = completeTask('merge-overlay-v229-chatgpt-20261220', true, {
  zip_verify: 'ai-browser-helper-overlay-v2.2.9-20261220.zip 15267 字节，sha256 = 95496e25915c387d190c2c59…（与任务给的 95496e25 开头一致）',
  extract_location: '解压到 D:\\签到中心\\tmp\\unz-v229，未放在扩展根目录、非下划线开头目录',
  backup: 'manifest.json.bak-v229-20261220、src/overlay/webai-overlay.js.bak-v229-20261220（覆盖前旧版 v2.2.8：1452 / 37671 字节）',
  overwrite_scope: '只覆盖 manifest.json 与 src\\overlay\\webai-overlay.js 两个文件，未替换整个目录',
  accept_version: 'manifest.json:57 "version": "2.2.9"；python json.load 校验 manifest 合法可解析',
  accept_matches: 'content_scripts matches = chat.deepseek.com / gemini.google.com / chatgpt.com / chat.openai.com 四项，含要求的两个 ChatGPT 域',
  accept_bytes: 'src/overlay/webai-overlay.js = 37986 字节（与验收要求完全一致）',
  accept_selectors: 'data-turn 命中 4 处、data-markdown-text-style 命中 2 处',
  node_check: 'node --check src/overlay/webai-overlay.js => OK（通过）',
  root_clean: '扩展根目录 ls -a 无任何下划线开头文件或目录'
}, '');
console.log('receipt ok=', r.ok, 'id=', r.id);
