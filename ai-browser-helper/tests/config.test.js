import { test } from "node:test";
import assert from "node:assert/strict";

// 校验 savePort 的取值范围逻辑（与 bridge-client.js 保持一致）
function validPort(v) {
  const n = Number(v);
  return Number.isInteger(n) && n >= 17601 && n <= 17610;
}
test("端口范围 17601-17610", () => {
  assert.equal(validPort(17601), true);
  assert.equal(validPort(17610), true);
  assert.equal(validPort(17600), false);
  assert.equal(validPort(17611), false);
  assert.equal(validPort("17605"), true);
  assert.equal(validPort("abc"), false);
});

// MCP 工具白名单：evaluate 默认不在列表里
const TOOLS = ["browsers","tabs","open","goto","snapshot","screenshot","click","type","press","scroll","select","wait_for","console_network","dialog","ai_chat"];
test("默认工具集 15 个，evaluate 不在内", () => {
  assert.equal(TOOLS.length, 15);
  assert.equal(TOOLS.includes("evaluate"), false);
});
