import { test } from "node:test";
import assert from "node:assert/strict";
import {
  markPressed, markReleased, markNeedsRelease, needsRelease, takeRelease,
  clearRelease, blocksWrite, getInputState, resetInputState,
} from "../src/cdp/input-state.js";

const TAB = 78001;

test("按下 → 记录坐标；松开 → 清状态", () => {
  resetInputState(TAB);
  markPressed(TAB, { x: 10, y: 20, button: "left" });
  const s = getInputState(TAB);
  assert.equal(s.pressed, true);
  assert.equal(s.x, 10);
  assert.equal(s.y, 20);
  markReleased(TAB);
  assert.equal(getInputState(TAB).pressed, false);
  assert.equal(needsRelease(TAB), false);
});

test("按下后被中断 → markNeedsRelease 置位，可 takeRelease 拿到坐标", () => {
  resetInputState(TAB);
  markPressed(TAB, { x: 100, y: 200 });
  markNeedsRelease(TAB);
  assert.equal(needsRelease(TAB), true);
  assert.deepEqual(takeRelease(TAB), { x: 100, y: 200, button: "left" });
});

test("clearRelease 之后不再需要补", () => {
  resetInputState(TAB);
  markPressed(TAB, { x: 5, y: 6 });
  markNeedsRelease(TAB);
  clearRelease(TAB);
  assert.equal(needsRelease(TAB), false);
  assert.equal(takeRelease(TAB), null);
});

test("没按下时 markNeedsRelease 不置位（不能凭空补 release）", () => {
  resetInputState(TAB);
  markReleased(TAB);
  markNeedsRelease(TAB);
  assert.equal(needsRelease(TAB), false);
  assert.equal(takeRelease(TAB), null);
});

test("blocksWrite: 有未补的 release 时拦写动作", () => {
  resetInputState(TAB);
  markPressed(TAB, { x: 1, y: 2 });
  markNeedsRelease(TAB);
  assert.equal(blocksWrite(TAB), true);
  clearRelease(TAB);
  assert.equal(blocksWrite(TAB), false);
});

test("空状态：needsRelease false / takeRelease null / blocksWrite false", () => {
  resetInputState(TAB + 1);
  assert.equal(needsRelease(TAB + 1), false);
  assert.equal(takeRelease(TAB + 1), null);
  assert.equal(blocksWrite(TAB + 1), false);
  assert.equal(getInputState(TAB + 1), null);
});
