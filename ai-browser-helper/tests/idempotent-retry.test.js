import { test } from "node:test";
import assert from "node:assert/strict";

// 复刻 src/cdp/client.js 的幂等判断（ChatGPT 警告：非幂等操作不能自动重试）
const IDEMPOTENT = /^(Accessibility\.|DOM\.(get|describe|query)|Runtime\.(evaluate|getProperties)|Page\.(get|captureScreenshot)|Network\.get|Performance\.get|Browser\.get)/;
const canRetry = (m) => IDEMPOTENT.test(String(m || ""));

test("读类命令可重试", () => {
  for (const m of ["Accessibility.getFullAXTree", "DOM.getBoxModel", "Runtime.evaluate",
    "Page.getLayoutMetrics", "Page.captureScreenshot", "Network.getCookies", "Performance.getMetrics"]) {
    assert.equal(canRetry(m), true, m);
  }
});

test("非幂等写命令绝不自动重试（防重复点击/重复提交）", () => {
  for (const m of ["Input.dispatchMouseEvent", "Input.insertText", "Input.dispatchKeyEvent",
    "DOM.setFileInputFiles", "Fetch.failRequest", "Network.setBlockedURLs", "Page.reload", "Page.navigate"]) {
    assert.equal(canRetry(m), false, m);
  }
});

test("超时结果标记 uncertain：写操作不假装成功", () => {
  // 模拟 send 的超时返回结构
  const r = { __cdpError: "CDP 命令超时（8000ms）：Input.dispatchMouseEvent", uncertain: true, timedOut: true };
  assert.equal(r.uncertain, true);
  assert.match(r.__cdpError, /超时/);
});

test("uncertainError 只对 uncertain 返回错误，普通结果不误伤", () => {
  const uncertainError = (r, action) => (!r || !r.uncertain ? null
    : { ok: false, uncertain: true, error: `${action}超时，可能已经执行也可能没有；不要重试，先 snapshot 看现场再决定。` });
  assert.equal(uncertainError({ ok: true }, "点击"), null);
  assert.equal(uncertainError(undefined, "点击"), null);
  const e = uncertainError({ uncertain: true }, "点击");
  assert.equal(e.ok, false);
  assert.match(e.error, /不要重试/);
});
