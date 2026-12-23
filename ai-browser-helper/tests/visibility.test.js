import { test } from "node:test";
import assert from "node:assert/strict";
import { hiddenHint, checkInputVisibility } from "../src/cdp/visibility.js";

test("hiddenHint: visible → 不提示", () => {
  assert.deepEqual(hiddenHint("visible"), { hidden: false });
  assert.deepEqual(hiddenHint("VISIBLE"), { hidden: false });
});

test("hiddenHint: hidden / prerender → hidden=true + note 提醒还原窗口（不拦截）", () => {
  for (const v of ["hidden", "prerender", "HIDDEN"]) {
    const r = hiddenHint(v);
    assert.equal(r.hidden, true, v);
    assert.match(r.note, /hidden/);
    assert.match(r.note, /还原|切回/);
    assert.match(r.note, /不是 token 过期/);
  }
});

test("hiddenHint: 空/未知 → 不提示（保守不当 hidden，避免误拦）", () => {
  for (const v of ["", null, undefined, "weird"]) {
    assert.deepEqual(hiddenHint(v), { hidden: false }, String(v));
  }
});

test("checkInputVisibility: 兼容旧名，一律 ok（不再拦截），hidden 时带 hidden=true", () => {
  assert.equal(checkInputVisibility("visible").ok, true);
  const r = checkInputVisibility("hidden");
  assert.equal(r.ok, true);
  assert.equal(r.hidden, true);
  assert.equal(checkInputVisibility("hidden", { skip: true }).ok, true);
});
