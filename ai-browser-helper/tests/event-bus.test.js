import { test } from "node:test";
import assert from "node:assert/strict";
import {
  EventBus, redactUrl, redactPayload, findEvent, detectUserGate, MAX_EVENTS,
} from "../src/cdp/event-bus.js";

test("redactUrl: 去掉 query/hash，只留 origin+path", () => {
  assert.equal(redactUrl("https://x.com/a/b?token=SECRET&e=<email>#frag"), "https://x.com/a/b");
  assert.equal(redactUrl("https://x.com/"), "https://x.com/");
  assert.equal(redactUrl(""), "");
  assert.equal(redactUrl("not a url ?q=1").includes("?"), false);
});

test("redactPayload: URL 被脱敏、敏感键删除、深度限制", () => {
  const out = redactPayload({ url: "https://x.com/p?token=S", password: "hunter2", token: "abc", nested: { card: "4111" }, ok: 1 });
  assert.equal(out.url, "https://x.com/p");
  assert.equal("password" in out, false);
  assert.equal("token" in out, false);
  assert.deepEqual(out.nested, {});
  assert.equal(out.ok, 1);
});

test("EventBus: push 递增 seq、按 sinceSeq 过滤、按 tabId 过滤", () => {
  const bus = new EventBus();
  const a = bus.push({ tabId: 1, type: "dialog", payload: { url: "https://x.com/?a=1" } });
  const b = bus.push({ tabId: 2, type: "download_completed", payload: { filename: "f.txt" } });
  assert.equal(a.seq, 1);
  assert.equal(b.seq, 2);
  assert.equal(a.payload.url, "https://x.com/");
  assert.equal(bus.since(1).length, 1);
  assert.equal(bus.since(0, { tabId: 1 }).length, 1);
  assert.equal(bus.since(0, { tabId: 2 })[0].type, "download_completed");
});

test("EventBus: 环形上限 200，旧事件被挤掉", () => {
  const bus = new EventBus();
  for (let i = 0; i < MAX_EVENTS + 30; i += 1) bus.push({ type: "navigation", payload: { url: "https://x/" + i } });
  assert.equal(bus.events.length, MAX_EVENTS);
  assert.equal(bus.since(0)[0].seq, 31);
});

test("find: types + predicate (urlIncludes / filenameIncludes / textIncludes)", () => {
  const bus = new EventBus();
  bus.push({ type: "dialog", payload: { text: "确定要提交吗", url: "https://a.com/x" } });
  bus.push({ type: "download_completed", payload: { filename: "报告.PDF", url: "https://a.com/d?x=1" } });
  assert.equal(bus.find({ types: ["download_completed"], predicate: { filenameIncludes: "pdf" } }).payload.filename, "报告.PDF");
  assert.equal(bus.find({ types: ["dialog"], predicate: { textIncludes: "提交" } }).seq, 1);
  assert.equal(bus.find({ types: ["dialog"], predicate: { textIncludes: "不匹配" } }), null);
  assert.equal(bus.find({ types: ["dialog"], predicate: { urlIncludes: "a.com" } }).seq, 1);
});

test("findEvent: 纯函数版也能用", () => {
  const evs = [{ seq: 1, type: "dialog", payload: { text: "hi" } }];
  assert.equal(findEvent(evs, { types: ["dialog"] }).seq, 1);
  assert.equal(findEvent(evs, { types: ["captcha"] }), null);
});

test("detectUserGate: 密码框+登录按钮（多信号）→ login_required + evidence", () => {
  const g = detectUserGate([
    { role: "textbox", name: "密码", type: "password" },
    { role: "button", name: "登录" },
  ]);
  assert.equal(g.type, "login_required");
  assert.match(g.prompt, /登录/);
  assert.ok(Array.isArray(g.evidence) && g.evidence.length >= 2, "应带多个信号作为 evidence");
});

test("detectUserGate: 单独一个 password 框不认定（防误判）", () => {
  assert.equal(detectUserGate([{ role: "textbox", name: "密码", type: "password" }]), null);
});

test("detectUserGate: 登录 URL + 密码框也算（URL 是第二信号）", () => {
  const g = detectUserGate([{ role: "textbox", name: "密码", type: "password" }], { url: "https://x.com/login" });
  assert.equal(g.type, "login_required");
});

test("detectUserGate: 验证码 / 支付 → 各自类型", () => {
  assert.equal(detectUserGate([{ role: "link", name: "reCAPTCHA 验证" }]).type, "captcha");
  assert.equal(detectUserGate([{ role: "textbox", name: "卡号", autocomplete: "cc-number" }]).type, "payment_required");
  const pay = detectUserGate([{ role: "button", name: "确认支付" }], { text: "应付 ¥99" });
  assert.equal(pay.type, "payment_required", "支付按钮+金额文案两个信号才认定");
});

test("detectUserGate: 普通页面返回 null", () => {
  assert.equal(detectUserGate([{ role: "button", name: "提交" }, { role: "heading", name: "订单" }]), null);
});

test("事件上下文：browserId / taskId / epoch / openerTabId 会被带上", () => {
  const bus = new EventBus();
  const ev = bus.push({ tabId: 5, type: "tab_created", payload: { url: "https://a/?t=1" },
    browserId: "port-17601", taskId: "T-1", epoch: 123, openerTabId: 4 });
  assert.equal(ev.browserId, "port-17601");
  assert.equal(ev.taskId, "T-1");
  assert.equal(ev.epoch, 123);
  assert.equal(ev.openerTabId, 4);
  assert.equal(ev.payload.url, "https://a/");
  assert.equal("taskId" in bus.push({ type: "navigation" }), true);
  assert.equal(bus.push({ type: "navigation" }).taskId, "");
});

test("EventBus: 队列溢出留下 gap，gapFor 能说出丢了哪段", () => {
  const bus = new EventBus({ max: 5 });
  for (let i = 0; i < 10; i += 1) bus.push({ type: "navigation", payload: { url: "https://x/" + i } });
  assert.equal(bus.seq, 10);
  assert.equal(bus.events.length, 5);
  const gap = bus.gapFor(0);
  assert.ok(gap.length >= 1);
  assert.equal(gap[0].from, 1);
  assert.equal(gap[0].to, 5);
  assert.equal(bus.gapFor(9).length, 0, "从 9 之后读没有缺口");
});

test("detectUserGate: 返回的 gate 一定带 evidence 数组", () => {
  const g = detectUserGate([{ role: "textbox", name: "密码", type: "password" }, { role: "button", name: "登录" }]);
  assert.ok(Array.isArray(g.evidence) && g.evidence.length > 0);
  assert.ok(g.evidence.every((e) => e && typeof e.kind === "string"));
});
