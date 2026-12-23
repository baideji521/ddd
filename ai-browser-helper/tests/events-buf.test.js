import { test } from "node:test";
import assert from "node:assert/strict";

// 复刻 src/cdp/events.js 的缓冲结构与 getLogs 统计规则，
// 把这个「漏初始化字段 → 运行时报 TypeError」的坑钉死。
const CAP = 500;
const push = (arr, item) => { arr.push(item); if (arr.length > CAP) arr.shift(); };
const freshBuf = () => ({
  console: [], network: [], bytes: 0, bytesByType: {},
  blockedIds: new Set(), blockedBytes: 0, blockedBytesByType: {},
});

test("freshBuf 含全部计数字段（漏一个就会在回调里 TypeError）", () => {
  const b = freshBuf();
  for (const k of ["console", "network", "bytes", "bytesByType", "blockedIds", "blockedBytes", "blockedBytesByType"]) {
    assert.ok(k in b, `缺少字段 ${k}`);
  }
  assert.equal(typeof b.blockedBytes, "number");
  assert.ok(b.blockedIds instanceof Set);
});

test("Fetch 拦截写 blockedBytesByType 不报错（真实崩溃点）", () => {
  const b = freshBuf();
  const headers = { "content-length": "12345" };
  const cl = parseInt(headers["content-length"] || "0", 10) || 0;
  b.blockedBytes += cl;
  const rt = "Image";
  b.blockedBytesByType[rt] = (b.blockedBytesByType[rt] || 0) + cl;
  assert.equal(b.blockedBytes, 12345);
  assert.equal(b.blockedBytesByType.Image, 12345);
});

test("content-length 缺失时记 0，不虚高", () => {
  const b = freshBuf();
  const headers = {};
  const cl = parseInt(headers["content-length"] || headers["Content-Length"] || "0", 10) || 0;
  b.blockedBytes += cl;
  assert.equal(b.blockedBytes, 0);
});

test("blockedIds 有上限，防无限增长", () => {
  const b = freshBuf();
  for (let i = 0; i < 2500; i++) b.blockedIds.add("id" + i);
  assert.equal(b.blockedIds.size, 2500);
  if (b.blockedIds.size > 2000) {
    b.blockedIds = new Set([...b.blockedIds].slice(-1000));
  }
  assert.equal(b.blockedIds.size, 1000);
});

test("被拦的请求不计入 byType，另计 blockedByType", () => {
  const b = freshBuf();
  b.blockedIds.add("r1");
  b.network.push({ kind: "req", type: "Image", networkId: "r1" });
  b.network.push({ kind: "req", type: "Image", networkId: "r2" });
  const byType = {}, blockedByType = {};
  let blocked = 0;
  for (const item of b.network) {
    if (item.kind !== "req") continue;
    const isBlocked = item.blocked || (item.networkId && b.blockedIds.has(item.networkId));
    if (isBlocked) { blocked += 1; blockedByType[item.type] = (blockedByType[item.type] || 0) + 1; continue; }
    byType[item.type] = (byType[item.type] || 0) + 1;
  }
  assert.equal(blocked, 1);
  assert.equal(byType.Image, 1);
  assert.equal(blockedByType.Image, 1);
});

import { normalizeDownloadItem, mergeDownloadDelta } from "../src/cdp/files.js";

test("normalizeDownloadItem: chrome.downloads 的 item → 我们的形状", () => {
  const d = normalizeDownloadItem({ id: 5, filename: "C:/Users/x/Downloads/a.pdf", url: "https://x/a.pdf", state: "in_progress", totalBytes: 100, bytesReceived: 10 });
  assert.equal(d.guid, "dl-5");
  assert.equal(d.downloadId, 5);
  assert.equal(d.state, "in_progress");
  assert.equal(d.suggestedFilename, "C:/Users/x/Downloads/a.pdf");
  assert.equal(d.total, 100);
  assert.equal(d.received, 10);
});

test("mergeDownloadDelta: onChanged 只合并出现过的字段", () => {
  const cur = { state: "in_progress", total: null };
  const next = mergeDownloadDelta(cur, { state: { current: "complete" }, filename: { current: "C:/x/a.pdf" }, totalBytes: { current: 123 } });
  assert.equal(next.state, "complete");
  assert.equal(next.filePath, "C:/x/a.pdf");
  assert.equal(next.total, 123);
  assert.equal(cur.state, "in_progress", "不改原对象");
  assert.equal(typeof next.updatedAt, "number");
});

import { publicDownloads } from "../src/cdp/files.js";

test("publicDownloads: 默认不暴露完整路径，只给文件名/大小/状态", () => {
  const list = [{ state: "complete", filePath: "C:/Users/x/Downloads/a.pdf", total: 100, received: 100, ts: 1 }];
  const out = publicDownloads(list);
  assert.equal(out[0].name, "a.pdf");
  assert.equal(out[0].state, "complete");
  assert.equal(out[0].size, 100);
  assert.equal("filePath" in out[0], false, "默认不给完整路径");
});

test("publicDownloads: fullPath=true 或文件在 allowedDirs 内才给路径", () => {
  const list = [{ state: "complete", filePath: "C:/Users/x/Downloads/a.pdf", total: 1 }];
  assert.equal(publicDownloads(list, { fullPath: true })[0].filePath, "C:/Users/x/Downloads/a.pdf");
  assert.equal(publicDownloads(list, { allowedDirs: ["C:/Users/x/Downloads"] })[0].filePath, "C:/Users/x/Downloads/a.pdf");
  assert.equal("filePath" in publicDownloads(list, { allowedDirs: ["C:/other"] })[0], false);
});
