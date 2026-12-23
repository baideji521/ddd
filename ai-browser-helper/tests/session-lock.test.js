import { test } from "node:test";
import assert from "node:assert/strict";
import {
  acquire, release, heartbeat, validate, forceRelease, releaseByConnection,
  ownerOf, isFree, lockInfo, LOCK_TTL_MS, GRACE_MS,
} from "../src/cdp/session-lock.js";

const T0 = 1000000;

test("空锁可以拿到，并返回 lockId（fencing token）", () => {
  assert.equal(isFree(9001), true);
  const r = acquire(9001, "alice", "ws-A", T0);
  assert.equal(r.ok, true);
  assert.equal(r.acquired, true);
  assert.match(r.lockId, /^L\d+$/);
  assert.equal(ownerOf(9001), "alice");
  release(9001, "alice", "ws-A", r.lockId);
});

test("同 owner + 同连接 → 续期，lockId 不变", () => {
  const r1 = acquire(9002, "alice", "ws-A", T0);
  const r2 = acquire(9002, "alice", "ws-A", T0 + 1000);
  assert.equal(r2.ok, true);
  assert.equal(r2.renewed, true);
  assert.equal(r2.lockId, r1.lockId);
  release(9002, "alice", "ws-A", r1.lockId);
});

test("同一 owner 但不同连接 → 被当作别人（防旧连接误续）", () => {
  acquire(9003, "alice", "ws-OLD", T0);
  const r = acquire(9003, "alice", "ws-NEW", T0 + 1000);
  assert.equal(r.ok, false);
  assert.equal(r.busy, true);
  release(9003, "alice", "ws-OLD", lockInfo().find((x) => x.tabId === 9003).lockId);
});

test("别人持锁时被拒，带 holder 信息", () => {
  acquire(9004, "alice", "ws-A", T0);
  const r = acquire(9004, "bob", "ws-B", T0 + 1000);
  assert.equal(r.ok, false);
  assert.equal(r.holder, "alice");
  assert.match(r.error, /正被另一个客户端占用/);
});

test("过期但在宽限期内不让抢（Grok：防误杀长操作）", () => {
  acquire(9005, "alice", "ws-A", T0);
  const r = acquire(9005, "bob", "ws-B", T0 + LOCK_TTL_MS + 1000);
  assert.equal(r.ok, false);
  assert.equal(r.grace, true);
});

test("超过宽限期可接管，拿新 lockId", () => {
  const r1 = acquire(9006, "alice", "ws-A", T0);
  const r2 = acquire(9006, "bob", "ws-B", T0 + LOCK_TTL_MS + GRACE_MS + 1);
  assert.equal(r2.ok, true);
  assert.equal(r2.stolen, true);
  assert.notEqual(r2.lockId, r1.lockId);
  assert.equal(ownerOf(9006), "bob");
});

test("旧心跳（lockId 不匹配）被忽略，不能续新锁", () => {
  const r1 = acquire(9007, "alice", "ws-OLD", T0);
  // 新连接接管（先过 TTL+宽限）
  const r2 = acquire(9007, "alice", "ws-NEW", T0 + LOCK_TTL_MS + GRACE_MS + 1);
  assert.equal(r2.ok, true);
  // 旧连接拿旧 lockId 心跳 → 必须失败
  const hb = heartbeat(9007, "alice", "ws-OLD", r1.lockId, T0 + LOCK_TTL_MS + GRACE_MS + 2);
  assert.equal(hb.ok, false);
  assert.match(hb.error, /LOCK_OWNERSHIP_MISMATCH/);
  // 新锁的 acquiredAt 没被旧心跳改动
  assert.equal(lockInfo().find((x) => x.tabId === 9007).lockId, r2.lockId);
});

test("业务操作校验 fencing token", () => {
  const r = acquire(9008, "alice", "ws-A", T0);
  assert.equal(validate(9008, "alice", "ws-A", r.lockId, T0 + 1000).ok, true);
  assert.equal(validate(9008, "alice", "ws-A", "L99999", T0 + 1000).ok, false);
  assert.equal(validate(9008, "bob", "ws-A", r.lockId, T0 + 1000).ok, false);
});

test("正确释放需要三者匹配；旧 close 不会误删新锁", () => {
  const r1 = acquire(9009, "alice", "ws-OLD", T0);
  const r2 = acquire(9009, "alice", "ws-NEW", T0 + LOCK_TTL_MS + GRACE_MS + 1);
  // 旧连接释放 → 拒绝，新锁还在
  const bad = release(9009, "alice", "ws-OLD", r1.lockId);
  assert.equal(bad.ok, false);
  assert.equal(ownerOf(9009), "alice");
  assert.equal(lockInfo().find((x) => x.tabId === 9009).lockId, r2.lockId);
  // 新连接正确释放
  assert.equal(release(9009, "alice", "ws-NEW", r2.lockId).ok, true);
  assert.equal(isFree(9009), true);
});

test("releaseByConnection 只清这个连接持有的锁", () => {
  acquire(9010, "alice", "ws-A", T0);
  const r = releaseByConnection("ws-A");
  assert.ok(r.freed.includes(9010));
  assert.equal(isFree(9010), true);
});

test("force_unlock 管理级释放并记录", () => {
  acquire(9011, "alice", "ws-A", T0);
  const r = forceRelease(9011, { by: "local-admin", reason: "client crashed" });
  assert.equal(r.ok, true);
  assert.equal(r.released, true);
  assert.equal(r.by, "local-admin");
  assert.equal(isFree(9011), true);
});

test("lockInfo 带完整身份信息", () => {
  const r = acquire(9012, "alice", "ws-A", T0);
  const info = lockInfo().find((x) => x.tabId === 9012);
  assert.equal(info.owner, "alice");
  assert.equal(info.connectionId, "ws-A");
  assert.equal(info.lockId, r.lockId);
  assert.ok(info.acquiredAt && info.expiresAt);
});

import { __test as clientTest, dispatchEvent, isAttached } from "../src/cdp/client.js";

test("dispatchEvent ___detached: 把内存会话删掉（否则 isAttached 仍 true，后续全报 not attached）", () => {
  const sessions = clientTest.sessions;
  sessions.set(424242, { listeners: new Set(), queue: Promise.resolve(), children: new Map() });
  assert.equal(isAttached(424242), true);
  dispatchEvent({ tabId: 424242 }, "___detached", {});
  assert.equal(isAttached(424242), false, "断开后应不再 attached");
});
