import { test } from "node:test";
import assert from "node:assert/strict";
import { actionError } from "../src/cdp/actions.js";

test("actionError: stale 不可重试并要求重拍快照", () => {
  const e = actionError("stale", "快照已过期");
  assert.equal(e.ok, false);
  assert.equal(e.errorCode, "stale");
  assert.equal(e.retryable, false);
  assert.match(e.nextAction, /snapshot/);
  assert.equal(e.error, "快照已过期");
});

test("actionError: covered / not_visible / timeout 可重试", () => {
  for (const code of ["covered", "not_visible", "timeout"]) {
    const e = actionError(code, "x");
    assert.equal(e.retryable, true, code + " 应可重试");
    assert.ok(e.nextAction.length > 0);
  }
});

test("actionError: unknown_outcome 不可重试（结果不确定绝不重放）", () => {
  const e = actionError("unknown_outcome", "点击超时");
  assert.equal(e.retryable, false);
  assert.match(e.nextAction, /不要重试/);
});

test("actionError: 未知 code 也有兜底", () => {
  const e = actionError("wat", "x");
  assert.equal(e.errorCode, "wat");
  assert.equal(e.retryable, false);
  assert.ok(e.nextAction.length > 0);
});
