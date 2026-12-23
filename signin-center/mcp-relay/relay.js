// 核心中转逻辑：与 MCP 传输层无关，方便单独自检。
// 职责：绿灯探活 → 扫描 inbox → 抢占任务 → 执行 shell/file/program → 写 outbox。
import fs from 'node:fs';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { randomUUID } from 'node:crypto';
import * as aiTools from './ai-tools.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

// 默认配置；可用环境变量覆盖（见 README）。
export const config = {
  root: process.env.RELAY_ROOT || __dirname,
  greenUrl: process.env.RELAY_GREEN_URL || 'http://127.0.0.1:8490/healthz',
  greenTimeoutMs: Number(process.env.RELAY_GREEN_TIMEOUT_MS || 3000),
  taskTimeoutMs: Number(process.env.RELAY_TASK_TIMEOUT_MS || 120000),
  maxOutputChars: Number(process.env.RELAY_MAX_OUTPUT_CHARS || 200000),
};

const dirs = () => ({
  inbox: path.join(config.root, 'inbox'),
  outbox: path.join(config.root, 'outbox'),
  processing: path.join(config.root, 'processing'),
  done: path.join(config.root, 'done'),
});

function ensureDirs() {
  for (const d of Object.values(dirs())) fs.mkdirSync(d, { recursive: true });
}

/** 绿灯：HTTP 探活返回 2xx/3xx 即视为就绪。 */
export async function greenLight() {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), config.greenTimeoutMs);
  try {
    const res = await fetch(config.greenUrl, { signal: controller.signal, redirect: 'follow' });
    const ok = res.status >= 200 && res.status < 400;
    return { green: ok, url: config.greenUrl, status: res.status };
  } catch (e) {
    return { green: false, url: config.greenUrl, error: e?.name === 'AbortError' ? 'timeout' : String(e?.message || e) };
  } finally {
    clearTimeout(timer);
  }
}

function readJson(file) {
  const raw = fs.readFileSync(file, 'utf8');
  return JSON.parse(raw);
}

/** 只处理 .json；.tmp/.processing 等忽略。 */
export function listInbox() {
  ensureDirs();
  return fs.readdirSync(dirs().inbox)
    .filter((f) => f.toLowerCase().endsWith('.json'))
    .sort();
}

function claim(file) {
  const from = path.join(dirs().inbox, file);
  const to = path.join(dirs().processing, file);
  // 原子抢占：同一任务不会被两个进程同时执行
  try {
    fs.renameSync(from, to);
    return to;
  } catch (e) {
    if (e.code === 'ENOENT') return null; // 已被别的进程拿走
    throw e;
  }
}

function truncate(s) {
  if (s.length <= config.maxOutputChars) return s;
  return s.slice(0, config.maxOutputChars) + `\n…[truncated ${s.length - config.maxOutputChars} chars]`;
}

function runProcess({ command, args = [], cwd, env, timeoutMs }) {
  return new Promise((resolve) => {
    let child;
    try {
      child = spawn(command, args, {
        cwd: cwd || config.root,
        env: { ...process.env, ...(env || {}) },
        shell: false,
        windowsHide: true,
      });
    } catch (e) {
      resolve({ ok: false, error: String(e?.message || e) });
      return;
    }
    let stdout = '';
    let stderr = '';
    let done = false;
    const finish = (result) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      resolve(result);
    };
    const timer = setTimeout(() => {
      try { child.kill(); } catch {}
      finish({ ok: false, error: `timeout after ${timeoutMs}ms`, stdout: truncate(stdout), stderr: truncate(stderr) });
    }, timeoutMs);
    child.stdout?.on('data', (b) => { stdout += b.toString(); });
    child.stderr?.on('data', (b) => { stderr += b.toString(); });
    child.on('error', (e) => finish({ ok: false, error: String(e?.message || e), stdout: truncate(stdout), stderr: truncate(stderr) }));
    child.on('close', (code) => finish({
      ok: code === 0,
      exitCode: code,
      stdout: truncate(stdout),
      stderr: truncate(stderr),
    }));
  });
}


/** 新类型（desktop/python/powershell/job 及 file 新 op）转交签到中心 Python 执行器，
 *  与 inbox 路径同一套实现，避免两边不一致。任务 JSON 走 stdin，结果 JSON 走 stdout。 */
function runViaPythonExecutor(task, timeoutMs) {
  return new Promise((resolve) => {
    const py = process.env.RELAY_PYTHON ||
      (fs.existsSync('D:\\hub-runtime\\Scripts\\python.exe')
        ? 'D:\\hub-runtime\\Scripts\\python.exe' : 'python');
    const script = path.join(__dirname, '..', 'hub', 'relay_exec.py');
    let child;
    try {
      child = spawn(py, ['-X', 'utf8', script, '--task'], {
        cwd: config.root, env: process.env, shell: false, windowsHide: true,
      });
    } catch (e) { resolve({ ok: false, error: String(e?.message || e) }); return; }
    let out = '', err = '', done = false;
    const finish = (v) => { if (!done) { done = true; clearTimeout(timer); resolve(v); } };
    const timer = setTimeout(() => {
      try { child.kill(); } catch {}
      finish({ ok: false, error: `timeout after ${timeoutMs}ms` });
    }, timeoutMs);
    child.stdout?.on('data', (b) => { out += b.toString(); });
    child.stderr?.on('data', (b) => { err += b.toString(); });
    child.on('error', (e) => finish({ ok: false, error: String(e?.message || e) }));
    child.on('close', () => {
      try { finish(JSON.parse(out.trim().split('\n').pop())); }
      catch { finish({ ok: false, error: 'python 执行器无有效回执', stdout: truncate(out), stderr: truncate(err) }); }
    });
    child.stdin?.end(JSON.stringify(task));
  });
}

/** 校验并执行单个任务对象。 */
export async function executeTask(task) {
  if (!task || typeof task !== 'object') throw new Error('任务必须是 JSON 对象');
  const type = String(task.type || '').toLowerCase();
  const id = String(task.id || randomUUID());
  const timeoutMs = Number(task.timeoutMs || config.taskTimeoutMs);
  let result;

  if (type === 'shell') {
    const command = task.command ?? task.cmd;
    if (typeof command !== 'string' || !command.trim()) throw new Error('shell 任务缺少 command/cmd');
    const args = Array.isArray(task.args) ? task.args.map(String) : [];
    // Windows 上用 cmd.exe /d /s /c 执行一行命令；无白名单（用户明确选择）。
    result = await runProcess({
      command: process.platform === 'win32' ? process.env.ComSpec || 'cmd.exe' : '/bin/sh',
      args: process.platform === 'win32' ? ['/d', '/s', '/c', command] : ['-c', command],
      cwd: task.cwd, env: task.env, timeoutMs,
    });
  } else if (type === 'file') {
    const op = String(task.op || '').toLowerCase();
    const file = task.path || task.file;
    if (!file) throw new Error('file 任务缺少 path/file');
    const target = path.isAbsolute(file) ? file : path.join(config.root, file);
    try {
      if (op === 'read') result = { ok: true, content: truncate(fs.readFileSync(target, 'utf8')) };
      else if (op === 'write') {
        if (typeof task.content !== 'string') throw new Error('file.write 缺少 content');
        fs.mkdirSync(path.dirname(target), { recursive: true });
        fs.writeFileSync(target, task.content, 'utf8');
        result = { ok: true, bytes: Buffer.byteLength(task.content) };
      } else if (op === 'append') {
        if (typeof task.content !== 'string') throw new Error('file.append 缺少 content');
        fs.mkdirSync(path.dirname(target), { recursive: true });
        fs.appendFileSync(target, task.content, 'utf8');
        result = { ok: true, bytes: Buffer.byteLength(task.content) };
      } else if (op === 'delete' || op === 'remove') {
        fs.rmSync(target, { recursive: true, force: true });
        result = { ok: true };
      } else if (op === 'list') {
        result = { ok: true, entries: fs.readdirSync(target) };
      } else if (['copy', 'move', 'mkdir', 'stat', 'exists'].includes(op)) {
        result = await runViaPythonExecutor(task, timeoutMs + 30000);
        return result;
      } else throw new Error(`未知 file.op: ${op}`);
    } catch (e) {
      result = { ok: false, error: String(e?.message || e) };
    }
  } else if (type === 'program') {
    const command = task.command ?? task.program ?? task.path;
    if (typeof command !== 'string' || !command.trim()) throw new Error('program 任务缺少 command/program/path');
    const args = Array.isArray(task.args) ? task.args.map(String) : [];
    result = await runProcess({ command, args, cwd: task.cwd, env: task.env, timeoutMs });
    // Windows 已知怪癖：explorer.exe 把 shell: 文件夹交给已运行的 shell 后返回码常为 1，
    // 窗口其实已打开。仅对 explorer.exe 做窄口径修正，并保留原始 exitCode。
    if (process.platform === 'win32' && path.basename(String(command).toLowerCase()) === 'explorer.exe'
        && result.exitCode === 1 && !result.stdout && !result.stderr) {
      result.ok = true;
      result.note = 'explorer.exe exit=1 treated as launched (shell handoff)';
    }
  } else if (['desktop', 'python', 'powershell', 'job', 'ssh', 'scp_put', 'scp_get'].includes(type)) {
    result = await runViaPythonExecutor(task, timeoutMs + 30000);
    // Python 执行器回执已含 id/type/finishedAt，直接返回
    return result;
  } else {
    throw new Error(`未知任务 type: ${type}（支持 shell/file/program/desktop/python/powershell/job/ssh/scp_put/scp_get）`);
  }

  return { id, type, ...result, finishedAt: new Date().toISOString() };
}

function writeOutbox(file, record) {
  ensureDirs();
  const base = path.basename(file, path.extname(file));
  const out = path.join(dirs().outbox, `${base}.result.json`);
  fs.writeFileSync(out, JSON.stringify(record, null, 2), 'utf8');
  return out;
}

/** 已出过回执的任务标识集合（回执 id / source / 内嵌 task.id / 源文件名），用于幂等去重。 */
function completedIds() {
  const ids = new Set();
  const d = dirs();
  try {
    for (const f of fs.readdirSync(d.outbox)) {
      if (!f.toLowerCase().endsWith('.result.json')) continue;
      try {
        const rec = JSON.parse(fs.readFileSync(path.join(d.outbox, f), 'utf8'));
        if (rec && rec.dispatched_to && rec.evidence === undefined && !rec.finishedAt) continue;
        ids.add(f.slice(0, -'.result.json'.length));
        if (rec && typeof rec === 'object') {
          if (rec.dispatched_to && rec.evidence === undefined && !rec.finishedAt) continue;
          if (rec.id) ids.add(String(rec.id));
          if (rec.task && rec.task.id) ids.add(String(rec.task.id));
          if (rec.source) {
            ids.add(String(rec.source));
            ids.add(path.basename(String(rec.source), path.extname(String(rec.source))));
          }
        }
      } catch { /* 坏回执忽略 */ }
    }
  } catch { /* 目录不可读忽略 */ }
  return ids;
}

/**
 * 处理一个批次：先查绿灯，没亮则整批跳过（返回 skipped）。
 * 返回 { green, processed: [...], errors: [...] }
 */
export async function processOnce({ maxTasks = 20 } = {}) {
  const light = await greenLight();
  if (!light.green) {
    return { green: false, light, processed: [], errors: [], message: '绿灯未亮，未执行任何任务' };
  }
  ensureDirs();
  const doneIds = completedIds();
  const processed = [];
  const errors = [];
  const files = listInbox().slice(0, maxTasks);
  for (const file of files) {
    const claimed = claim(file);
    if (!claimed) continue;
    let record;
    try {
      // 幂等：同任务 id 或同名源文件已出过回执 → 丢弃重复件，不执行不覆盖回执。
      const base = path.basename(file, path.extname(file));
      const taskPeek = readJson(claimed);
      const tid = taskPeek && taskPeek.id ? String(taskPeek.id) : null;
      if (doneIds.has(base) || (tid && doneIds.has(tid))) {
        try { fs.unlinkSync(claimed); } catch { /* 已不在则忽略 */ }
        processed.push({ ok: true, source: file, skipped: 'duplicate', relayAt: new Date().toISOString() });
        continue;
      }
      const task = readJson(claimed);
      // type=ai 不在这里执行：交给助手队列分派（写回执或投递 inbox-ai）。
      if (String(task?.type || '').toLowerCase() === 'ai') {
        const r = aiTools.submitAiTask(task);
        record = r.ok
          ? { ok: true, source: file, dispatched_to: r.assignee_id, id: r.id, relayAt: new Date().toISOString() }
          : { ok: false, source: file, error: r.error, detail: r.detail, relayAt: new Date().toISOString() };
        // 分派回执单独命名，绝不写 .result.json 冒充完成回执（会误归档已领取任务）
        const out = path.join(dirs().outbox, String(record.id || base) + '.dispatched.json');
        fs.writeFileSync(out, JSON.stringify(record, null, 2), 'utf8');
        record.outbox = out;
        fs.renameSync(claimed, path.join(dirs().done, file));
        processed.push(record);
        if (!record.ok) errors.push({ source: file, error: record.error });
        continue;
      }
      const result = await executeTask(task);
      record = {
        ok: result.ok !== false,
        source: file,
        task,
        result,
        relayAt: new Date().toISOString(),
      };
    } catch (e) {
      record = {
        ok: false,
        source: file,
        error: String(e?.message || e),
        relayAt: new Date().toISOString(),
      };
    }
    const out = writeOutbox(claimed, record);
    record.outbox = out;
    fs.renameSync(claimed, path.join(dirs().done, file));
    processed.push(record);
    if (!record.ok) errors.push({ source: file, error: record.error || record.result?.error });
  }
  return { green: true, light, processed, errors, remaining: listInbox().length };
}

/** 只查看不执行。 */
export function peekInbox() {
  ensureDirs();
  return listInbox().map((file) => {
    try {
      return { file, task: readJson(path.join(dirs().inbox, file)) };
    } catch (e) {
      return { file, error: String(e?.message || e) };
    }
  });
}

export function readOutbox() {
  ensureDirs();
  return fs.readdirSync(dirs().outbox)
    .filter((f) => f.toLowerCase().endsWith('.json'))
    .sort()
    .map((f) => {
      try { return { file: f, record: readJson(path.join(dirs().outbox, f)) }; }
      catch (e) { return { file: f, error: String(e?.message || e) }; }
    });
}
