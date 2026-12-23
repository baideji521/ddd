import { test } from "node:test";
import assert from "node:assert/strict";
import { canResumeByProbe } from "../src/cdp/pending.js";

const P = () => ({ id: "P-1", type: "file_chooser", status: "pending" });

test("canResumeByProbe: file_chooser input 空 → 拒绝（默认）", () => {
  const r = canResumeByProbe(P(), { ok: true, inputHasFiles: false });
  assert.equal(r.ok, false);
  assert.match(r.reason, /还没有文件/);
});

test("canResumeByProbe: 站点清空 input + 有页面证据 → 允许恢复（DeepSeek/ChatGPT 上传后转预览）", () => {
  const r = canResumeByProbe(P(), { ok: true, inputHasFiles: false, siteClearedInput: true, evidence: ["img:a.png"] });
  assert.equal(r.ok, true);
  assert.match(r.reason, /预览/);
});

test("canResumeByProbe: input 有文件 → 允许", () => {
  assert.equal(canResumeByProbe(P(), { ok: true, inputHasFiles: true }).ok, true);
});

test("canResumeByProbe: 页面探测失败 → 拒绝", () => {
  assert.equal(canResumeByProbe(P(), { ok: false }).ok, false);
});
