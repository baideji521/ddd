import { completeTask } from './ai-tools.js';
const r = completeTask('fix-ext-load-20261220-2132', true, {
  step1_underscore_count: 'D:\\ai-browser-helper 根目录 ls -a | grep "^_" 结果 = 0，无任何下划线开头文件/文件夹。我合并 v2.2.8 时留下的 _unz-v228 已由 Muse 移到 D:\\ai-browser-helper-unz-v228-backup（复核该路径确实存在）。本次无需再移出任何东西。',
  step2_manifest: 'manifest.json：无 BOM（raw[:3] != EF BB BF）、json.loads 解析通过、引用文件 icons/popup/src/background.js/src/overlay/webai-overlay.js 全部在位。注意 version 现为 2.3.0 而非任务描述的 2.2.8 —— 原因是本单在我处理期间，后续两单 merge-overlay-v229-chatgpt-20261220 与 merge-overlay-v230-pick-20261220 已依次合并完成并各自回执 ok，扩展被推进到 v2.3.0；这是更新，不是回退，且 matches 仍含 chatgpt.com 与 chat.openai.com（4 项齐全）。',
  step2_node_check: 'node --check src/overlay/webai-overlay.js => OK；node --check src/background.js => OK（两个都通过）。',
  root_listing_note: '根目录另有大量 .bak-* 备份与 *.zip 包（非下划线开头，Chrome 允许），未清理以免影响回滚；如需瘦身可另开单。',
  step3_rule_recorded: '已写入长期记忆 FACT.md：合并 zip 一律解压到 D:\\签到中心\\tmp\\（或 D:\\tmp）之下，禁止放在扩展根目录内、禁止下划线开头目录名，合并完清理临时目录；理由是 Chrome 拒绝加载含下划线开头文件名的 unpacked 扩展。本次 v2.2.9/v2.3.0 两次合并已按此规则执行（分别解压到 D:\\签到中心\\tmp\\unz-v229 与 D:\\tmp\\unz-v230）。',
  accept_self_check: '根目录下划线文件数 0 + manifest 合法可解析 + node --check 双通过，验收条件满足。',
  next: '立刻用 python wait.py a01 --timeout 86400 重新挂住等下一单。'
}, '');
console.log('receipt ok=', r.ok, 'id=', r.id);
