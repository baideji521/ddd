import { test } from "node:test";
import assert from "node:assert/strict";
import { summarizeChange, checkExpect } from "../src/cdp/actions.js";

const fp = (o) => JSON.stringify({ u: o.u || "https://x/", ti: o.ti || "t", t: o.t || "" });

test("summarizeChange: 没变时报 changed=false", () => {
  const a = fp({ t: "hello", ti: "A" });
  const r = summarizeChange(a, a);
  assert.equal(r.changed, false);
  assert.equal(r.textChanged, false);
  assert.equal(r.urlChanged, false);
  assert.equal(r.titleChanged, false);
});

test("summarizeChange: URL/标题/正文变化分别标出", () => {
  const before = fp({ u: "https://x/a", ti: "A", t: "一" });
  const after = fp({ u: "https://x/b", ti: "B", t: "一二三" });
  const r = summarizeChange(before, after);
  assert.equal(r.changed, true);
  assert.equal(r.urlChanged, true);
  assert.equal(r.titleChanged, true);
  assert.equal(r.textChanged, true);
  assert.equal(r.url.before, "https://x/a");
  assert.equal(r.url.after, "https://x/b");
  assert.equal(r.text.afterLen, 3);
});

test("summarizeChange: 解析失败也不崩", () => {
  const r = summarizeChange("not json", "{}");
  assert.equal(r.changed, true);
  assert.equal(r.urlChanged, false);
});

test("checkExpect: 文本存在于页面中通过", () => {
  const after = fp({ t: "登录成功，欢迎回来" });
  assert.deepEqual(checkExpect({ text: "登录成功" }, after), { ok: true, reasons: [] });
});

test("checkExpect: 失败时给出原因", () => {
  const after = fp({ t: "登录失败", u: "https://x/login" });
  const r = checkExpect({ text: "成功", url: "/dash" }, after);
  assert.equal(r.ok, false);
  assert.equal(r.reasons.length, 2);
  assert.match(r.reasons[0], /成功/);
});

test("checkExpect: 不传 expect 返回 null", () => {
  assert.equal(checkExpect(null, fp({})), null);
  assert.equal(checkExpect(undefined, fp({})), null);
});

test("checkExpect: selector 由调用方传入已存在的选择器列表", () => {
  const after = JSON.stringify({ u: "https://x/", ti: "", t: "" });
  assert.equal(checkExpect({ selector: ".submit-btn" }, after, [".submit-btn"]).ok, true);
  assert.equal(checkExpect({ selector: ".nope" }, after, [".submit-btn"]).ok, false);
});

test("checkExpect: selector 兼容指纹里分隔的 sel", () => {
  const after = JSON.stringify({ u: "https://x/", ti: "", t: "", sel: ".a" + String.fromCharCode(1) + ".submit-btn" });
  assert.equal(checkExpect({ selector: ".submit-btn" }, after).ok, true);
});
