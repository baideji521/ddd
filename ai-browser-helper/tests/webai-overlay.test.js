// 网页 AI 专门窗口 overlay 核心逻辑单测（任务单提取/危险判定/配方）。
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const src = readFileSync(new URL("../src/overlay/webai-overlay.js", import.meta.url), "utf8");
const sandbox = {};
vm.createContext(sandbox);
vm.runInContext(src, sandbox);
const core = sandbox.__abhWebaiCore;

test("overlay 核心逻辑已导出", () => {
  assert.ok(core);
  assert.equal(core.MAX_LOOPS, 10);
});

test("extractTask: JSON 代码块任务单", () => {
  const t = core.extractTask('好的\n```json\n{"id":"a1","type":"python","code":"print(1)"}\n```');
  assert.equal(t.id, "a1");
  assert.equal(t.type, "python");
});

test("extractTask: 无任务单返回 null，普通 JSON 不误判", () => {
  assert.equal(core.extractTask("干完了"), null);
  assert.equal(core.extractTask('```json\n{"ok":true}\n```'), null);
});

test("isDangerous: 删文件/危险词命中，普通单不命中", () => {
  assert.equal(core.isDangerous({ type: "file", op: "delete", path: "x" }), true);
  assert.equal(core.isDangerous({ type: "shell", command: "shutdown /s" }), true);
  assert.equal(core.isDangerous({ type: "python", code: "print('ok')" }), false);
  assert.equal(core.isDangerous(null), true);
});

test("配方: deepseek/gemini 编辑器与发送键齐全", () => {
  for (const k of ["deepseek", "gemini"]) {
    assert.ok(core.RECIPES[k].editors.length >= 2, k);
    assert.ok(core.RECIPES[k].answers.length >= 2, k);
    assert.ok(core.RECIPES[k].sends.length >= 1, k);
  }
});

test("receiptMessage: 带回执与下一步指令", () => {
  const m = core.receiptMessage({ ok: true });
  assert.match(m, /签到中心回执/);
  assert.match(m, /换新 id/);
});

test("Gemini 发送键选择器含完整配方（mat-mdc/mattooltip）", () => {
  const sends = core.RECIPES.gemini.sends.join(" ");
  assert.match(sends, /mat-mdc-icon-button/);
  assert.match(sends, /mattooltip/);
  assert.match(sends, /send-button-container/);
});

test("scoreSendCandidate: 发送键高分，停止/录音/搜索/不可见/禁用拒绝", () => {
  const skip = core.RECIPES.gemini.sendSkip;
  const ok = { label: "发送消息", cls: "mat-mdc-icon-button", visible: true, disabled: false, nearEditor: true, rightOfEditor: true };
  assert.ok(core.scoreSendCandidate(ok, skip) >= 90);
  for (const bad of ["停止生成", "录音", "联网搜索", "上传文件", "新对话"]) {
    assert.equal(core.scoreSendCandidate({ ...ok, label: bad }, skip), -1, bad);
  }
  assert.equal(core.scoreSendCandidate({ ...ok, visible: false }, skip), -1);
  assert.equal(core.scoreSendCandidate({ ...ok, disabled: true }, skip), -1);
  assert.equal(core.scoreSendCandidate({ label: "", cls: "icon-btn", visible: true, disabled: false }, skip), 0);
});

test("布局: 只盖中间聊天列 + CSS 后代选择器正确", () => {
  assert.match(src, /width:min\(860px,92vw\)/);
  assert.match(src, /top:64px;bottom:24px/);
  assert.doesNotMatch(src, /#abh-webai-root\{position:fixed;inset:0/);
  assert.match(src, /#abh-webai-root \.bar\{/);
  assert.match(src, /#abh-webai-root \.msg\{/);
  assert.match(src, /#abh-webai-root \.foot\{/);
  assert.match(src, /隐藏面板/);
  assert.match(src, /abh-webai-toggle/);
});

test("Gemini 回车兜底与 Quill insertText 存在", () => {
  assert.match(src, /execCommand\("insertText"/);
  assert.match(src, /回车发送兜底/);
  assert.match(src, /pressEnter/);
});
