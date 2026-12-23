import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import net from "node:net";
import {
  fingerprintOf, sameProcess, isAlive, portInUse, detectStaleBridge,
  writeFingerprint, readFingerprint, clearFingerprint, defaultFingerprintPath,
} from "../mcp-bridge/lifecycle.js";

const tmpFile = (n) => path.join(fs.mkdtempSync(path.join(os.tmpdir(), "abh-lc-")), n);

test("fingerprintOf / sameProcess: 同 pid+entry+时间相近才算同一进程（防 pid 复用）", () => {
  const a = fingerprintOf({ pid: 100, startedAt: 1000, entry: "index.js" });
  const b = fingerprintOf({ pid: 100, startedAt: 1500, entry: "index.js" });
  const c = fingerprintOf({ pid: 100, startedAt: 1000, entry: "other.js" });
  assert.equal(sameProcess(a, b), true);
  assert.equal(sameProcess(a, c), false);
  assert.equal(sameProcess(a, fingerprintOf({ pid: 101, startedAt: 1000, entry: "index.js" })), false);
});

test("isAlive: 自己的 pid 活着；不存在的 pid 死了", () => {
  assert.equal(isAlive(process.pid), true);
  assert.equal(isAlive(999999), false);
});

test("portInUse: 起一个监听 → true；关掉 → false", async () => {
  const srv = net.createServer();
  await new Promise((r) => srv.listen(0, "127.0.0.1", r));
  const port = srv.address().port;
  assert.equal(await portInUse(port), true);
  await new Promise((r) => srv.close(r));
  assert.equal(await portInUse(port), false);
});

test("detectStaleBridge: 没有指纹文件 → 不是我们的小桥（不碰）", () => {
  const f = tmpFile("bridge.json");
  assert.deepEqual(detectStaleBridge({ fpFile: f, port: 17601 }), { stale: false, reason: "no_fingerprint" });
});

test("detectStaleBridge: 指纹里的 pid 死了 → stale（可清）", () => {
  const f = tmpFile("bridge.json");
  writeFingerprint(f, fingerprintOf({ pid: 999999, startedAt: 1, entry: "index.js" }));
  const r = detectStaleBridge({ fpFile: f, port: 17601, probePid: () => false });
  assert.equal(r.stale, true);
  assert.equal(r.reason, "pid_dead");
  assert.equal(r.pid, 999999);
});

test("detectStaleBridge: 指纹里的 pid 还活着 → 不是僵死（让人家继续用）", () => {
  const f = tmpFile("bridge.json");
  writeFingerprint(f, fingerprintOf({ pid: 4242, startedAt: 1, entry: "index.js" }));
  const r = detectStaleBridge({ fpFile: f, port: 17601, probePid: () => true });
  assert.equal(r.stale, false);
  assert.equal(r.reason, "alive");
});

test("detectStaleBridge: 指纹文件损坏 → stale（可清）", () => {
  const f = tmpFile("bridge.json");
  fs.writeFileSync(f, "{not json");
  assert.equal(detectStaleBridge({ fpFile: f, port: 17601 }).stale, true);
});

test("write/read/clearFingerprint: 自己能清自己的；别人的指纹不清", () => {
  const f = tmpFile("bridge.json");
  writeFingerprint(f, fingerprintOf({ pid: 777, startedAt: 5, entry: "x.js" }));
  assert.equal(readFingerprint(f).pid, 777);
  assert.equal(clearFingerprint(f, process.pid), false, "不是自己的指纹不能清");
  assert.ok(fs.existsSync(f));
  assert.equal(clearFingerprint(f, 777), true);
  assert.equal(fs.existsSync(f), false);
});

test("defaultFingerprintPath: 在 ~/.ai-browser-helper/bridge.json", () => {
  assert.ok(defaultFingerprintPath().endsWith(path.join(".ai-browser-helper", "bridge.json")));
});
