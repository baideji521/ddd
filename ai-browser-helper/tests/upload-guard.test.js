import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { guardUploadPaths, recheckUploadIdentity } from "../mcp-bridge/upload-guard.js";

function tmp() { return fs.mkdtempSync(path.join(os.tmpdir(), "abh-guard-")); }

test("guardUploadPaths: 正常文件通过，返回 real 路径", () => {
  const d = tmp();
  const f = path.join(d, "a.txt"); fs.writeFileSync(f, "hi");
  const r = guardUploadPaths({ files: [f], allowedDirs: [d] });
  assert.equal(r.ok, true);
  assert.equal(r.resolved[0].input, f);
  assert.equal(r.resolved[0].size, 2);
  assert.equal(path.basename(r.resolved[0].real), "a.txt");
  assert.equal(fs.existsSync(r.resolved[0].real), true);
});

test("guardUploadPaths: .. 路径穿越被拒（resolve 后不在 allowedDirs 内）", () => {
  const d = tmp();
  const sub = path.join(d, "sub"); fs.mkdirSync(sub);
  const outside = path.join(d, "secret.txt"); fs.writeFileSync(outside, "x");
  const r = guardUploadPaths({ files: [path.join(sub, "..", "secret.txt")], allowedDirs: [sub] });
  assert.equal(r.ok, false);
  assert.equal(r.errorCode, "not_allowed");
});

test("guardUploadPaths: 符号链接指向 allowedDirs 之外 → 被拒", () => {
  const d = tmp();
  const allowed = path.join(d, "allowed"); fs.mkdirSync(allowed);
  const secret = path.join(d, "secret.txt"); fs.writeFileSync(secret, "x");
  const link = path.join(allowed, "link.txt");
  try { fs.symlinkSync(secret, link); } catch { return; }  // 无权限建链接就跳过
  const r = guardUploadPaths({ files: [link], allowedDirs: [allowed] });
  assert.equal(r.ok, false, "符号链接指到外面应被拒");
  assert.equal(r.errorCode, "not_allowed");
});

test("guardUploadPaths: 大小写不同的路径（Windows 不敏感）视为同一目录", () => {
  const d = tmp();
  const f = path.join(d, "A.txt"); fs.writeFileSync(f, "x");
  const r = guardUploadPaths({ files: [f], allowedDirs: [d.toUpperCase()] });
  assert.equal(r.ok, true, "大小写不同但同一目录应通过");
});

test("guardUploadPaths: 目录不是文件 → not_a_file", () => {
  const d = tmp();
  const sub = path.join(d, "sub"); fs.mkdirSync(sub);
  assert.equal(guardUploadPaths({ files: [sub], allowedDirs: [d] }).errorCode, "not_a_file");
});

test("guardUploadPaths: 超过大小上限 → too_large", () => {
  const d = tmp();
  const f = path.join(d, "big.bin"); fs.writeFileSync(f, Buffer.alloc(100));
  assert.equal(guardUploadPaths({ files: [f], allowedDirs: [d], maxBytes: 10 }).errorCode, "too_large");
});

test("recheckUploadIdentity: 文件大小变了 → unknown_outcome", () => {
  const d = tmp();
  const f = path.join(d, "a.txt"); fs.writeFileSync(f, "hi");
  const r = guardUploadPaths({ files: [f], allowedDirs: [d] });
  assert.equal(recheckUploadIdentity(r.resolved).ok, true);
  fs.writeFileSync(f, "hi-more-bytes");
  const r2 = recheckUploadIdentity(r.resolved);
  assert.equal(r2.ok, false);
  assert.equal(r2.errorCode, "unknown_outcome");
});

test("recheckUploadIdentity: 文件被删 → unknown_outcome", () => {
  const d = tmp();
  const f = path.join(d, "a.txt"); fs.writeFileSync(f, "hi");
  const r = guardUploadPaths({ files: [f], allowedDirs: [d] });
  fs.unlinkSync(f);
  assert.equal(recheckUploadIdentity(r.resolved).errorCode, "unknown_outcome");
});
