import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { validateUpload, acceptMatches, publicFileMeta } from "../src/cdp/upload.js";

// validateUpload 现在不 import node:fs（扩展会加载它）；Node 侧通过 statFn 注入文件系统检查
const statFn = (p) => fs.statSync(p);

const dir = fs.mkdtempSync(path.join(os.tmpdir(), "abh-upload-"));
const f1 = path.join(dir, "a.png");
const f2 = path.join(dir, "b.txt");
fs.writeFileSync(f1, "x");
fs.writeFileSync(f2, "hello world");
const sub = path.join(dir, "sub");
fs.mkdirSync(sub);

const P = (o = {}) => ({ id: "P-1", type: "file_chooser", status: "pending", expiresAt: Date.now() + 60000, ...o });

test("validateUpload: 正常单文件通过（返回 meta）", () => {
  const r = validateUpload({ statFn, pending: P(), files: [f1] });
  assert.equal(r.ok, true);
  assert.equal(r.meta[0].name, "a.png");
  assert.equal(r.meta[0].size, 1);
});

test("validateUpload: 没 pending 或类型不对 → no_pending", () => {
  assert.equal(validateUpload({ statFn, pending: null, files: [f1] }).errorCode, "no_pending");
  assert.equal(validateUpload({ statFn, pending: P({ type: "dialog" }), files: [f1] }).errorCode, "no_pending");
});

test("validateUpload: 过期 / pendingId 不匹配", () => {
  assert.equal(validateUpload({ statFn, pending: P({ expiresAt: Date.now() - 1 }), files: [f1] }).errorCode, "pending_expired");
  assert.equal(validateUpload({ statFn, pending: P(), pendingId: "P-9", files: [f1] }).errorCode, "pending_mismatch");
  assert.equal(validateUpload({ statFn, pending: P(), pendingId: "P-1", files: [f1] }).ok, true);
});

test("validateUpload: 单文件 input 给两个 → too_many；multiple 就允许", () => {
  assert.equal(validateUpload({ statFn, pending: P(), files: [f1, f2], multiple: false }).errorCode, "too_many");
  assert.equal(validateUpload({ statFn, pending: P(), files: [f1, f2], multiple: true }).ok, true);
});

test("validateUpload: 文件不存在 / 是目录 → file_not_found / not_a_file", () => {
  assert.equal(validateUpload({ statFn, pending: P(), files: [path.join(dir, "nope.png")] }).errorCode, "file_not_found");
  assert.equal(validateUpload({ statFn, pending: P(), files: [sub] }).errorCode, "not_a_file");
});

test("validateUpload: 敏感路径（.env / id_rsa / .pem）→ not_allowed", () => {
  const env = path.join(dir, ".env");
  fs.writeFileSync(env, "SECRET=1");
  assert.equal(validateUpload({ statFn, pending: P(), files: [env] }).errorCode, "not_allowed");
  const pem = path.join(dir, "key.pem");
  fs.writeFileSync(pem, "x");
  assert.equal(validateUpload({ statFn, pending: P(), files: [pem] }).errorCode, "not_allowed");
});

test("validateUpload: 不在 allowedDirs → not_allowed；在里面就通过", () => {
  const allowed = [dir];
  assert.equal(validateUpload({ statFn, pending: P(), files: [f1], allowedDirs: allowed }).ok, true);
  const other = fs.mkdtempSync(path.join(os.tmpdir(), "abh-other-"));
  const g = path.join(other, "x.png"); fs.writeFileSync(g, "x");
  assert.equal(validateUpload({ statFn, pending: P(), files: [g], allowedDirs: allowed }).errorCode, "not_allowed");
});

test("validateUpload: accept 扩展名不匹配 → accept_mismatch", () => {
  assert.equal(validateUpload({ statFn, pending: P(), files: [f1], accept: "image/*" }).ok, true);
  assert.equal(validateUpload({ statFn, pending: P(), files: [f2], accept: ".png,.jpg" }).errorCode, "accept_mismatch");
  assert.equal(validateUpload({ statFn, pending: P(), files: [f1], accept: ".png" }).ok, true);
});

test("validateUpload: 超过大小上限 → too_large", () => {
  assert.equal(validateUpload({ statFn, pending: P(), files: [f2], maxBytes: 3 }).errorCode, "too_large");
});

test("acceptMatches: 空 accept 全过；通配放行；扩展名严格", () => {
  assert.equal(acceptMatches("", "a.txt"), true);
  assert.equal(acceptMatches("image/*", "a.png"), true);
  assert.equal(acceptMatches(".pdf", "a.PDF"), true);
  assert.equal(acceptMatches(".pdf", "a.txt"), false);
});

test("publicFileMeta: 只回文件名和大小，不漏完整路径", () => {
  const r = validateUpload({ statFn, pending: P(), files: [f1] });
  const m = publicFileMeta(r.meta);
  assert.deepEqual(m, [{ name: "a.png", size: 1 }]);
  assert.equal(JSON.stringify(m).includes(dir), false);
});

import { settleUploadResult } from "../src/cdp/upload.js";

test("settleUploadResult: input 复核失败 → pending 保留不结算", () => {
  const r = settleUploadResult({ inputOk: false });
  assert.equal(r.status, "pending");
  assert.equal(r.uploadApplied, false);
  assert.equal(r.retryable, false);
});

test("settleUploadResult: input ok 且无 expect → resolved", () => {
  assert.equal(settleUploadResult({ inputOk: true, hasExpect: false }).status, "resolved");
  assert.equal(settleUploadResult({ inputOk: true, hasExpect: false }).uploadApplied, true);
});

test("settleUploadResult: input ok 且 expect 达成 → resolved", () => {
  assert.equal(settleUploadResult({ inputOk: true, hasExpect: true, expectOk: true }).status, "resolved");
});

test("settleUploadResult: input ok 但 expect 超时 → applied_unverified（禁止自动重传）", () => {
  const r = settleUploadResult({ inputOk: true, hasExpect: true, expectOk: false, timedOut: true });
  assert.equal(r.status, "applied_unverified");
  assert.equal(r.uploadApplied, true);
  assert.equal(r.errorCode, "timeout");
  assert.equal(r.retryable, false);
  assert.match(r.nextAction, /禁止自动重复上传/);
});
