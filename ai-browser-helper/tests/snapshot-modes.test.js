import { test } from "node:test";
import assert from "node:assert/strict";
import {
  compressInteractive, diffSnapshots, suggestVisual, isTooLargeDiff, nodeKey,
} from "../src/cdp/snapshot-modes.js";

const N = (o) => ({ ref: 1, role: "button", name: "", frameId: "f1", backendNodeId: 1, ...o });

test("compressInteractive: 只留可交互 + 关键文本；StaticText 被丢掉", () => {
  const nodes = [
    N({ ref: 1, role: "button", name: "提交" }),
    N({ ref: 2, role: "StaticText", name: "一大段正文" }),
    N({ ref: 3, role: "heading", name: "订单详情" }),
    N({ ref: 4, role: "textbox", name: "手机号", value: "138" }),
  ];
  const out = compressInteractive(nodes);
  assert.deepEqual(out.map((x) => x.ref), [1, 3, 4]);
  assert.equal(out[0].name, "提交");
  assert.equal(out[2].value, "138");
});

test("compressInteractive: 空字段省略、name 截短、disabled/checked 带上", () => {
  const out = compressInteractive([
    N({ ref: 1, role: "button", name: "x".repeat(100), disabled: true }),
    N({ ref: 2, role: "checkbox", name: "同意", checked: true }),
  ]);
  assert.equal(out[0].name.length, 60);
  assert.equal(out[0].disabled, true);
  assert.equal(out[1].checked, true);
  assert.equal("value" in out[0], false);
});

test("compressInteractive: limit 截断", () => {
  const nodes = Array.from({ length: 10 }, (_, i) => N({ ref: i + 1, role: "button", name: "b" + i }));
  assert.equal(compressInteractive(nodes, { limit: 3 }).length, 3);
});

test("nodeKey 不含 ref（ref 会变）", () => {
  const a = N({ ref: 1, role: "button", name: "提交" });
  const b = N({ ref: 9, role: "button", name: "提交" });
  assert.equal(nodeKey(a), nodeKey(b));
  assert.notEqual(nodeKey(a), nodeKey(N({ ref: 1, role: "button", name: "取消" })));
});

test("diffSnapshots: 新增/消失/改变", () => {
  const prev = [
    N({ ref: 1, role: "button", name: "登录", backendNodeId: 11 }),
    N({ ref: 2, role: "checkbox", name: "记住我", backendNodeId: 12, checked: false }),
    N({ ref: 3, role: "button", name: "关闭", backendNodeId: 13 }),
  ];
  const next = [
    N({ ref: 1, role: "button", name: "登录", backendNodeId: 11 }),
    N({ ref: 2, role: "checkbox", name: "记住我", backendNodeId: 12, checked: true }),
    N({ ref: 3, role: "button", name: "注册", backendNodeId: 14 }),
  ];
  const d = diffSnapshots(prev, next);
  assert.deepEqual(d.added.map((x) => x.name), ["注册"]);
  assert.deepEqual(d.removed.map((x) => x.name), ["关闭"]);
  assert.equal(d.changed.length, 1);
  assert.match(d.changed[0].what.join(" "), /checked/);
  assert.equal(d.unchanged, 1);
});

test("diffSnapshots: 空对空不炸", () => {
  assert.deepEqual(diffSnapshots(null, null), { added: [], removed: [], changed: [], unchanged: 0 });
});

test("suggestVisual: 无名字按钮/图标 → 建议看截图；正常按钮不惊动", () => {
  assert.equal(suggestVisual([N({ role: "button", name: "提交" })]).suggested, false);
  const v = suggestVisual([N({ role: "button", name: "" })]);
  assert.equal(v.suggested, true);
  assert.match(v.reason, /没有名字/);
  const c = suggestVisual([N({ role: "canvas", name: "" })]);
  assert.equal(c.suggested, true);
  assert.match(c.reason, /canvas/);
});

test("isTooLargeDiff: 变化太多 → 应给全量快照", () => {
  const small = diffSnapshots(
    [N({ ref: 1, role: "button", name: "a", backendNodeId: 1 })],
    [N({ ref: 1, role: "button", name: "a", backendNodeId: 1 }), N({ ref: 2, role: "button", name: "b", backendNodeId: 2 })],
  );
  assert.equal(isTooLargeDiff(small, { min: 5 }), false);
  const big = { added: Array.from({ length: 8 }, (_, i) => ({ ref: i, name: "n" + i })), removed: [], changed: [], unchanged: 1 };
  assert.equal(isTooLargeDiff(big, { min: 5 }), true);
});

test("diffSnapshots: 节点移动（rect 变了）要报出来，不能因指纹不变就漏", () => {
  const prev = [N({ ref: 1, role: "button", name: "提交", backendNodeId: 7, rect: { left: 10, top: 20 } })];
  const next = [N({ ref: 1, role: "button", name: "提交", backendNodeId: 7, rect: { left: 200, top: 20 } })];
  const d = diffSnapshots(prev, next);
  assert.equal(d.changed.length, 1);
  assert.match(d.changed[0].what.join(" "), /moved/);
});
