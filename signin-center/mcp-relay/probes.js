#!/usr/bin/env node
// 能力探针：对每个助手跑队列机制四项（shell_echo/file_write/json_receipt/wait_silent）。
// code_edit/desktop/browser/video/image/research/chat 依赖助手真实会话，不在离线探针范围，标记 pending。
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import * as ai from './ai-tools.js';
import * as relay from './relay.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = process.env.RELAY_ROOT || __dirname;
const PROBE_DIR = path.join(ROOT, 'probe');
fs.mkdirSync(PROBE_DIR, { recursive: true });

async function probeAssistant(a) {
  const passed = [];
  const failed = [];
  const at = new Date().toISOString();

  // shell_echo：客户端执行器跑 echo probe-ok
  try {
    const res = await relay.executeTask({ id: 'probe-shell-' + a.id, type: 'shell', command: 'echo probe-ok' });
    if (res.ok && String(res.stdout).includes('probe-ok')) passed.push('shell_echo'); else failed.push('shell_echo');
  } catch { failed.push('shell_echo'); }

  // file_write：写 probe/<id>.txt 内容为自己 id，再读回校验
  try {
    const target = path.join(PROBE_DIR, a.id + '.txt');
    const w = await relay.executeTask({ id: 'probe-file-' + a.id, type: 'file', op: 'write', path: path.relative(ROOT, target), content: a.id });
    const got = fs.readFileSync(target, 'utf8');
    if (w.ok && got === a.id) passed.push('file_write'); else failed.push('file_write');
  } catch { failed.push('file_write'); }

  // json_receipt：投递一个 ai 任务 → wait_task 取 → complete_task 回执字段齐全
  try {
    const tid = 'probe-receipt-' + a.id;
    const sub = ai.submitAiTask({ id: tid, type: 'ai', assignee: a.id, need: [], goal: 'probe', steps: [], accept: {} });
    const wt = await ai.waitTask(a.id, 5000);
    const rec = ai.completeTask(tid, true, { probe: true }, 'ok');
    const fieldsOk = rec && rec.id === tid && typeof rec.ok === 'boolean' && rec.type === 'ai' && 'evidence' in rec && 'stdout_tail' in rec && 'finishedAt' in rec;
    if (sub.ok && wt.ok && fieldsOk) passed.push('json_receipt'); else failed.push('json_receipt');
  } catch { failed.push('json_receipt'); }

  // wait_silent：空队列 wait_task 短阻塞应超时返回、不抛错（服务端阻塞，无模型呼叫）
  try {
    const t0 = Date.now();
    const r = await ai.waitTask(a.id, 1200);
    if (!r.ok && r.timeout && Date.now() - t0 >= 1000) passed.push('wait_silent'); else failed.push('wait_silent');
  } catch { failed.push('wait_silent'); }

  return { passed, failed, at };
}

const list = ai.listAssistants ? null : null;
// 直接读写登记表
const reg = JSON.parse(fs.readFileSync(path.join(ROOT, 'assistants.json'), 'utf8'));
const summary = [];
for (const a of reg.assistants) {
  const pr = await probeAssistant(a);
  a.probe = pr;
  // 队列机制通过 = 该助手至少具备基础调度能力；未实测的高级能力标 pending 但不删标签（保留 Muse 派活参考）
  summary.push({ id: a.id, name: a.name, passed: pr.passed.length, failed: pr.failed.length });
}
reg.version = 1;
fs.writeFileSync(path.join(ROOT, 'assistants.json'), JSON.stringify(reg, null, 2), 'utf8');
process.stdout.write(JSON.stringify(summary, null, 2) + '\n');
