// 任务会话托管（Muse 第 2 项，2026-12-19）：把「一个浏览器任务」的状态落盘。
// 设计要点（来自 Muse）：
//   - 小桥只做会话托管、不做规划器；会话存 mcp-bridge/.data/sessions.json（原子写 + TTL）
//   - 带 taskId 的工具调用先校验浏览器 / 标签页一致；同一标签同时只允许一个 active 任务
//   - stepLog 只留最近 50 条：工具名、成功与否、errorCode、URL、标题、时间
//     —— 不存页面全文、输入内容或密钥
//   - lastSnapshot 只存 {generation, tabId, url, takenAt}，不存 ref 表
//   - 小桥重启后，原来的 active 任务标为 interrupted（AI 用 task_resume 续）
import fs from "node:fs";
import path from "node:path";

export const TASK_STATUSES = ["active", "waiting_user", "interrupted", "completed", "failed", "abandoned"];
export const MAX_STEPS = 50;
export const DEFAULT_TTL_MS = 24 * 60 * 60 * 1000;

let seq = 0;
export function newTaskId(now = Date.now()) {
  seq = (seq + 1) % 1000;
  return `T-${now.toString(36)}-${seq.toString(36)}`;
}

/** stepLog 只留最后 MAX_STEPS 条。 */
export function trimSteps(steps) {
  if (!Array.isArray(steps)) return [];
  return steps.length > MAX_STEPS ? steps.slice(steps.length - MAX_STEPS) : steps;
}

/** 一条步骤摘要：只留元信息，绝不留页面文本 / 输入内容。 */
export function summarizeStep({ tool = "", ok = true, errorCode = "", url = "", title = "", ts = Date.now() } = {}) {
  return {
    tool: String(tool).slice(0, 40),
    ok: Boolean(ok),
    ...(errorCode ? { errorCode: String(errorCode).slice(0, 40) } : {}),
    url: String(url || "").slice(0, 300),
    title: String(title || "").slice(0, 120),
    ts,
  };
}

/** 带 taskId 调用时的一致性校验：浏览器/标签必须与会话一致。返回 null=通过，否则返回错误字符串。 */
export function validateTaskUse(task, { browserId, tabId } = {}) {
  if (!task) return "找不到这个 taskId（可能已过期被清理）；先 task_start 或 task_status 查一下";
  if (!TASK_STATUSES.includes(task.status)) return `任务状态异常：${task.status}`;
  if (task.status === "completed" || task.status === "abandoned" || task.status === "failed") {
    const zh = { completed: "已完成", abandoned: "已放弃", failed: "已失败" }[task.status];
    return `任务${zh}，不能再操作；要接着干请新建任务`;
  }
  if (browserId && task.browserId && browserId !== task.browserId) {
    return `这个任务属于浏览器 ${task.browserId}，不是 ${browserId}（防串台）`;
  }
  if (tabId != null && task.tabId != null && tabId !== task.tabId) {
    return `这个任务锁定在标签 ${task.tabId}，不是 ${tabId}（防串台）；换标签请新建任务`;
  }
  return null;
}

export class TaskStore {
  constructor({ file = "", now = () => Date.now(), ttlMs = DEFAULT_TTL_MS } = {}) {
    this.file = file;
    this.now = now;
    this.ttlMs = ttlMs;
    this.tasks = new Map();
    // ChatGPT 评审 #2：原子写 ≠ 并发安全。改文件前先看磁盘上的版本号（revision）是不是我以为的那个 ——
    // 不是的话说明另一个进程/实例改过，重新读一遍再改（CAS），而不是把别人的更新覆盖掉。
    this.revision = 0;
    this._queue = Promise.resolve();   // 本进程内所有写操作串行化
    if (file) this.load();
  }

  load() {
    try {
      const raw = JSON.parse(fs.readFileSync(this.file, "utf8"));
      this.revision = Number(raw?.revision) || 0;
      const list = Array.isArray(raw?.tasks) ? raw.tasks : Object.values(raw?.tasks || {});
      for (const t of list) if (t && t.taskId) this.tasks.set(t.taskId, t);
      // 小桥重启：原来 active / waiting_user 的会话不能当没事发生 —— 标 interrupted
      for (const t of this.tasks.values()) {
        if (t.status === "active" || t.status === "waiting_user") t.status = "interrupted";
      }
    } catch { /* 没文件或坏了：从空开始 */ }
    this.sweep();
  }

  /** 原子写：写 tmp → fsync → rename（崩了也不会留下半截 JSON）；带 revision CAS。 */
  save() {
    if (!this.file) return;
    try {
      fs.mkdirSync(path.dirname(this.file), { recursive: true });
      // CAS：磁盘上的 revision 比我这边的还新 → 别人改过 → 重读再写（不覆盖别人的更新）
      try {
        const disk = JSON.parse(fs.readFileSync(this.file, "utf8"));
        const diskRev = Number(disk?.revision) || 0;
        if (diskRev > this.revision) {
          // 合并：磁盘上有、我这边没有的任务补进来；同 id 的我这边更新为准
          for (const t of (disk.tasks || [])) if (t?.taskId && !this.tasks.has(t.taskId)) this.tasks.set(t.taskId, t);
        }
        this.revision = Math.max(diskRev, this.revision) + 1;
      } catch { this.revision = (this.revision || 0) + 1; }
      const tmp = `${this.file}.tmp-${process.pid}`;
      fs.writeFileSync(tmp, JSON.stringify({ revision: this.revision, tasks: [...this.tasks.values()] }, null, 1));
      // fsync 后再 rename，才叫真原子
      try { const fd = fs.openSync(tmp, "r+"); fs.fsyncSync(fd); fs.closeSync(fd); } catch {}
      fs.renameSync(tmp, this.file);
    } catch { /* 写盘失败不影响内存会话 */ }
  }

  /** 本进程内串行执行写操作（防同进程多处同时读-改-写）。 */
  serialize(fn) {
    const p = this._queue.then(fn, fn);
    this._queue = p.then(() => {}, () => {});
    return p;
  }

  sweep() {
    const cutoff = this.now() - this.ttlMs;
    for (const [id, t] of this.tasks) if ((t.updatedAt || 0) < cutoff) this.tasks.delete(id);
  }

  create({ browserId = "", port = 0, tabId = null, goal = "" } = {}) {
    this.sweep();
    // 同一标签只允许一个 active 任务
    if (tabId != null) {
      const busy = [...this.tasks.values()].find(
        (t) => t.tabId === tabId && (t.status === "active" || t.status === "waiting_user")
      );
      if (busy) return { ok: false, error: `标签 ${tabId} 上已有进行中的任务 ${busy.taskId}（状态 ${busy.status}）；先 task_complete 或换标签` };
    }
    const now = this.now();
    const task = {
      taskId: newTaskId(now), browserId, port: port || 0, tabId,
      goal: String(goal || "").slice(0, 500), status: "active",
      createdAt: now, updatedAt: now, stepLog: [], pendingQuestion: null,
      lastSnapshot: null,
    };
    this.tasks.set(task.taskId, task);
    this.save();
    return { ok: true, task };
  }

  get(id) { return this.tasks.get(id) || null; }

  list() { return [...this.tasks.values()]; }

  /** 追加一条步骤并落盘。 */
  addStep(id, step) {
    const t = this.tasks.get(id);
    if (!t) return null;
    t.stepLog = trimSteps([...(t.stepLog || []), summarizeStep(step)]);
    t.updatedAt = this.now();
    this.save();
    return t;
  }

  /** 记一次快照的 generation/url（不存 ref 表）。 */
  noteSnapshot(id, { generation = null, tabId = null, url = "", takenAt = null } = {}) {
    const t = this.tasks.get(id);
    if (!t) return null;
    t.lastSnapshot = { generation, tabId: tabId ?? t.tabId, url: String(url || "").slice(0, 300), takenAt: takenAt || this.now() };
    t.updatedAt = this.now();
    this.save();
    return t;
  }

  setStatus(id, status) {
    const t = this.tasks.get(id);
    if (!t) return null;
    t.status = status;
    t.updatedAt = this.now();
    if (status !== "waiting_user") t.pendingQuestion = null;
    this.save();
    return t;
  }

  ask(id, question) {
    const t = this.tasks.get(id);
    if (!t) return null;
    t.pendingQuestion = { id: `Q-${this.now().toString(36)}`, ...question };
    t.status = "waiting_user";
    t.updatedAt = this.now();
    this.save();
    return t;
  }

  resume(id, answer = "") {
    const t = this.tasks.get(id);
    if (!t) return { ok: false, error: "找不到这个 taskId" };
    const wasWaiting = t.status === "waiting_user";
    t.pendingQuestion = null;
    t.status = "active";
    t.updatedAt = this.now();
    t.stepLog = trimSteps([...(t.stepLog || []), summarizeStep({ tool: "task_resume", ok: true, url: t.lastSnapshot?.url || "", ts: this.now() })]);
    this.save();
    return { ok: true, task: t, wasWaiting, answer: String(answer || "").slice(0, 500) };
  }

  complete(id, { result = "", status = "completed" } = {}) {
    const t = this.tasks.get(id);
    if (!t) return { ok: false, error: "找不到这个 taskId" };
    t.status = TASK_STATUSES.includes(status) ? status : "completed";
    t.result = String(result || "").slice(0, 1000);
    t.pendingQuestion = null;
    t.updatedAt = this.now();
    t.stepLog = trimSteps([...(t.stepLog || []), summarizeStep({ tool: "task_complete", ok: t.status === "completed", url: t.lastSnapshot?.url || "", ts: this.now() })]);
    this.save();
    return { ok: true, task: t };
  }
}

// ——— pending 落盘（Muse 第 5 项补强 #3，2026-12-19）———
// pendingAction 形状（存进 session 里）：
//   { pendingId, type, status, taskId, browserId, tabId, sessionId, createdAt, expiresAt,
//     updatedAt, version, eventSeq, context, resolution }
// status: pending | resolving | resolved | expired | cancelled | interrupted | applied_unverified
// context 只存脱敏摘要（dialog 类型 / file 的 accept+multiple / external 的 scheme+host），
// 不存 promptText、完整文件路径、带 token 的 URL。
export const PENDING_ACTION_STATUSES = [
  "pending", "resolving", "resolved", "expired", "cancelled", "interrupted", "applied_unverified",
];

// 合法状态迁移（结算只允许这些方向；防止乱跳）
const PENDING_TRANSITIONS = {
  pending: ["resolving", "resolved", "expired", "cancelled", "interrupted"],
  resolving: ["resolved", "expired", "cancelled", "interrupted", "pending"],
  interrupted: ["pending", "resolved", "expired", "cancelled"],
  applied_unverified: ["resolved", "expired", "cancelled"],
  resolved: [], expired: [], cancelled: [],
};

// 只留脱敏摘要字段（白名单）
export function sanitizePendingContext(type, ctx = {}) {
  const c = ctx || {};
  if (type === "dialog") return { dialogType: String(c.dialogType || "").slice(0, 20) };
  if (type === "file_chooser") return { accept: String(c.accept || "").slice(0, 80), multiple: Boolean(c.multiple), mode: String(c.mode || "").slice(0, 20) };
  if (type === "external_protocol") {
    let scheme = String(c.scheme || "").slice(0, 20);
    let host = String(c.host || "").slice(0, 80);
    return { scheme, host };
  }
  return {};
}

/** pending 的版本号单调递增（同一个 pendingId） */
export function nextPendingVersion(prev, given) {
  const p = Number(prev?.version) || 0;
  if (given != null && Number(given) > p) return Number(given);
  return p + 1;
}

/**
 * 幂等应用一条 pending_sync（小桥侧权威）。
 * op: "upsert" | "settle"
 * 返回 { ok, applied, pendingAction, reason? }
 */
export function applyPending(task, { op = "upsert", pending = null, pendingId = "", version = null, status = "", resolution = null, now = Date.now() } = {}) {
  if (!task) return { ok: false, applied: false, reason: "task_not_found" };
  const id = String(pendingId || pending?.pendingId || "");
  if (!id) return { ok: false, applied: false, reason: "missing_pendingId" };
  const cur = task.pendingAction && task.pendingAction.pendingId === id ? task.pendingAction : null;

  if (op === "upsert") {
    if (!pending) return { ok: false, applied: false, reason: "missing_pending" };
    // 已有另一个 active pending → 拒绝覆盖（先判，别被版本比较挡掉）
    if (task.pendingAction && task.pendingAction.pendingId !== id
        && ["pending", "resolving"].includes(task.pendingAction.status)) {
      return { ok: false, applied: false, reason: "another_active_pending", pendingAction: task.pendingAction };
    }
    // 版本不更新（相同或旧）→ 忽略（幂等）
    if (cur && Number(version ?? pending.version ?? 0) <= Number(cur.version || 0)) {
      return { ok: true, applied: false, reason: "stale_version", pendingAction: cur };
    }
    const next = {
      pendingId: id,
      type: String(pending.type || "").slice(0, 30),
      status: PENDING_ACTION_STATUSES.includes(pending.status) ? pending.status : "pending",
      taskId: task.taskId || "", browserId: task.browserId || "", tabId: task.tabId ?? null,
      sessionId: pending.sessionId ?? null,
      createdAt: Number(pending.createdAt) || now, expiresAt: Number(pending.expiresAt) || 0,
      updatedAt: now, version: nextPendingVersion(cur, version ?? pending.version),
      eventSeq: Number(pending.eventSeq) || 0,
      context: sanitizePendingContext(pending.type, pending.context),
      resolution: null,
    };
    task.pendingAction = next;
    task.status = "waiting_user";   // 有 active pending → 任务 waiting_user
    task.updatedAt = now;
    return { ok: true, applied: true, pendingAction: next };
  }

  if (op === "settle") {
    if (!cur) return { ok: false, applied: false, reason: "no_such_pending" };
    if (Number(version ?? 0) <= Number(cur.version || 0)) {
      return { ok: true, applied: false, reason: "stale_version", pendingAction: cur };
    }
    const to = PENDING_ACTION_STATUSES.includes(status) ? status : "resolved";
    const allowed = PENDING_TRANSITIONS[cur.status] || [];
    if (!allowed.includes(to)) {
      return { ok: false, applied: false, reason: `illegal_transition:${cur.status}->${to}`, pendingAction: cur };
    }
    cur.status = to;
    cur.updatedAt = now;
    cur.version = nextPendingVersion(cur, version ?? null);
    if (resolution) cur.resolution = String(resolution).slice(0, 200);
    // pending 结算了 → 任务不再 waiting_user（若之前是）
    if (task.status === "waiting_user") task.status = "active";
    task.updatedAt = now;
    return { ok: true, applied: true, pendingAction: cur };
  }

  return { ok: false, applied: false, reason: "unknown_op" };
}
