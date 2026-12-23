import { test } from "node:test";
import assert from "node:assert/strict";
import {
  schemeOf, classifyUrl, externalSummary, makeApproval, consumeApproval, APPROVAL_TTL_MS,
} from "../src/cdp/scheme.js";

test("schemeOf: 取小写 scheme；防空白/控制字符绕过", () => {
  assert.equal(schemeOf("HTTPS://a.com"), "https");
  assert.equal(schemeOf("  JaVa\nScrIpt:alert(1)"), "javascript");
  assert.equal(schemeOf("weixin://dl/business?x=1"), "weixin");
  assert.equal(schemeOf("/relative/path"), "");
});

test("classifyUrl: http/https/about:blank/blob 放行", () => {
  for (const u of ["https://a.com/x", "http://a.com", "about:blank", "blob:https://a.com/xx"]) {
    assert.equal(classifyUrl(u).verdict, "allow", u);
  }
  assert.equal(classifyUrl("#anchor").verdict, "allow");
  assert.equal(classifyUrl("/rel").verdict, "allow");
});

test("classifyUrl: javascript/file/chrome/devtools 直接拒（不建 pending）", () => {
  for (const u of ["javascript:alert(1)", "file:///C:/x", "chrome://settings", "devtools://x", "view-source:http://a"]) {
    const r = classifyUrl(u);
    assert.equal(r.verdict, "reject", u);
    assert.equal(r.verdict === "reject" && r.reason.length > 0, true);
  }
  assert.equal(classifyUrl("data:text/html;base64,PHNjcmlwdD4=").verdict, "reject");
});

test("classifyUrl: tel/mailto/自定义 scheme → confirm（建 pending）", () => {
  for (const u of ["tel:10086", "mailto:<email>", "weixin://dl/business", "custom-app://do?x=1"]) {
    const r = classifyUrl(u);
    assert.equal(r.verdict, "confirm", u);
    assert.equal(r.scheme.length > 0, true);
  }
});

test("externalSummary: 只留脱敏摘要 + urlHash，不存完整 URL", () => {
  const url = "weixin://dl/business?token=SECRET&phone=13800000000";
  const s = externalSummary(url, { action: "click", tabId: 7, ref: 12, generation: 3 });
  assert.equal(s.scheme, "weixin");
  assert.equal(s.action, "click");
  assert.equal(s.tabId, 7);
  assert.equal(s.ref, 12);
  assert.equal(s.generation, 3);
  assert.equal(JSON.stringify(s).includes("SECRET"), false);
  assert.equal(JSON.stringify(s).includes("13800000000"), false);
  assert.equal(typeof s.urlHash, "string");
  assert.equal(externalSummary(url).urlHash, s.urlHash, "同 URL 的哈希稳定");
});

test("approval: 60 秒有效、绑定 pendingId/taskId/tabId/scheme、只能用一次", () => {
  const t0 = 1_000_000;
  const a = makeApproval({ pendingId: "P-1", taskId: "T-1", tabId: 7, scheme: "weixin" }, t0);
  assert.equal(a.expiresAt, t0 + APPROVAL_TTL_MS);
  assert.equal(consumeApproval(a, { pendingId: "P-1", taskId: "T-1", tabId: 7, scheme: "weixin" }, t0 + 1000).ok, true);
  // 各项不匹配
  assert.equal(consumeApproval(a, { pendingId: "P-2", taskId: "T-1", tabId: 7, scheme: "weixin" }, t0).reason, "pending_mismatch");
  assert.equal(consumeApproval(a, { pendingId: "P-1", taskId: "T-2", tabId: 7, scheme: "weixin" }, t0).reason, "task_mismatch");
  assert.equal(consumeApproval(a, { pendingId: "P-1", taskId: "T-1", tabId: 8, scheme: "weixin" }, t0).reason, "tab_mismatch");
  assert.equal(consumeApproval(a, { pendingId: "P-1", taskId: "T-1", tabId: 7, scheme: "tel" }, t0).reason, "scheme_mismatch");
  // 过期
  assert.equal(consumeApproval(a, { pendingId: "P-1", taskId: "T-1", tabId: 7, scheme: "weixin" }, t0 + 60001).reason, "expired");
  // 用过
  a.used = true;
  assert.equal(consumeApproval(a, { pendingId: "P-1", taskId: "T-1", tabId: 7, scheme: "weixin" }, t0 + 500).reason, "already_used");
});
