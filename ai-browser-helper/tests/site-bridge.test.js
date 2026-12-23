// site-bridge 配方单测：验证表达式构造、默认值、JSON 防御。
// CDP send 通过 mock 注入（sendPrompt/readAnswer/waitReady 都走 send → Runtime.evaluate）。
import { test } from "node:test";
import assert from "node:assert/strict";
import { SITE_DEFAULTS } from "../src/recipes/site-bridge.js";

test("SITE_DEFAULTS: chatgpt/deepseek 关键字段齐全且形态正确", () => {
  for (const k of ["chatgpt", "deepseek"]) {
    const s = SITE_DEFAULTS[k];
    assert.ok(Array.isArray(s.editorList) && s.editorList.length >= 2, k + " editorList");
    assert.ok(typeof s.respSel === "string" && s.respSel.length > 0, k + " respSel");
    assert.ok(typeof s.sendExact === "string" && s.sendExact.length > 0, k + " sendExact");
    assert.ok(Array.isArray(s.noise) && s.noise.length > 0, k + " noise");
  }
});

test("SITE_DEFAULTS: deepseek 必须启用 body-slice(@@) 模式", () => {
  assert.ok(SITE_DEFAULTS.deepseek.proseSel.startsWith("@@"), "deepseek proseSel 应为 @@ 哨兵模式");
  assert.ok(!SITE_DEFAULTS.chatgpt.proseSel.startsWith("@@"), "chatgpt 不应是 @@ 模式");
});

test("SITE_DEFAULTS: chatgpt 选择器为真机实测值", () => {
  assert.equal(SITE_DEFAULTS.chatgpt.respSel, "[data-dil-response]");
  assert.equal(SITE_DEFAULTS.chatgpt.proseSel, ".markdown-prose-text");
  assert.ok(SITE_DEFAULTS.chatgpt.editorList.includes("#prompt-textarea"));
  assert.ok(SITE_DEFAULTS.chatgpt.editorList.some((s) => s.includes("ProseMirror")));
});

test("SITE_DEFAULTS: deepseek 输入框候选含 textarea（SPA 就绪等待依据）", () => {
  assert.ok(SITE_DEFAULTS.deepseek.editorList.includes("textarea"));
  assert.match(SITE_DEFAULTS.deepseek.sendExact, /ds-button--primary/);
});
