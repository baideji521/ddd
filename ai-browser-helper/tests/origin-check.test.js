import { test } from "node:test";
import assert from "node:assert/strict";
import { isExtensionOrigin } from "../mcp-bridge/bridge.js";

test("接受合法的 chrome-extension 来源", () => {
  assert.equal(isExtensionOrigin("chrome-extension://aibcilgcgfdagfgddigmabjdcmpjjjif"), true);
  assert.equal(isExtensionOrigin("chrome-extension://abcdefghijklmnopabcdefghijklmnop"), true);
});

test("拒绝普通网页来源", () => {
  assert.equal(isExtensionOrigin("https://evil.example.com"), false);
  assert.equal(isExtensionOrigin("http://localhost:3000"), false);
});

test("拒绝空/畸形来源", () => {
  assert.equal(isExtensionOrigin(undefined), false);
  assert.equal(isExtensionOrigin(""), false);
  assert.equal(isExtensionOrigin("chrome-extension://"), false);
  assert.equal(isExtensionOrigin("chrome-extension://SHORT"), false);
  assert.equal(isExtensionOrigin("chrome-extension://" + "z".repeat(32)), false); // 只能 a-p
});

test("尾巴多余内容也拒绝", () => {
  assert.equal(isExtensionOrigin("chrome-extension://aibcilgcgfdagfgddigmabjdcmpjjjif/evil"), false);
});
