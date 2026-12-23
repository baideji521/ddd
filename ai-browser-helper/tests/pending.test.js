import { test } from "node:test";
import assert from "node:assert/strict";
import {
  makePending, isExpired, settlePending, timeoutDefaultFor, blocksAction,
  canResumeByProbe, PENDING_STATUSES,
} from "../src/cdp/pending.js";

test("makePending: dialog 默认 120s 过期；external_protocol 600s", () => {
  const now = 1_000_000;
  const d = makePending({ type: "dialog", now, context: { dialogType: "alert" } });
  assert.equal(d.status, "pending");
  assert.equal(d.expiresAt, now + 120000);
  assert.ok(d.id.startsWith("P-"));
  const e = makePending({ type: "external_protocol", now });
  assert.equal(e.expiresAt, now + 600000);
});

test("isExpired: 到点才算过期；非 pending 不算", () => {
  const p = makePending({ type: "dialog", now: 1000 });
  assert.equal(isExpired(p, 1000 + 119999), false);
  assert.equal(isExpired(p, 1000 + 120000), true);
  assert.equal(isExpired(settlePending(p, { status: "resolved" }), 9_999_999), false);
});

test("timeoutDefaultFor: alert 自动 accept，confirm/prompt dismiss，其余 cancel", () => {
  assert.equal(timeoutDefaultFor({ type: "dialog", dialogType: "alert" }).action, "accept");
  assert.equal(timeoutDefaultFor({ type: "dialog", dialogType: "confirm" }).action, "dismiss");
  assert.equal(timeoutDefaultFor({ type: "dialog", dialogType: "prompt" }).action, "dismiss");
  assert.equal(timeoutDefaultFor({ type: "file_chooser" }).action, "cancel");
  assert.equal(timeoutDefaultFor({ type: "external_protocol" }).action, "cancel");
});

test("settlePending: 状态流转，不改原对象，answer 截断 300", () => {
  const p = makePending({ type: "dialog" });
  const r = settlePending(p, { status: "resolved", answer: "x".repeat(400), now: 5 });
  assert.equal(p.status, "pending", "原对象不变");
  assert.equal(r.status, "resolved");
  assert.equal(r.answer.length, 300);
  assert.equal(settlePending(p, { status: "bogus" }).status, "pending", "非法状态忽略");
  assert.ok(PENDING_STATUSES.includes("expired"));
});

test("blocksAction: pending 时挡写动作，不挡只读", () => {
  const p = makePending({ type: "dialog" });
  const RO = ["snapshot", "screenshot", "page_text", "tabs", "events"];
  assert.equal(blocksAction(p, "click", RO), true);
  assert.equal(blocksAction(p, "snapshot", RO), false);
  assert.equal(blocksAction(settlePending(p, { status: "resolved" }), "click", RO), false);
  assert.equal(blocksAction(null, "click", RO), false);
});

test("canResumeByProbe: dialog 看弹窗是否消失", () => {
  const p = makePending({ type: "dialog" });
  assert.equal(canResumeByProbe(p, { dialogStillOpen: true }).ok, false);
  assert.equal(canResumeByProbe(p, { dialogStillOpen: false }).ok, true);
});

test("canResumeByProbe: file_chooser 看 input 有没有文件", () => {
  const p = makePending({ type: "file_chooser" });
  assert.equal(canResumeByProbe(p, { ok: true, inputHasFiles: false }).ok, false);
  assert.equal(canResumeByProbe(p, { ok: true, inputHasFiles: true }).ok, true);
});

test("canResumeByProbe: external_protocol 只能 user_confirmed，不谎称已验证", () => {
  const p = makePending({ type: "external_protocol" });
  assert.equal(canResumeByProbe(p, {}).ok, false);
  const r = canResumeByProbe(p, { userConfirmed: true });
  assert.equal(r.ok, true);
  assert.match(r.reason, /用户确认/);
});
