import { test } from "node:test";
import assert from "node:assert/strict";

// pageOf 的分页规则（与 src/cdp/snapshot.js 一致）：
//  - ref 编号不跨页变化（ref = 全量里的序号 + 1）
//  - nextOffset 为 null 表示最后一页
//  - offset 超过总数时返回空页而不是报错
function pageOf(allNodes, { limit = 150, offset = 0 } = {}) {
  const total = allNodes.length;
  const size = Number(limit) > 0 ? Math.min(Number(limit), 500) : 150;
  const start = Math.max(0, Math.min(Number(offset) || 0, total));
  const nodes = allNodes.slice(start, start + size);
  const next = start + nodes.length;
  return { nodes, count: nodes.length, offset: start, total, nextOffset: next < total ? next : null, truncated: next < total };
}

const nodes = Array.from({ length: 350 }, (_, i) => ({ ref: i + 1, role: "button", name: "b" + i }));

test("第一页 150 条，nextOffset=150", () => {
  const p = pageOf(nodes);
  assert.equal(p.count, 150);
  assert.equal(p.nextOffset, 150);
  assert.equal(p.truncated, true);
  assert.equal(p.total, 350);
  assert.equal(p.nodes[0].ref, 1);
});

test("第二页 ref 编号连续不重复", () => {
  const p2 = pageOf(nodes, { offset: 150 });
  assert.equal(p2.count, 150);
  assert.equal(p2.nodes[0].ref, 151);
  assert.equal(p2.nextOffset, 300);
});

test("第三页是最后一页，nextOffset 为 null", () => {
  const p3 = pageOf(nodes, { offset: 300 });
  assert.equal(p3.count, 50);
  assert.equal(p3.nextOffset, null);
  assert.equal(p3.truncated, false);
});

test("三页拼起来正好是全部节点，无重复无遗漏", () => {
  const all = [];
  let offset = 0;
  for (;;) {
    const p = pageOf(nodes, { offset });
    all.push(...p.nodes);
    if (p.nextOffset === null) break;
    offset = p.nextOffset;
  }
  assert.equal(all.length, 350);
  assert.deepEqual(all.map((n) => n.ref), nodes.map((n) => n.ref));
});

test("offset 超出总数返回空页", () => {
  const p = pageOf(nodes, { offset: 9999 });
  assert.equal(p.count, 0);
  assert.equal(p.nextOffset, null);
});
