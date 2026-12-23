import { test } from "node:test";
import assert from "node:assert/strict";
import { simplifyAX } from "../src/cdp/snapshot.js";

const node = (role, name, extra = {}) => ({ role: { value: role }, name: { value: name }, backendDOMNodeId: 1, ...extra });

test("过滤 ignored 和空节点", () => {
  const out = simplifyAX([
    node("button", "发送"),
    { ...node("button", "隐藏"), ignored: true },
    node("generic", ""),
  ]);
  assert.equal(out.length, 1);
  assert.equal(out[0].name, "发送");
  assert.equal(out[0].ref, 1);
});

test("保留有名字的文本块", () => {
  const out = simplifyAX([node("heading", "标题"), node("textbox", "搜索框")]);
  assert.equal(out.length, 2);
  assert.deepEqual(out.map((n) => n.role), ["heading", "textbox"]);
});

test("disabled 状态被记录", () => {
  const out = simplifyAX([node("button", "提交", { properties: [{ name: "disabled", value: { value: true } }] })]);
  assert.equal(out[0].disabled, true);
});

test("超过上限截断", () => {
  const many = Array.from({ length: 500 }, (_, i) => node("button", "按钮" + i));
  const out = simplifyAX(many, { limit: 10 });
  assert.equal(out.length, 10);
});
