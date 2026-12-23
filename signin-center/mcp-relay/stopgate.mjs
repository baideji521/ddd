// 停手闸门共享客户端（2026-12-22 Ha定：叫停必须实时，不等1号脑子）
// 权威两处：mem-broker 内存标志（管队列/STOP投递）+ hub 内存标志（管手脚动作）。
// 本客户端每次工具调用前查 broker（常驻TCP长连接，内存查，约1-3ms）；
// broker 不可达/旧版无此 op 时退 hub HTTP 查；两处都查不到时用上次缓存：
// 缓存里是停着的就继续拦（宁可拦错不可放行），没缓存才放行并记日志。
import net from 'node:net';
import http from 'node:http';

const BROKER_PORT = Number(process.env.MEM_BROKER_PORT || 17878);
const HUB_PORT = Number(process.env.HUB_PORT || 17701);
const log = (...a) => { try { process.stderr.write('[stopgate] ' + a.join(' ') + '\n'); } catch {} };

// ---- broker 常驻连接 ----
let sock = null, buf = '', seq = 0;
const pending = new Map(); // reqId -> {resolve, timer}
let brokerDownUntil = 0;
function brokerConnect() {
  if (sock && !sock.destroyed) return sock;
  buf = '';
  sock = net.connect(BROKER_PORT, '127.0.0.1');
  sock.setEncoding('utf8');
  sock.on('data', (d) => {
    buf += d; let i;
    while ((i = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, i); buf = buf.slice(i + 1);
      if (!line.trim()) continue;
      let m; try { m = JSON.parse(line); } catch { continue; }
      const p = m.reqId != null ? pending.get(String(m.reqId)) : null;
      if (p) { pending.delete(String(m.reqId)); clearTimeout(p.timer); p.resolve(m); }
    }
  });
  const drop = () => {
    for (const [, p] of pending) { clearTimeout(p.timer); p.resolve(null); }
    pending.clear();
    if (sock) { try { sock.destroy(); } catch {} sock = null; }
  };
  sock.on('error', drop); sock.on('close', drop);
  return sock;
}
export function brokerOp(msg, timeoutMs = 300) {
  return new Promise((resolve) => {
    if (Date.now() < brokerDownUntil && msg.op === 'check_stop') return resolve(null);
    const reqId = 'sg' + (++seq) + '-' + process.pid;
    const timer = setTimeout(() => {
      pending.delete(reqId);
      if (msg.op === 'check_stop') brokerDownUntil = Date.now() + 2000; // 旧broker无此op，别每步等满超时
      resolve(null);
    }, timeoutMs);
    pending.set(reqId, { resolve, timer });
    try {
      const s = brokerConnect();
      const write = () => { try { s.write(JSON.stringify({ ...msg, reqId }) + '\n'); } catch { clearTimeout(timer); pending.delete(reqId); resolve(null); } };
      if (s.connecting) s.once('connect', write); else write();
    } catch { clearTimeout(timer); pending.delete(reqId); resolve(null); }
  });
}

// ---- hub HTTP（keepalive 复用）----
const hubAgent = new http.Agent({ keepAlive: true, maxSockets: 4 });
export function hubCmd(cmd, timeoutMs = 1500) {
  return new Promise((resolve) => {
    const body = JSON.stringify({ id: 'stopgate-' + Date.now() + '-' + (++seq), agent: 'stopgate', ...cmd });
    const req = http.request({ host: '127.0.0.1', port: HUB_PORT, path: '/cmd', method: 'POST',
      agent: hubAgent, timeout: timeoutMs,
      headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) } },
      (res) => { let d = ''; res.setEncoding('utf8'); res.on('data', (c) => d += c);
        res.on('end', () => { try { resolve(JSON.parse(d)); } catch { resolve(null); } }); });
    req.on('timeout', () => { req.destroy(); resolve(null); });
    req.on('error', () => resolve(null));
    req.end(body);
  });
}

// ---- 查停（工具调用前必查）----
const cache = new Map(); // aid -> {stopped, epoch, reason, suspended, at}
export async function checkAgent(aid) {
  const t0 = Date.now();
  const id = String(aid || '');
  let r = await brokerOp({ op: 'check_stop', aid: id }, 250);
  if (r && r.op === 'stop_status') {
    const v = { stopped: !!r.stopped, epoch: r.epoch || 0, reason: r.reason || '',
      suspended: !!r.suspended, via: 'broker', gateMs: Date.now() - t0, agent_id: id };
    cache.set(id, { ...v, at: Date.now() });
    return v;
  }
  const h = await hubCmd({ kind: 'stopgate', tool: 'check', args: { agent_id: id } }, 600);
  if (h && h.ok) {
    const v = { stopped: !!h.stopped, epoch: h.epoch || 0, reason: h.reason || '',
      suspended: !!h.suspended, via: 'hub', gateMs: Date.now() - t0, agent_id: id };
    cache.set(id, { ...v, at: Date.now() });
    return v;
  }
  const c = cache.get(id);
  if (c && c.stopped) {
    log('broker+hub都查不到，缓存显示', id, '停着，继续拦');
    return { ...c, via: 'cache', gateMs: Date.now() - t0, agent_id: id };
  }
  log('broker+hub都查不到且无停缓存，放行', id);
  return { stopped: false, epoch: 0, reason: '', suspended: false, via: 'none-failopen',
    gateMs: Date.now() - t0, agent_id: id };
}

export function stoppedError(tool, chk) {
  return { ok: false, code: 'STOPPED', errorCode: 'STOPPED', stopped: true,
    error: 'STOPPED: Ha已叫停 ' + chk.agent_id + (chk.reason ? '（' + chk.reason + '）' : '') +
      '，立刻停手、回去wait_task等新指令。不许再调任何手脚工具，不许自己clear_stop/resume。' +
      '手上有已ack的任务：complete_task(ok=false, evidence={stopped:true,epoch:' + (chk.epoch || 0) + '}) 回报后立刻 wait_task 挂住。',
    tool, agent_id: chk.agent_id, epoch: chk.epoch || 0, gateMs: chk.gateMs, via: chk.via,
    next: '立刻停手 → complete_task(ok=false,evidence含stopped) → wait_task(自己的id, timeout_ms=86400000) 等新指令' };
}

// ---- 发停/解除/挂起（两处都写，哪处活着哪处立刻生效）----
export async function stopAgent(aid, { reason = '', by = 'ha', suspendQueue = false, blockUnknown = false } = {}) {
  const t0 = Date.now();
  const [b, h] = await Promise.all([
    brokerOp({ op: 'stop_agent', aid: String(aid), reason, by, suspend_queue: !!suspendQueue }, 1500),
    hubCmd({ kind: 'stopgate', tool: 'stop_agent',
      args: { agent_id: String(aid), reason, by, block_unknown: !!blockUnknown, suspend_queue: !!suspendQueue } }, 5000),
  ]);
  cache.set(String(aid), { stopped: true, epoch: (b && b.epoch) || (h && h.epoch) || 0, reason, at: Date.now() });
  return { ok: !!(b || h), code: (b || h) ? 'OK' : 'E3001', agent_id: String(aid),
    broker: b || 'unreachable', hub: h || 'unreachable', ms: Date.now() - t0,
    note: 'broker管队列/STOP投递，hub管手脚动作；任一回OK即该层已停，两层都OK才算全停' };
}
export async function clearStop(aid, { by = 'ha' } = {}) {
  const t0 = Date.now();
  const [b, h] = await Promise.all([
    brokerOp({ op: 'clear_stop', aid: String(aid), by }, 1500),
    hubCmd({ kind: 'stopgate', tool: 'clear_stop', args: { agent_id: String(aid), by } }, 5000),
  ]);
  cache.set(String(aid), { stopped: false, epoch: 0, reason: '', at: Date.now() });
  return { ok: !!(b || h), code: (b || h) ? 'OK' : 'E3001', agent_id: String(aid),
    broker: b || 'unreachable', hub: h || 'unreachable', ms: Date.now() - t0,
    note: '解除停手；被挂起(suspend)的旧单不会自动恢复，要resume_agent restore=true才回队列' };
}
export async function suspendAgent(aid, { reason = '', by = 'ha' } = {}) {
  const t0 = Date.now();
  const [b, h] = await Promise.all([
    brokerOp({ op: 'suspend_agent', aid: String(aid), reason, by }, 1500),
    hubCmd({ kind: 'stopgate', tool: 'suspend_agent', args: { agent_id: String(aid), reason, by } }, 5000),
  ]);
  return { ok: !!(b || h), code: (b || h) ? 'OK' : 'E3001', agent_id: String(aid),
    broker: b || 'unreachable', hub: h || 'unreachable', ms: Date.now() - t0,
    note: '队列+已领取单移入挂起区不投递；新单仍可投（要连新单也挡用stop_agent）' };
}
export async function resumeAgent(aid, { by = 'ha', restore = false } = {}) {
  const t0 = Date.now();
  const [b, h] = await Promise.all([
    brokerOp({ op: 'resume_agent', aid: String(aid), by, restore: !!restore }, 1500),
    hubCmd({ kind: 'stopgate', tool: 'resume_agent', args: { agent_id: String(aid), by, restore: !!restore } }, 5000),
  ]);
  return { ok: !!(b || h), code: (b || h) ? 'OK' : 'E3001', agent_id: String(aid),
    broker: b || 'unreachable', hub: h || 'unreachable', ms: Date.now() - t0,
    note: restore ? '挂起旧单已放回队列最前' : '挂起旧单不恢复，留在挂起区归档' };
}
export async function stopStatus(aid) {
  const [b, h] = await Promise.all([
    brokerOp(aid ? { op: 'check_stop', aid: String(aid) } : { op: 'stop_status' }, 1000),
    hubCmd({ kind: 'stopgate', tool: aid ? 'check' : 'status', args: aid ? { agent_id: String(aid) } : {} }, 2000),
  ]);
  return { ok: !!(b || h), agent_id: aid ? String(aid) : null,
    broker: b || 'unreachable', hub: h || 'unreachable' };
}
