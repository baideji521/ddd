// 会话锁：同一浏览器同一时间只允许一个客户端操作。
// 防止两个 MCP 客户端同时操作同一浏览器（Grok 提醒）。
//
// 两家共识的关键坑（Grok + ChatGPT 都指出）：
//   - 旧 WS 延迟的 close / 旧心跳，会把「新连接持有的锁」误释放或误续期
// 解决：锁绑定三要素（owner + connectionId + lockId/fencing token），
//      释放和续期都必须三者匹配；每次业务操作也校验 lockId。
// 再加：5 分钟 TTL + 30s 心跳 + 宽限期（Grok 建议：心跳丢失别立刻释放）。
let seq = 0;
const locks = new Map(); // tabId -> lock

export const LOCK_TTL_MS = 300000;       // 5 分钟
export const HEARTBEAT_MS = 30000;       // 建议 30s 一跳
export const GRACE_MS = 60000;           // 过期后宽限期：标记待清理，不立刻让别人抢

export function ownerOf(tabId) { return locks.get(tabId)?.owner || null; }
export function isFree(tabId) { return !locks.has(tabId); }
export function getLock(tabId) { return locks.get(tabId) || null; }

/** 拿锁：owner + connectionId 标识连接；返回 lockId 作为 fencing token。 */
export function acquire(tabId, owner, connectionId = "", now = Date.now()) {
  const cur = locks.get(tabId);
  const fresh = { owner, connectionId, acquiredAt: now, at: now, expiresAt: now + LOCK_TTL_MS };

  if (!cur) {
    const lock = { ...fresh, lockId: `L${++seq}`, grace: false };
    locks.set(tabId, lock);
    return { ok: true, acquired: true, lockId: lock.lockId };
  }
  // 同一 owner + 同一连接 → 续期（业务上的多次操作）
  if (cur.owner === owner && cur.connectionId === connectionId) {
    cur.at = now;
    cur.expiresAt = now + LOCK_TTL_MS;
    cur.grace = false;
    return { ok: true, acquired: false, renewed: true, lockId: cur.lockId };
  }
  // 已过期 + 过了宽限期 → 可以接管（新连接拿新 lockId）
  if (now > cur.expiresAt + GRACE_MS) {
    const lock = { ...fresh, lockId: `L${++seq}`, grace: false, previous: cur.owner };
    locks.set(tabId, lock);
    return { ok: true, acquired: true, stolen: true, previous: cur.owner, lockId: lock.lockId };
  }
  // 过期但还在宽限期 → 提示，暂不让抢（防误杀长操作）
  if (now > cur.expiresAt) {
    return {
      ok: false, busy: true, grace: true,
      error: `锁已过期但在宽限期内（原持有者 ${cur.owner}），${Math.ceil((cur.expiresAt + GRACE_MS - now) / 1000)} 秒后可接管`,
      holder: cur.owner,
    };
  }
  return {
    ok: false, busy: true,
    error: `这个标签正被另一个客户端占用（${cur.owner}），稍后再试；`
      + `${Math.ceil((cur.expiresAt - now) / 1000)} 秒后过期`,
    holder: cur.owner, ttlMs: LOCK_TTL_MS,
  };
}

/** 校验身份：业务操作/心跳/释放前都要过这一关（fencing token）。 */
function matches(lock, owner, connectionId, lockId) {
  if (!lock) return false;
  if (lock.owner !== owner) return false;
  if (connectionId && lock.connectionId !== connectionId) return false;
  if (lockId && lock.lockId !== lockId) return false;
  return true;
}

/** 心跳续期：必须 owner + connectionId + lockId 三者都匹配（挡掉旧心跳）。 */
export function heartbeat(tabId, owner, connectionId, lockId, now = Date.now()) {
  const cur = locks.get(tabId);
  if (!matches(cur, owner, connectionId, lockId)) {
    return { ok: false, error: "LOCK_OWNERSHIP_MISMATCH：锁不属于当前连接/令牌（旧心跳被忽略）" };
  }
  cur.at = now;
  cur.expiresAt = now + LOCK_TTL_MS;
  cur.grace = false;
  return { ok: true, renewed: true, lockId: cur.lockId, expiresAt: cur.expiresAt };
}

/** 业务操作校验：这次持有者还是不是你。 */
export function validate(tabId, owner, connectionId, lockId, now = Date.now()) {
  const cur = locks.get(tabId);
  if (!cur) return { ok: false, error: "锁已不存在（可能过期或已被接管）" };
  if (!matches(cur, owner, connectionId, lockId)) {
    return { ok: false, error: "LOCK_OWNERSHIP_MISMATCH：锁已被别人持有，停止本次操作" };
  }
  if (now > cur.expiresAt + GRACE_MS) {
    locks.delete(tabId);
    return { ok: false, error: "锁已失效并被清理" };
  }
  return { ok: true, lockId: cur.lockId };
}

/** 正常释放：必须三者匹配（挡掉旧 WS 的延迟 close 误删新锁）。 */
export function release(tabId, owner, connectionId = "", lockId = "") {
  const cur = locks.get(tabId);
  if (!cur) return { ok: true, released: false };
  if (!matches(cur, owner, connectionId, lockId)) {
    return { ok: false, error: "LOCK_OWNERSHIP_MISMATCH：不能释放不属于自己的锁（旧连接 close 被忽略）" };
  }
  locks.delete(tabId);
  return { ok: true, released: true };
}

/** 强制释放：管理级操作，记录日志（不检查 owner）。 */
export function forceRelease(tabId, { by = "local", reason = "" } = {}) {
  const cur = locks.get(tabId);
  if (!cur) return { ok: true, released: false };
  locks.delete(tabId);
  return { ok: true, released: true, previous: cur.owner, by, reason, at: Date.now() };
}

export function releaseAll(owner) {
  for (const [tabId, cur] of locks) if (cur.owner === owner) locks.delete(tabId);
}

/** 连接断开时只清「这个连接」持有的锁，不影响同 owner 新连接刚拿的锁。 */
export function releaseByConnection(connectionId) {
  const freed = [];
  for (const [tabId, cur] of locks) {
    if (cur.connectionId === connectionId) { locks.delete(tabId); freed.push(tabId); }
  }
  return { ok: true, freed };
}

export function lockInfo() {
  const now = Date.now();
  return [...locks.entries()].map(([tabId, v]) => ({
    tabId, owner: v.owner, connectionId: v.connectionId, lockId: v.lockId,
    acquiredAt: v.acquiredAt, expiresAt: v.expiresAt,
    ageMs: now - v.at, grace: now > v.expiresAt && now <= v.expiresAt + GRACE_MS,
  }));
}
