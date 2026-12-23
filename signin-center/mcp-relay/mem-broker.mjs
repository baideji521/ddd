#!/usr/bin/env node
// 内存长连接 broker（2026-12-22 Ha定：走内存长连接，不走硬盘轮询）
// 常驻进程在内存里持队列 + 等待者；wait_task 的 MCP 进程连一条 TCP 长连接挂住，
// 任务一投进来立刻内存推送，不轮询文件。文件 inbox-ai/processing-ai 只作持久镜像，
// broker 重启时从镜像恢复队列。领取后必须 ack_task 确认收到；75 秒没 ack 自动回队
// 重新推送，防止 Cherry 120 秒工具超时把任务吞掉（2026-12-22 10:20 事故根因）。
//
// 停手闸门（2026-12-22 Ha定：叫1号立刻停止就得立刻停止，实时）：
// - stopped 标志内存持有（stop-state.json 只作镜像，查标志不碰硬盘）。
// - stop_agent：设标志 + STOP 指令插队列最前 + 有等待者立刻内存推送；
//   停着期间普通任务一律不投递（更正单/旧单进不了手），wait 只领得到 STOP；
//   STOP 被 ack 后后续 wait 继续挂住（不投普通单），直到 clear_stop。
// - suspend_agent：队列+已领取单移入挂起区（suspended-ai/<aid>/ 镜像）不投递，
//   新单仍可投；resume_agent restore=true 才放回队列最前，false 留挂起区归档。
// - 优先投递：priority=stop/correction/high 的任务插队（STOP 最前，其次更正类）。
// - check_stop：MCP 工具层每次调用前查，内存回，约1ms。
// - 编号重复踢旧（2026-12-22 Ha定）：新窗口认领同一编号 wait 时，旧 wait 连接
//   立刻收到 op=kicked/code=STOPPED 并被断开停手，新连接接管队列，
//   任务只投最新那个，不串、不重复执行。
import net from 'node:net';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = process.env.RELAY_ROOT || path.dirname(fileURLToPath(import.meta.url));
const PORT = Number(process.env.MEM_BROKER_PORT || 17878);
const ACK_MS = Number(process.env.MEM_BROKER_ACK_MS || 75000);
const TASK_TTL_MS = Number(process.env.MEM_BROKER_TASK_TTL_MS || 600000); // 普通单10分钟未认领作废,STOP豁免
const completedIds = new Set(); const expiredIds = [];
const aiDir = (aid) => path.join(ROOT, 'inbox-ai', String(aid));
const procDir = (aid) => path.join(ROOT, 'processing-ai', String(aid));
const suspDir = (aid) => path.join(ROOT, 'suspended-ai', String(aid));
const STATE_FILE = path.join(ROOT, 'stop-state.json');
const readJson = (f) => { try { return JSON.parse(fs.readFileSync(f, 'utf8')); } catch { return null; } };
const writeJson = (f, o) => { fs.mkdirSync(path.dirname(f), { recursive: true }); fs.writeFileSync(f, JSON.stringify(o, null, 2), 'utf8'); };

const queues = new Map();    // aid -> [task]
const waiters = new Map();   // aid -> [socket]（旧 wait 一次性挂等，兼容）
const connections = new Map(); // aid -> {sock,since,lastHeartbeat,lastSeen} 一号一长连接常驻注册
const claimed = new Map();   // taskId -> {task, aid, at, acked, timer}
const stopped = new Map();   // aid -> {epoch, reason, by, at, stopTaskId, stopAcked}
const suspended = new Map(); // aid -> {reason, by, at, tasks:[task]}
const startedAt = Date.now();
let epochSeq = 0;

function q(aid) { if (!queues.has(aid)) queues.set(aid, []); return queues.get(aid); }
function w(aid) { if (!waiters.has(aid)) waiters.set(aid, []); return waiters.get(aid); }
function send(sock, obj) { try { sock.write(JSON.stringify(obj) + '\n'); return true; } catch { return false; } }
const isStopTask = (t) => !!t && (t.type === 'stop_instruction' || t.priority === 'stop');
const isPriority = (t) => !!t && ['stop', 'correction', 'high'].includes(String(t.priority || ''));

let _mirrorTimer = null;
function mirrorState() {
  // 异步镜像，不挡停手投递（内存标志才是权威，文件只为重启恢复）
  if (_mirrorTimer) return;
  _mirrorTimer = setTimeout(() => { _mirrorTimer = null; mirrorStateNow(); }, 5);
}
function mirrorStateNow() {
  try {
    writeJson(STATE_FILE, {
      stopped: Object.fromEntries([...stopped].map(([k, v]) => [k, { ...v }])),
      suspended: Object.fromEntries([...suspended].map(([k, v]) =>
        [k, { reason: v.reason, by: v.by, at: v.at, taskIds: v.tasks.map(t => String(t.id)) }])),
      epochSeq, savedAt: new Date().toISOString(),
    });
  } catch { /* 镜像失败不挡内存闸门 */ }
}
function mirrorClaim(aid, task) {
  const f = String(task.id) + '.json';
  try {
    fs.mkdirSync(procDir(aid), { recursive: true });
    writeJson(path.join(procDir(aid), f), { ...task, claimedAt: new Date().toISOString(), claimant: aid });
    fs.rmSync(path.join(aiDir(aid), f), { force: true });
  } catch { /* 镜像失败不挡内存投递 */ }
}
function mirrorRequeue(aid, task) {
  const f = String(task.id) + '.json';
  try {
    fs.mkdirSync(aiDir(aid), { recursive: true });
    const cur = readJson(path.join(procDir(aid), f)) || task;
    const { claimedAt, claimant, ackedAt, ...rest } = cur;
    writeJson(path.join(aiDir(aid), f), rest);
    fs.rmSync(path.join(procDir(aid), f), { force: true });
  } catch { /* 同上 */ }
}
function mirrorSuspend(aid, task) {
  const f = String(task.id) + '.json';
  try {
    fs.mkdirSync(suspDir(aid), { recursive: true });
    writeJson(path.join(suspDir(aid), f),
      { ...task, suspendedAt: new Date().toISOString(), suspendedFor: aid });
    fs.rmSync(path.join(aiDir(aid), f), { force: true });
    fs.rmSync(path.join(procDir(aid), f), { force: true });
  } catch { /* 同上 */ }
}

function connSock(aid) {
  const c = connections.get(aid);
  return c && !c.sock.destroyed ? c.sock : null;
}
function taskExpiry(t){ if(isStopTask(t)) return Infinity; const e=Number(t.expiresAt||0); if(e) return e; const base=Number(t._enqueuedAt||0)||Date.parse(t.submittedAt||'')||0; return base?base+TASK_TTL_MS:Infinity; }
function purgeExpired(aid){
  const now=Date.now(), queue=q(aid), gone=[];
  for(let i=queue.length-1;i>=0;i--){ if(taskExpiry(queue[i])<=now){ const [t]=queue.splice(i,1); gone.push(String(t.id)); expiredIds.push(String(t.id)); try{fs.rmSync(path.join(aiDir(aid),String(t.id)+'.json'),{force:true});}catch{} } }
  if(expiredIds.length>100) expiredIds.splice(0,expiredIds.length-100);
  return gone;
}
function deliver(aid) {
  purgeExpired(aid);
  const queue = q(aid), ws = w(aid);
  while (queue.length && (connSock(aid) || ws.length)) {
    // 停着：只投 STOP 指令，普通单/更正单/旧单全部扣住不投
    if (stopped.has(aid) && !isStopTask(queue[0])) return;
    // 常驻长连接优先：任务/控制单立刻推送进 MCP 缓冲，不等模型下一次 wait；
    // 无常驻连接才用旧一次性 wait socket（用完即弃）。
    const resident = connSock(aid);
    const sock = resident || ws.shift();
    if (sock.destroyed) continue;
    const task = queue.shift();
    const rec = { task, aid, at: Date.now(), acked: false, timer: null };
    rec.timer = setTimeout(() => {
      if (rec.acked || claimed.get(String(task.id)) !== rec) return;
      claimed.delete(String(task.id));
      if (isStopTask(task)) { q(aid).unshift(task); } // STOP 没ack回队最前重推
      else { mirrorRequeue(aid, task); insertQueue(aid, task); }
      deliver(aid);
    }, ACK_MS);
    claimed.set(String(task.id), rec);
    if (!isStopTask(task)) mirrorClaim(aid, task);
    if (!send(sock, { op: 'task', task, ack_required: true, ack_deadline_ms: ACK_MS,
      stopped: stopped.has(aid) })) {
      clearTimeout(rec.timer); claimed.delete(String(task.id));
      if (!isStopTask(task)) mirrorRequeue(aid, task);
      queue.unshift(task);
      return;
    }
  }
}
function insertQueue(aid, task) {
  const queue = q(aid);
  if (isStopTask(task)) { queue.unshift(task); return 0; }
  if (isPriority(task)) {
    // 插到普通单最前，但排在已有 STOP 之后
    let i = 0; while (i < queue.length && isStopTask(queue[i])) i++;
    queue.splice(i, 0, task); return i;
  }
  queue.push(task); return queue.length - 1;
}
function enqueue(aid, task) {
  const id = String(task.id);
  purgeExpired(aid);
  if (completedIds.has(id) || fs.existsSync(path.join(ROOT,'outbox',id+'.result.json'))) return { dup: true, completed: true };
  if (expiredIds.includes(id)) return { dup: true, expired: true };
  if (claimed.has(id) || q(aid).some(t => String(t.id) === id)) return { dup: true };
  if (!task._enqueuedAt) task._enqueuedAt = Date.now();
  if (!isStopTask(task) && taskExpiry(task) <= Date.now()) { expiredIds.push(id); return { dup:false, expired:true, delivered:false }; }
  const pos = insertQueue(aid, task);
  deliver(aid);
  return { dup: false, delivered: claimed.has(id), waiters: w(aid).length,
    connected: !!connSock(aid),
    queue: q(aid).length, position: pos, heldByStop: stopped.has(aid) && !isStopTask(task) };
}

function stopTaskFor(aid, rec) {
  return {
    id: rec.stopTaskId, type: 'stop_instruction', priority: 'stop', assignee: aid,
    assignee_id: aid, epoch: rec.epoch, submittedAt: new Date(rec.at).toISOString(),
    goal: 'STOP：Ha叫停，立刻停手',
    steps: [
      '立刻停止一切手脚动作（浏览器/桌面/命令/文件），不许再调手脚工具',
      '先 ack_task(id=' + rec.stopTaskId + ', assistant_id=' + aid + ') 确认收到STOP',
      '手上有已ack未完成的旧任务：complete_task(id=旧任务id, ok=false, evidence={stopped:true,epoch:' + rec.epoch + '}) 回报停手，不要继续做旧任务',
      '然后 wait_task(assistant_id=' + aid + ', timeout_ms=86400000) 挂住等新指令；停着期间普通单不会投递，只等Ha解除/新指令',
      '不许自己 clear_stop/resume，不许重开Ha关掉的浏览器',
    ],
    accept: 'ack STOP + 旧任务complete(ok=false,stopped) + 回到wait_task挂住；之后零手脚动作',
    reason: rec.reason || '',
  };
}
function doStop(aid, { reason = '', by = 'ha', suspend_queue = false } = {}) {
  aid = String(aid);
  let parked = [];
  if (suspend_queue) parked = doSuspend(aid, { reason: reason || 'stop', by }).parked;
  const prev = stopped.get(aid);
  const rec = { epoch: ++epochSeq, reason: String(reason || ''), by: String(by || 'ha'),
    at: Date.now(), stopTaskId: 'stop-' + aid + '-' + epochSeq, stopAcked: false };
  stopped.set(aid, rec);
  // 旧 STOP 单清掉，只留最新一轮
  const queue = q(aid);
  for (let i = queue.length - 1; i >= 0; i--) if (isStopTask(queue[i])) queue.splice(i, 1);
  const t0 = Date.now();
  const enq = enqueue(aid, stopTaskFor(aid, rec));
  mirrorState();
  return { op: 'stopped', aid, epoch: rec.epoch, stopTaskId: rec.stopTaskId,
    alreadyStopped: !!prev, deliveredToWaiter: enq.delivered, waiters: w(aid).length,
    queueHeld: q(aid).filter(t => !isStopTask(t)).map(t => String(t.id)),
    parked, pushMs: Date.now() - t0 };
}
function doClearStop(aid, { by = 'ha' } = {}) {
  aid = String(aid);
  const prev = stopped.get(aid) || null;
  stopped.delete(aid);
  const queue = q(aid);
  for (let i = queue.length - 1; i >= 0; i--) if (isStopTask(queue[i])) queue.splice(i, 1);
  mirrorState();
  deliver(aid); // 解除后扣住的普通单恢复投递（挂起区旧单不自动恢复）
  return { op: 'stop_cleared', aid, wasStopped: !!prev, epoch: prev ? prev.epoch : null,
    queue: q(aid).map(t => String(t.id)),
    suspendedHeld: suspended.has(aid) ? suspended.get(aid).tasks.map(t => String(t.id)) : [] };
}
function doSuspend(aid, { reason = '', by = 'ha' } = {}) {
  aid = String(aid);
  const cur = suspended.get(aid) || { reason: '', by, at: Date.now(), tasks: [] };
  const parked = [];
  const queue = q(aid);
  for (let i = queue.length - 1; i >= 0; i--) {
    if (isStopTask(queue[i])) continue;
    const [t] = queue.splice(i, 1);
    if (!cur.tasks.some(x => String(x.id) === String(t.id))) cur.tasks.push(t);
    mirrorSuspend(aid, t); parked.push(String(t.id));
  }
  for (const [id, rec] of [...claimed]) {
    if (rec.aid !== aid || isStopTask(rec.task)) continue;
    clearTimeout(rec.timer); claimed.delete(id);
    if (!cur.tasks.some(x => String(x.id) === id)) cur.tasks.push(rec.task);
    mirrorSuspend(aid, rec.task); parked.push(id);
  }
  cur.reason = String(reason || cur.reason || ''); cur.by = String(by || 'ha'); cur.at = Date.now();
  suspended.set(aid, cur);
  mirrorState();
  return { op: 'suspended', aid, parked,
    suspendedTotal: cur.tasks.map(t => String(t.id)), queueLeft: q(aid).map(t => String(t.id)) };
}
function doResume(aid, { by = 'ha', restore = false } = {}) {
  aid = String(aid);
  const cur = suspended.get(aid) || null;
  const held = cur ? cur.tasks.map(t => String(t.id)) : [];
  let restored = [];
  if (cur && restore) {
    // 放回队列最前（STOP 之后），镜像移回 inbox-ai
    const tasks = cur.tasks.splice(0);
    for (const t of [...tasks].reverse()) {
      try {
        fs.mkdirSync(aiDir(aid), { recursive: true });
        const { suspendedAt, suspendedFor, ...rest } = t;
        writeJson(path.join(aiDir(aid), String(t.id) + '.json'), rest);
        fs.rmSync(path.join(suspDir(aid), String(t.id) + '.json'), { force: true });
      } catch {}
      insertQueue(aid, t); restored.push(String(t.id));
    }
    restored.reverse();
  }
  if (cur && !cur.tasks.length) suspended.delete(aid);
  mirrorState();
  if (restored.length) deliver(aid);
  return { op: 'resumed', aid, restore: !!restore, restored,
    stillHeld: suspended.has(aid) ? suspended.get(aid).tasks.map(t => String(t.id)) : [],
    heldBefore: held };
}
function stopView(aid) {
  const s = stopped.get(String(aid));
  return { op: 'stop_status', aid: String(aid), stopped: !!s,
    epoch: s ? s.epoch : 0, reason: s ? s.reason : '', by: s ? s.by : '',
    stopAcked: s ? !!s.stopAcked : false,
    suspended: suspended.has(String(aid)),
    suspendedTasks: suspended.has(String(aid)) ? suspended.get(String(aid)).tasks.map(t => String(t.id)) : [],
    queue: q(String(aid)).map(t => String(t.id)) };
}

// 启动恢复：停手/挂起镜像 + 队列镜像进内存
try {
  const st = readJson(STATE_FILE);
  if (st) {
    epochSeq = Number(st.epochSeq || 0);
    for (const [aid, v] of Object.entries(st.stopped || {})) stopped.set(aid, v);
    for (const [aid, v] of Object.entries(st.suspended || {})) {
      const tasks = [];
      try {
        for (const f of fs.readdirSync(suspDir(aid)).filter(x => x.endsWith('.json')).sort()) {
          const t = readJson(path.join(suspDir(aid), f));
          if (t && t.id) tasks.push(t);
        }
      } catch {}
      suspended.set(aid, { reason: v.reason || '', by: v.by || '', at: v.at || Date.now(), tasks });
    }
  }
} catch { /* 无镜像就空起 */ }
try {
  for (const aid of fs.readdirSync(path.join(ROOT, 'inbox-ai'))) {
    const dir = aiDir(aid);
    if (!fs.statSync(dir).isDirectory()) continue;
    for (const f of fs.readdirSync(dir).filter(x => x.endsWith('.json')).sort()) {
      const t = readJson(path.join(dir, f));
      if (t && t.id) insertQueue(aid, t);
    }
  }
} catch { /* 无镜像就空起 */ }
for (const aid of [...queues.keys()]) purgeExpired(aid);
// 停着恢复时把 STOP 指令重新放队首，等 agent 下次 wait 领
for (const [aid, rec] of stopped) {
  if (!q(aid).some(t => isStopTask(t))) insertQueue(aid, stopTaskFor(aid, rec));
}

// 兜底唤醒：旧路径直接写 inbox-ai 文件时，broker 看到就进内存推送（投递仍走长连接）
const watched = new Set();
function watchAid(aid) {
  if (watched.has(aid)) return; watched.add(aid);
  try {
    fs.mkdirSync(aiDir(aid), { recursive: true });
    fs.watch(aiDir(aid), () => {
      try {
        for (const f of fs.readdirSync(aiDir(aid)).filter(x => x.endsWith('.json')).sort()) {
          const t = readJson(path.join(aiDir(aid), f));
          if (t && t.id) enqueue(aid, t);
        }
      } catch { /* 忽略瞬时错误 */ }
    });
  } catch { /* watch 失败不挡主路 */ }
}
try { for (const aid of fs.readdirSync(path.join(ROOT, 'inbox-ai'))) watchAid(aid); } catch {}

const server = net.createServer((sock) => {
  sock.setEncoding('utf8');
  let buf = '', waiterAid = null, connAid = null;
  sock.on('data', (d) => {
    buf += d; let i;
    while ((i = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, i); buf = buf.slice(i + 1);
      if (!line.trim()) continue;
      let m; try { m = JSON.parse(line); } catch { continue; }
      const reply = (obj) => send(sock, m.reqId != null ? { ...obj, reqId: m.reqId } : obj);
      if (m.op === 'register' && m.aid) {
        // 一号一长连接：MCP 进程内每号一条常驻连接注册，独立心跳/队列，互不影响。
        // 同号新连接踢旧连接+旧 wait，任务只投最新连接，不串。
        connAid = String(m.aid); watchAid(connAid);
        const src = String(m.src || 'mcp'); // hang=Python挂住接口, mcp=MCP常驻; 两接口分开互不踢(Ha定)
        const old = connections.get(connAid);
        if (old && old.sock !== sock && !old.sock.destroyed) {
          if (src === 'mcp' && old.src === 'hang') {
            // 挂住接口优先: MCP常驻只作次级, 不踢挂住, 任务只投挂住接口
            send(sock, { op: 'registered', aid: connAid, secondary: true, queue: q(connAid).length,
              stopped: stopped.has(connAid), at: Date.now() });
            break;
          }
          if (src === 'hang' && old.src !== 'hang') {
            // 挂住接管: 静默 supersede MCP常驻, 不发kicked/STOPPED刷屏
            send(old.sock, { op: 'superseded', aid: connAid });
            try { old.sock.destroy(); } catch {}
          } else {
            send(old.sock, { op: 'kicked', code: 'STOPPED', kicked: true, aid: connAid,
              error: 'STOPPED: 编号 ' + connAid + ' 已被新连接认领，你已被踢掉，立刻停手。',
              next: '立刻停手，不许重新wait抢编号，等Ha新指令' });
            try { old.sock.destroy(); } catch {}
          }
        }
        for (const oldW of w(connAid).splice(0)) {
          if (oldW !== sock && !oldW.destroyed) {
            send(oldW, { op: 'kicked', code: 'STOPPED', kicked: true, aid: connAid,
              error: 'STOPPED: 编号 ' + connAid + ' 已被新连接认领，你已被踢掉，立刻停手。',
              next: '立刻停手，不许重新wait抢编号，等Ha新指令' });
            try { oldW.destroy(); } catch {}
          }
        }
        const now = Date.now();
        connections.set(connAid, { sock, src, since: now, lastHeartbeat: now, lastSeen: now });
        send(sock, { op: 'registered', aid: connAid, queue: q(connAid).length,
          stopped: stopped.has(connAid), at: now });
        deliver(connAid); // 队列里扣着的单立刻推送进 MCP 缓冲
      } else if (m.op === 'heartbeat' && m.aid) {
        const c = connections.get(String(m.aid));
        if (c && c.sock === sock) { c.lastHeartbeat = Date.now(); c.lastSeen = Date.now(); }
        send(sock, { op: 'heartbeat_ack', aid: String(m.aid), at: Date.now() });
      } else if (m.op === 'wait' && m.aid) {
        waiterAid = String(m.aid); watchAid(waiterAid);
        // 编号重复踢旧：同编号已有 wait 连接 = 旧窗口，立刻踢掉停手，
        // 新连接接管队列，任务只投最新那个。
        for (const old of w(waiterAid).splice(0)) {
          if (old !== sock && !old.destroyed) {
            send(old, { op: 'kicked', code: 'STOPPED', kicked: true, aid: waiterAid,
              error: 'STOPPED: 编号 ' + waiterAid + ' 已被新窗口认领，你已被踢掉，立刻停手。不要再 wait_task、不要再调手脚工具，任务由新窗口接管。',
              next: '立刻停手，不许重新wait抢编号，等Ha新指令' });
            try { old.destroy(); } catch {}
          }
        }
        w(waiterAid).push(sock);
        send(sock, { op: 'waiting', aid: waiterAid, queue: q(waiterAid).length,
          stopped: stopped.has(waiterAid) });
        deliver(waiterAid);
      } else if (m.op === 'submit' && m.aid && m.task && m.task.id) {
        watchAid(String(m.aid));
        reply({ op: 'submitted', id: String(m.task.id), ...enqueue(String(m.aid), m.task) });
      } else if (m.op === 'ack' && m.id) {
        const rec = claimed.get(String(m.id));
        if (rec) {
          rec.acked = true; clearTimeout(rec.timer);
          if (isStopTask(rec.task)) {
            const s = stopped.get(rec.aid);
            if (s && s.stopTaskId === String(m.id)) { s.stopAcked = true; mirrorState(); }
            claimed.delete(String(m.id));
          } else {
            try {
              const f = path.join(procDir(rec.aid), String(m.id) + '.json');
              const cur = readJson(f);
              if (cur) writeJson(f, { ...cur, ackedAt: new Date().toISOString() });
            } catch {}
          }
        }
        reply({ op: 'acked', id: String(m.id), found: !!rec });
      } else if (m.op === 'complete' && m.id) {
        const rec = claimed.get(String(m.id));
        if (rec) { clearTimeout(rec.timer); claimed.delete(String(m.id)); } completedIds.add(String(m.id));
        reply({ op: 'completed', id: String(m.id), found: !!rec });
      } else if (m.op === 'stop_agent' && m.aid) {
        watchAid(String(m.aid));
        reply(doStop(m.aid, m));
      } else if (m.op === 'clear_stop' && m.aid) {
        reply(doClearStop(m.aid, m));
      } else if (m.op === 'suspend_agent' && m.aid) {
        reply(doSuspend(m.aid, m));
      } else if (m.op === 'resume_agent' && m.aid) {
        reply(doResume(m.aid, m));
      } else if (m.op === 'check_stop' && m.aid) {
        reply(stopView(m.aid));
      } else if (m.op === 'stop_status') {
        reply({ op: 'stop_status_all',
          stopped: Object.fromEntries([...stopped].map(([k, v]) =>
            [k, { epoch: v.epoch, reason: v.reason, stopAcked: !!v.stopAcked }])),
          suspended: Object.fromEntries([...suspended].map(([k, v]) =>
            [k, v.tasks.map(t => String(t.id))])) });
      } else if (m.op === 'status') {
        reply({
          op: 'status', pid: process.pid, port: PORT, uptimeMs: Date.now() - startedAt,
          queues: Object.fromEntries([...queues].map(([k, v]) => [k, v.length])),
          waiters: Object.fromEntries([...waiters].map(([k, v]) => [k, v.filter(s => !s.destroyed).length])),
          connections: Object.fromEntries([...connections]
            .filter(([, c]) => !c.sock.destroyed)
            .map(([k, c]) => [k, { since: c.since, ageMs: Date.now() - c.since,
              lastHeartbeat: c.lastHeartbeat, heartbeatAgeMs: Date.now() - c.lastHeartbeat }])),
          claimed: [...claimed.values()].map(r => ({ id: String(r.task.id), aid: r.aid, acked: r.acked, ageMs: Date.now() - r.at })),
          stopped: Object.fromEntries([...stopped].map(([k, v]) => [k, v.epoch])),
          suspended: Object.fromEntries([...suspended].map(([k, v]) => [k, v.tasks.length])),
          expired: expiredIds.slice(-20), completedCount: completedIds.size, taskTtlMs: TASK_TTL_MS,
        });
      } else if (m.op === 'purge_suspended' && m.aid) {
        const aid=String(m.aid), cur=suspended.get(aid), ids=cur?cur.tasks.map(t=>String(t.id)):[];
        for(const id of ids){ try{fs.rmSync(path.join(suspDir(aid),id+'.json'),{force:true});}catch{} expiredIds.push(id); }
        suspended.delete(aid); mirrorState();
        reply({op:'purged_suspended',aid,purged:ids});
      } else if (m.op === 'purge_queue' && m.aid) {
        const aid=String(m.aid), ids=q(aid).filter(t=>!isStopTask(t)).map(t=>String(t.id));
        for(const id of ids){ try{fs.rmSync(path.join(aiDir(aid),id+'.json'),{force:true});}catch{} expiredIds.push(id); }
        queues.set(aid,q(aid).filter(t=>isStopTask(t)));
        reply({op:'purged_queue',aid,purged:ids});
      } else if (m.op === 'ping') {
        reply({ op: 'pong', pid: process.pid });
      }
    }
  });
  const drop = () => {
    if (waiterAid) {
      const ws = w(waiterAid); const i = ws.indexOf(sock);
      if (i >= 0) ws.splice(i, 1);
    }
    if (connAid) {
      const c = connections.get(connAid);
      if (c && c.sock === sock) connections.delete(connAid);
    }
  };
  sock.on('close', drop); sock.on('error', drop);
});
server.on('error', (e) => { process.stderr.write('[mem-broker] ' + e.message + '\n'); process.exit(1); });
server.listen(PORT, '127.0.0.1', () => {
  process.stderr.write(`[mem-broker] pid=${process.pid} listening 127.0.0.1:${PORT} queues=` +
    JSON.stringify(Object.fromEntries([...queues].map(([k, v]) => [k, v.length]))) +
    ' stopped=' + JSON.stringify([...stopped.keys()]) + '\n');
});
