#!/usr/bin/env node
// AI 队列维护 + 分派（由签到中心内置执行器调用）。
// 用法：
//   node ai-dispatch.js <任务文件>   → 分派指定文件（已 claim 到 processing/ 的 ai 任务）
//   node ai-dispatch.js             → 兜底：扫描 inbox 里所有 ai 任务
//   node ai-dispatch.js --requeue   → 回收 processing-ai 中超过 15 分钟且无回执的滞留任务
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import * as ai from './ai-tools.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = process.env.RELAY_ROOT || __dirname;
const arg = process.argv[2];

if (arg === '--requeue') {
  process.stdout.write(JSON.stringify(ai.requeueStale(15 * 60 * 1000)));
} else if (arg) {
  let result;
  try {
    const task = JSON.parse(fs.readFileSync(arg, 'utf8'));
    result = ai.submitAiTask(task);
  } catch (e) {
    result = { ok: false, error: 'dispatch_error', detail: String(e?.message || e) };
  }
  process.stdout.write(JSON.stringify(result));
} else {
  process.stdout.write(JSON.stringify(ai.dispatchAiInbox(20)));
}
