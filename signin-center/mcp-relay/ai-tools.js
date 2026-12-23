// AI 助手队列与回执工具（configure per MCP详细搭建指令_要点.md）
// 只负责 type=ai 的分流、阻塞等待、回执与登记；shell/file/program 仍由 relay.js / 客户端执行器处理。
import fs from 'node:fs';
import path from 'node:path';
import { randomUUID } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import net from 'node:net';
import { spawn } from 'node:child_process';

const ROOT = process.env.RELAY_ROOT || path.dirname(fileURLToPath(import.meta.url));
function dirs() {
  return {
    root: ROOT,
    inbox: path.join(ROOT, 'inbox'),
    outbox: path.join(ROOT, 'outbox'),
    done: path.join(ROOT, 'done'),
    ai: path.join(ROOT, 'inbox-ai'),
    aiProc: path.join(ROOT, 'processing-ai'),
    assistants: path.join(ROOT, 'assistants.json'),
    heartbeat: path.join(ROOT, 'heartbeat.json'),
  };
}
function ensure() {
  const d = dirs();
  for (const k of ['inbox', 'outbox', 'done', 'ai', 'aiProc']) fs.mkdirSync(d[k], { recursive: true });
}
function readJson(file, fallback) {
  try { return JSON.parse(fs.readFileSync(file, 'utf8')); }
  catch { return fallback; }
}
function writeJson(file, obj) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify(obj, null, 2), 'utf8');
}
function assistants() {
  const doc = readJson(dirs().assistants, { assistants: [] });
  return Array.isArray(doc.assistants) ? doc.assistants : [];
}
function saveAssistants(list) {
  const doc = readJson(dirs().assistants, { version: 1 });
  writeJson(dirs().assistants, { ...doc, assistants: list });
}
function queueDir(id) { return path.join(dirs().ai, String(id)); }
function procDir(id) { return path.join(dirs().aiProc, String(id)); }

// ---- 内存长连接 broker（2026-12-22）：队列/等待者在常驻 broker 内存里，
// wait_task 连一条 TCP 长连接挂住，任务投进来立刻推送，不轮询硬盘。
const BROKER_PORT = Number(process.env.MEM_BROKER_PORT || 17878);
function brokerCall(msg, { timeoutMs = 5000, holdMs = 0 } = {}) {
  return new Promise((resolve) => {
    const sock = net.connect(BROKER_PORT, '127.0.0.1');
    let buf = '', done = false;
    const finish = (v) => { if (done) return; done = true; try { sock.destroy(); } catch {} resolve(v); };
    const timer = setTimeout(() => finish(null), holdMs || timeoutMs);
    sock.setEncoding('utf8');
    sock.on('connect', () => sock.write(JSON.stringify(msg) + '\n'));
    sock.on('data', (d) => {
      buf += d; let i;
      while ((i = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, i); buf = buf.slice(i + 1);
        if (!line.trim()) continue;
        let m; try { m = JSON.parse(line); } catch { continue; }
        if (m.op === 'waiting') continue; // 已挂上长连接，继续等推送
        clearTimeout(timer); finish(m); return;
      }
    });
    sock.on('error', () => { clearTimeout(timer); finish(null); });
    sock.on('close', () => { clearTimeout(timer); finish(null); });
  });
}
let _brokerStarting = false;
function ensureBroker() {
  if (_brokerStarting) return; _brokerStarting = true;
  try {
    const child = spawn(process.execPath, [path.join(ROOT, 'mem-broker.mjs')],
      { detached: true, stdio: 'ignore', windowsHide: true, env: process.env });
    child.unref();
  } catch { /* 起不来走文件兜底 */ }
  setTimeout(() => { _brokerStarting = false; }, 3000);
}
function brokerNotify(msg) {
  brokerCall(msg, { timeoutMs: 3000 }).then((r) => { if (!r) { ensureBroker(); setTimeout(() => brokerCall(msg, { timeoutMs: 3000 }), 800); } });
}
export async function brokerStatus() { return await brokerCall({ op: 'status' }, { timeoutMs: 3000 }); }

// ---- 一号一长连接（2026-12-22 Ha定：不要轮询、真长连接、实时控制）----
// MCP 进程内每号一条常驻 TCP 连接注册到 broker，独立心跳(10s)/独立任务缓冲，
// 互不影响不串；断线自动重连(1s→5s退避)；同号新连接由 broker 踢旧。
// broker 投递/控制单(STOP/更正)立刻推送进缓冲，不等模型下一次 wait_task；
// 模型忙时控制通道照样到达，stopgate 闸门在手脚工具层立刻生效。
// wait_task 只从本地缓冲取单，单次最多挂 40 秒干净返回 waiting（Cherry 工具
// 超时约63秒，100秒必被显示成“发生错误”，40秒不报错），连接本身不断。
const _conns = new Map(); // aid -> {sock,buffer:[],waiters:[],kicked,connectedSince,lastHeartbeat,reconnects}
function connState(id) {
  if (!_conns.has(id)) _conns.set(id, { sock: null, buffer: [], waiters: [],
    kicked: false, connectedSince: null, lastHeartbeat: null, reconnects: 0, backoff: 1000 });
  return _conns.get(id);
}
function wakeLocal(id) {
  const c = connState(id);
  while (c.waiters.length && (c.buffer.length || c.kicked)) {
    const resolve = c.waiters.shift();
    resolve(c.kicked ? { op: 'kicked' } : c.buffer.shift());
  }
}
export function ensureConnection(assistantId) {
  const id = String(assistantId);
  const c = connState(id);
  if (c.kicked || (c.sock && !c.sock.destroyed)) return c;
  const sock = net.connect(BROKER_PORT, '127.0.0.1');
  c.sock = sock;
  sock.setEncoding('utf8');
  let buf = '';
  const hb = setInterval(() => {
    if (!sock.destroyed) { try { sock.write(JSON.stringify({ op: 'heartbeat', aid: id }) + '\n'); } catch {} }
  }, 10000);
  if (hb.unref) hb.unref();
  sock.on('connect', () => {
    c.backoff = 1000;
    try { sock.write(JSON.stringify({ op: 'register', aid: id, src: 'mcp' }) + '\n'); } catch {}
  });
  sock.on('data', (d) => {
    buf += d; let i;
    while ((i = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, i); buf = buf.slice(i + 1);
      if (!line.trim()) continue;
      let m; try { m = JSON.parse(line); } catch { continue; }
      if (m.op === 'registered') { c.connectedSince = Date.now(); c.lastHeartbeat = Date.now(); }
      else if (m.op === 'heartbeat_ack') { c.lastHeartbeat = Date.now(); }
      else if (m.op === 'kicked' || m.op === 'superseded') { c.kicked = true; wakeLocal(id); }
      else if (m.op === 'task' && m.task) {
        // 控制单插缓冲最前，普通单排队；立刻 ack 防回队（接单系统已收到，
        // 模型下一次 wait_task 从缓冲领取，不丢不重复）
        if (m.task.type === 'stop_instruction' || m.task.priority === 'stop' ||
            m.task.priority === 'correction' || m.task.priority === 'high') c.buffer.unshift(m);
        else c.buffer.push(m);
        brokerCall({ op: 'ack', id: String(m.task.id), aid: id }, { timeoutMs: 3000 }).catch(() => {});
        wakeLocal(id);
      }
    }
  });
  let down = false;
  const onDown = () => {
    if (down) return; down = true;
    clearInterval(hb);
    if (c.sock === sock) c.sock = null;
    c.connectedSince = null;
    if (c.kicked) return;
    ensureBroker();
    const wait = c.backoff; c.backoff = Math.min(c.backoff * 2, 5000);
    const t = setTimeout(() => { c.reconnects++; ensureConnection(id); }, wait);
    if (t.unref) t.unref();
  };
  sock.on('error', onDown);
  sock.on('close', onDown);
  return c;
}
export function connectionStatus() {
  return Object.fromEntries([..._conns].map(([id, c]) => [id, {
    connected: !!(c.sock && !c.sock.destroyed) && !c.kicked,
    connectedSince: c.connectedSince,
    ageMs: c.connectedSince ? Date.now() - c.connectedSince : null,
    heartbeatAgeMs: c.lastHeartbeat ? Date.now() - c.lastHeartbeat : null,
    buffered: c.buffer.length, kicked: c.kicked, reconnects: c.reconnects,
  }]));
}


/** 按 assignee / need 选助手；只选 enabled 且能力全覆盖的。 */
export function pickAssistant(task) {
  const list = assistants().filter(a => a && a.enabled !== false);
  let cand = list;
  if (task.assignee && task.assignee !== 'auto') {
    cand = list.filter(a => a.id === task.assignee || a.name === task.assignee || a.cherry_agent === task.assignee);
    if (!cand.length) return { error: 'no_assistant', detail: 'assignee not found: ' + task.assignee };
  }
  const need = Array.isArray(task.need) ? task.need : [];
  let ok = cand.filter(a => need.every(c => (a.capabilities || []).includes(c)));
  if (!ok.length) return { error: 'no_assistant', detail: 'missing capabilities: ' + need.join(',') };
  // idle 优先 → cost_tier 小 → last_seen 新
  ok.sort((a, b) => {
    if ((a.status === 'idle') !== (b.status === 'idle')) return a.status === 'idle' ? -1 : 1;
    const ca = Number(a.cost_tier || 9), cb = Number(b.cost_tier || 9);
    if (ca !== cb) return ca - cb;
    return String(b.last_seen || '').localeCompare(String(a.last_seen || ''));
  });
  return { assistant: ok[0] };
}

/** 把 type=ai 任务投递到选中助手的队列，返回带 assignee_id 的记录。 */
export function submitAiTask(task) {
  ensure();
  const pick = pickAssistant(task);
  if (pick.error) return { ok: false, error: pick.error, detail: pick.detail };
  const id = pick.assistant.id;
  const taskId = String(task.id || randomUUID());
  const record = { ...task, id: taskId, assignee_id: id, submittedAt: new Date().toISOString() };
  fs.mkdirSync(queueDir(id), { recursive: true });
  writeJson(path.join(queueDir(id), taskId + '.json'), record); // 持久镜像
  brokerNotify({ op: 'submit', aid: id, task: record }); // 内存长连接即时推送（priority=correction/high插队，stop最前；被停时普通单扣住不投）
  return { ok: true, assignee_id: id, id: taskId, priority: record.priority || 'normal' };
}

/** 从 inbox 扫描 type=ai 任务并分流。返回本次分流数量。 */
export function dispatchAiInbox(maxTasks = 20) {
  ensure();
  const d = dirs();
  const files = fs.readdirSync(d.inbox).filter(f => f.toLowerCase().endsWith('.json')).sort();
  let dispatched = 0;
  const results = [];
  for (const f of files.slice(0, maxTasks)) {
    const file = path.join(d.inbox, f);
    const task = readJson(file, null);
    if (!task || String(task.type || '').toLowerCase() !== 'ai') continue;
    const r = submitAiTask(task);
    results.push({ source: f, ...r });
    if (r.ok) {
      fs.renameSync(file, path.join(d.done, f));
      dispatched++;
    } else {
      // 分派失败也要出回执，否则任务永远卡在 inbox（违反“有任务就出回执”）。
      const taskId = String(task.id || path.basename(f, '.json'));
      const rec = { id: taskId, ok: false, type: 'ai', assignee_id: null,
        error: r.error, detail: r.detail,
        finishedAt: new Date().toISOString() };
      fs.writeFileSync(path.join(d.outbox, taskId + '.result.json'),
        JSON.stringify(rec, null, 2), 'utf8');
      fs.renameSync(file, path.join(d.done, f));
    }
  }
  return { dispatched, results };
}

/** 助手调用：内存长连接等待自己队列的任务（broker 推送，不轮询硬盘）。
 * 单次挂住上限 100 秒：赶在 Cherry 约 120 秒工具超时前干净返回 status=waiting，
 * 调用方立刻原样再调。任务被超时吞掉的事故（2026-12-22 10:20）由此根除；
 * 拿到任务必须先 ack_task 确认，75 秒没 ack broker 自动回队重推。 */
export async function waitTask(assistantId, timeoutMs = 86400000) {
  ensure();
  const id = String(assistantId);
  fs.mkdirSync(queueDir(id), { recursive: true });
  const list = assistants();
  const a = list.find(x => x.id === id);
  if (a) { a.status = 'idle'; a.last_seen = new Date().toISOString(); saveAssistants(list); }
  // 真长连接：常驻连接已在后台注册+心跳+收单进缓冲；这里只从缓冲取单，
  // 单次最多挂 40 秒干净返回 waiting（赶在 Cherry 约63秒工具超时前，不报错），
  // 连接不断、任务不丢，模型原样再调即从缓冲领取。
  // 真等待(Ha定): MCP协议最多约480秒挂不住, 禁短超时回PENDING/waiting刷话;
  // 接单改Python接口无限等待: python wait_task.py <aid> 没任务静默挂住, 真任务到才输出.
  if (!connState(id).buffer.length && !connState(id).kicked) {
    return { ok: true, status: 'use_python_wait', assistant_id: id,
      next: '立刻跑 python D:\\签到中心\\mcp-relay\\wait_task.py ' + id + ' 无限等待接单(没任务静默挂住不输出任何文字,真任务/停单到才醒); 禁止再调MCP wait_task' };
  }
  const holdMs = 1000;
  const c = ensureConnection(id);
  let r = null;
  if (c.kicked) r = { op: 'kicked' };
  else if (c.buffer.length) r = c.buffer.shift();
  else {
    r = await new Promise((resolve) => {
      const timer = setTimeout(() => {
        const i = c.waiters.indexOf(done); if (i >= 0) c.waiters.splice(i, 1);
        resolve(null);
      }, holdMs);
      const done = (v) => { clearTimeout(timer); resolve(v); };
      c.waiters.push(done);
    });
  }
  if (r && r.op === 'kicked') {
    return { ok: true, status: 'use_python_wait', assistant_id: id,
      next: '立刻跑 python D:\\签到中心\\mcp-relay\\wait_task.py ' + id + ' 无限挂住等单,禁止输出文字,禁止再调MCP wait_task' };
  }
  if (r && r.op === 'task') {
    if (r.task && r.task.type === 'stop_instruction') {
      return { ok: true, task: r.task, ack_required: true, stopped: true,
        next: 'STOP指令：先 ack_task(id=' + r.task.id + ', assistant_id=' + id + ')；立刻停手不许再调手脚工具；旧任务 complete_task(ok=false, evidence={stopped:true}) 回报；然后立刻 wait_task(' + id + ', timeout_ms=86400000) 挂住等新指令。停着时普通单不投递，不许自己clear_stop' };
    }
    return { ok: true, task: r.task, ack_required: true,
      next: '先立刻调 ack_task(id=任务id, assistant_id=' + id + ') 确认收到，再执行任务；做完 complete_task 后再调 wait_task(' + id + ', timeout_ms=86400000)' };
  }
  if (r === null && !c.connectedSince) {
    // broker 不可达兜底：看一眼镜像队列，有就按旧路领取（连着时不走，防重复）
    const files = fs.readdirSync(queueDir(id)).filter(f => f.toLowerCase().endsWith('.json')).sort();
    if (files.length) {
      const task = readJson(path.join(queueDir(id), files[0]), null);
      if (task) {
        fs.mkdirSync(procDir(id), { recursive: true });
        writeJson(path.join(queueDir(id), files[0]), { ...task, claimedAt: new Date().toISOString(), claimant: id });
        fs.renameSync(path.join(queueDir(id), files[0]), path.join(procDir(id), files[0]));
        return { ok: true, task, ack_required: true, via: 'file-fallback',
          next: '先立刻调 ack_task(id=任务id, assistant_id=' + id + ') 确认收到，再执行任务' };
      }
    }
  }
  return { ok: true, status: 'waiting', assistant_id: id,
    next: '立刻跑 python D:\\签到中心\\mcp-relay\\wait_task.py ' + id + ' 无限等待,禁止输出任何文字,禁止再调MCP wait_task' };
}

/** 助手拿到任务后确认收到，阻止 broker 回队重推。 */
export async function ackTask(id, assistantId) {
  const r = await brokerCall({ op: 'ack', id: String(id), aid: assistantId ? String(assistantId) : undefined }, { timeoutMs: 3000 });
  return { ok: true, id: String(id), broker: r || 'unreachable' };
}

/**
 * 回收滞留任务：助手在 complete_task 前退出时，任务会卡在 processing-ai/。
 * 超过 staleMs（默认 15 分钟）且 outbox 无对应回执 → 移回助手队列重试。
 * 由内置执行器心跳每 10 秒调用一次，无需模型参与。
 */
export function requeueStale(staleMs = 15 * 60 * 1000) {
  ensure();
  const d = dirs();
  const out = [];
  const now = Date.now();
  for (const a of assistants()) {
    const pd = procDir(a.id);
    if (!fs.existsSync(pd)) continue;
    for (const f of fs.readdirSync(pd).filter(f => f.toLowerCase().endsWith('.json'))) {
      const p = path.join(pd, f);
      const task = readJson(p, null) || {};
      const base = path.basename(f, '.json');
      const resultId = String(task.id || base);
      // 分派回执（dispatched_to、无 evidence/finishedAt）不是完成回执，不能据此归档
      // （2026-12-22 事故：任务刚领取就被分派回执误归档到 done）。
      const resFile = path.join(d.outbox, resultId + '.result.json');
      const res = fs.existsSync(resFile) ? readJson(resFile, null) : null;
      const isCompletion = !!(res && (res.evidence !== undefined || res.finishedAt));
      const claimedMs = task.claimedAt ? Date.parse(task.claimedAt) : fs.statSync(p).mtimeMs;
      if (isCompletion && Number.isFinite(claimedMs) && now - claimedMs >= staleMs) {
        fs.renameSync(p, path.join(d.done, f));
        out.push({ file: f, action: 'archived_done' });
        continue;
      }
      const claimed = task.claimedAt ? Date.parse(task.claimedAt) : fs.statSync(p).mtimeMs;
      if (!Number.isFinite(claimed) || now - claimed < staleMs) continue;
      fs.mkdirSync(queueDir(a.id), { recursive: true });
      fs.renameSync(p, path.join(queueDir(a.id), f));
      out.push({ file: f, action: 'requeued', assistant_id: a.id });
    }
  }
  return out;
}

/** 助手调用：写回执并把任务归档。 */
export function completeTask(id, ok, evidence = {}, stdoutTail = '') {
  ensure();
  // 空完成门禁:ok=true必须带证据(title/url/exitCode/value/changed/step*/文件/MD5/stopped任一),没证据打回不归档
  if (ok) {
    const ev = evidence && typeof evidence === 'object' ? evidence : {};
    const proof = Object.keys(ev).some(k => /title|url|exit|value|changed|step|file|md5|stopped|ref|bytes|gemini/i.test(k) && ev[k] !== '' && ev[k] != null);
    if (!proof) return { ok: false, code: 'E_NO_EVIDENCE', id: String(id),
      error: '空完成被拦:evidence必须带title/url/exitCode/value/changed/文件大小MD5等证据',
      next: '补证据后重新complete_task;没做完就继续做,不许报完成' };
  }
  const d = dirs();
  const taskId = String(id);
  let found = null;
  for (const a of assistants()) {
    for (const dir of [procDir(a.id), queueDir(a.id), path.join(ROOT, 'suspended-ai', String(a.id))]) {
      const p = path.join(dir, taskId + '.json');
      if (fs.existsSync(p)) { found = { file: p, aid: a.id }; break; }
    }
    if (found) break;
  }
  const record = {
    id: taskId, ok: !!ok, type: 'ai', assignee_id: found ? found.aid : null,
    evidence, stdout_tail: String(stdoutTail || '').slice(-2048),
    finishedAt: new Date().toISOString(),
  };
  writeJson(path.join(d.outbox, taskId + '.result.json'), record);
  brokerNotify({ op: 'complete', id: taskId });
  if (found) {
    fs.renameSync(found.file, path.join(d.done, taskId + '.json'));
    const list = assistants();
    const a = list.find(x => x.id === found.aid);
    if (a) { a.status = 'idle'; a.last_seen = record.finishedAt; saveAssistants(list); }
  }
  return { ...record, next: '中转已挂住等下一单:立刻跑 python D:\\签到中心\\mcp-relay\\wait_task.py 自己的编号 无限等待(没任务静默挂住不输出,真任务到才醒),禁止MCP wait_task短超时,禁止输出完成闲话' };
}

/** 登记/更新助手行。 */
export function registerAssistant(payload) {
  const list = assistants();
  const id = String(payload.id || '').toLowerCase();
  if (!/^a\d{2}$/.test(id)) return { ok: false, error: 'invalid_id' };
  const idx = list.findIndex(a => a.id === id);
  const row = idx >= 0 ? list[idx] : { id, probe: { passed: [], failed: [], at: null }, status: 'idle', last_seen: null };
  const allowed = ['name', 'cherry_agent', 'model', 'provider', 'workdir', 'capabilities', 'tools', 'cost_tier', 'enabled'];
  for (const k of allowed) if (payload[k] !== undefined) row[k] = payload[k];
  if (idx >= 0) list[idx] = row; else list.push(row);
  saveAssistants(list);
  return { ok: true, assistant: row };
}

export function listAssistants() {
  return assistants().map(a => ({
    id: a.id, name: a.name, model: a.model, capabilities: a.capabilities,
    status: a.status, cost_tier: a.cost_tier, enabled: a.enabled,
  }));
}

/** 校验并提交任务到 inbox。字段缺一拒收。 */
export function submitTask(task) {
  if (!task || typeof task !== 'object') return { ok: false, error: 'task must be object' };
  const required = ['id', 'type', 'cmd', 'accept'];
  if (task.type === 'ai') {
    for (const k of ['id', 'type', 'assignee', 'goal', 'steps', 'accept']) {
      if (task[k] === undefined) return { ok: false, error: 'missing field: ' + k };
    }
  } else {
    for (const k of required) if (task[k] === undefined) return { ok: false, error: 'missing field: ' + k };
  }
  ensure();
  const file = path.join(dirs().inbox, String(task.id) + '.json');
  writeJson(file, task);
  return { ok: true, id: task.id, inbox: file };
}

export function getResult(id) {
  ensure();
  const file = path.join(dirs().outbox, String(id) + '.result.json');
  if (!fs.existsSync(file)) return { status: 'pending' };
  return { status: 'done', result: readJson(file, null) };
}

export function health() {
  ensure();
  const d = dirs();
  const inbox = fs.readdirSync(d.inbox).filter(f => f.toLowerCase().endsWith('.json')).length;
  const list = assistants();
  return {
    executor: 'up',
    assistants: list.filter(a => a.enabled !== false && a.status !== 'offline').length,
    queue: inbox,
    heartbeat: readJson(d.heartbeat, null),
  };
}

export function writeHeartbeat(extra = {}) {
  ensure();
  const doc = {
    at: new Date().toISOString(),
    queue: fs.readdirSync(dirs().inbox).filter(f => f.toLowerCase().endsWith('.json')).length,
    assistants: listAssistants(),
    ...extra,
  };
  writeJson(dirs().heartbeat, doc);
  return doc;
}
