import { test } from "node:test";
import assert from "node:assert/strict";
import { extractJson } from "../src/recipes/extract-json.js";

test("围栏 json 能解析", () => {
  assert.deepEqual(extractJson("```json\n{\"a\":1}\n```"), { a: 1 });
});
test("裸 json 能解析", () => {
  assert.deepEqual(extractJson("答案是 {\"a\":1,\"b\":[2,3]} 完"), { a: 1, b: [2, 3] });
});
test("字符串里的花括号不干扰", () => {
  assert.deepEqual(extractJson("{\"t\":\"用 { 占位}\"}"), { t: "用 { 占位}" });
});
test("多个 json 取第一个能解析的顶层对象", () => {
  assert.deepEqual(extractJson("{\"x\":1} 和 {\"y\":2}"), { x: 1 });
});
test("没有 json 返回 null", () => {
  assert.equal(extractJson("没有结构"), null);
  assert.equal(extractJson(""), null);
});
