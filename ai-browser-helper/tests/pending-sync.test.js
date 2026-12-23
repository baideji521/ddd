import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { TaskStore, applyPending, sanitizePendingContext, PENDING_ACTION_STATUSES } from "../mcp-bridge/tasks.js";

function mkTask() {
  const file = path.join(fs.mkdtempSync(path.join(os.tmpdir(), "abh-pend-")), "sessions.json");
  const s = new TaskStore({ file });
  const { task } = s.create({ browserId: "port-17601", tabId: 42, goal: "test" });
  return { s, task };
}

const P = (o = {}) => ({
  pendingId: "P-1", type: "dialog", status: "pending", createdAt: 1000, expiresAt: 121000,
  context: { dialogType: "alert" }, eventSeq: 3, ...o,
});

test("applyPending upsert: 创建 pendingAction，任务切 waiting_user", () => {
  const { task } = mkTask();
  const r = applyPending(task, { op: "upsert", pending: P(), version: 1, now: 5000 });
  assert.equal(r.ok, true);
  assert.equal(r.applied, true);
  assert.equal(task.pendingAction.pendingId, "P-1");
  assert.equal(task.pendingAction.status, "pending");
  assert.equal(task.pendingAction.context.dialogType, "alert");
  assert.equal(task.status, "waiting_user");
  assert.equal(task.pendingAction.version, 1);
});

test("applyPending upsert: 相同/旧版本被忽略（幂等）", () => {
  const { task } = mkTask();
  applyPending(task, { op: "upsert", pending: P(), version: 2, now: 5000 });
  const r = applyPending(task, { op: "upsert", pending: P(), version: 2, now: 6000 });
  assert.equal(r.ok, true);
  assert.equal(r.applied, false);
  assert.equal(r.reason, "stale_version");
  const r2 = applyPending(task, { op: "upsert", pending: P(), version: 1, now: 6000 });
  assert.equal(r2.applied, false);
});

test("applyPending upsert: 已有另一个 active pending 时拒绝覆盖", () => {
  const { task } = mkTask();
  applyPending(task, { op: "upsert", pending: P(), version: 1, now: 5000 });
  const r = applyPending(task, { op: "upsert", pending: P({ pendingId: "P-2", type: "file_chooser" }), version: 1, now: 6000 });
  assert.equal(r.ok, false);
  assert.equal(r.reason, "another_active_pending");
  assert.equal(task.pendingAction.pendingId, "P-1");
});

test("applyPending settle: pending → resolved，任务回 active", () => {
  const { task } = mkTask();
  applyPending(task, { op: "upsert", pending: P(), version: 1, now: 5000 });
  const r = applyPending(task, { op: "settle", pendingId: "P-1", version: 2, status: "resolved", resolution: "accept", now: 7000 });
  assert.equal(r.applied, true);
  assert.equal(task.pendingAction.status, "resolved");
  assert.equal(task.pendingAction.resolution, "accept");
  assert.equal(task.status, "active");
});

test("applyPending settle: 非法状态迁移被拒", () => {
  const { task } = mkTask();
  applyPending(task, { op: "upsert", pending: P(), version: 1, now: 5000 });
  applyPending(task, { op: "settle", pendingId: "P-1", version: 2, status: "resolved", now: 6000 });
  const r = applyPending(task, { op: "settle", pendingId: "P-1", version: 3, status: "expired", now: 7000 });
  assert.equal(r.ok, false);
  assert.match(r.reason, /illegal_transition/);
});

test("applyPending settle: 没有 pending 时报 no_such_pending", () => {
  const { task } = mkTask();
  const r = applyPending(task, { op: "settle", pendingId: "P-9", version: 1, status: "resolved" });
  assert.equal(r.ok, false);
  assert.equal(r.reason, "no_such_pending");
});

test("sanitizePendingContext: 只留脱敏摘要（不存 promptText / 完整路径 / token）", () => {
  assert.deepEqual(sanitizePendingContext("dialog", { dialogType: "confirm", message: "确定吗？密码是xxx" }), { dialogType: "confirm" });
  const fc = sanitizePendingContext("file_chooser", { accept: "image/*", multiple: true, path: "C:\\secret\\a.png" });
  assert.equal(fc.path, undefined);
  assert.equal(fc.accept, "image/*");
  const ex = sanitizePendingContext("external_protocol", { scheme: "weixin", host: "", url: "weixin://x?token=abc" });
  assert.equal(ex.url, undefined);
  assert.equal(ex.scheme, "weixin");
});

test("PENDING_ACTION_STATUSES 包含 Muse 定的全部状态", () => {
  for (const s of ["pending", "resolving", "resolved", "expired", "cancelled", "interrupted", "applied_unverified"]) {
    assert.ok(PENDING_ACTION_STATUSES.includes(s), s);
  }
});
