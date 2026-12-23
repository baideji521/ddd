// 小桥进程指纹与僵死自愈（对标 nekoro-browser 的 lifecycle.py，2026-12-19）
// 问题：小桥（MCP server）进程被强杀/崩溃后可能留下「监听端口但没人处理」或「已死但端口还在 TIME_WAIT」
//       → 新的 MCP 进程 listen 全部 EADDRINUSE → 扩展连不上（实测踩过：Cherry 的 bridge 起不来）。
// 做法：写一个小 pid/指纹文件；新进程发现端口被占时，读它看占着的是不是「同一条小桥」，
//       是且已经僵死 → 尝试清掉；不是（别人的进程）→ 不碰。
import fs from "node:fs";
import net from "node:net";
import path from "node:path";
import os from "node:os";

/** 进程指纹：pid + 启动时间 + 入口脚本（防 pid 复用误判，nekoro 的「process fingerprint」）。 */
export function fingerprintOf({ pid = process.pid, startedAt = Date.now(), entry = "" } = {}) {
  return { pid: Number(pid), startedAt: Number(startedAt) || 0, entry: String(entry || "").slice(0, 300) };
}

export function sameProcess(a, b) {
  if (!a || !b) return false;
  return Number(a.pid) === Number(b.pid)
    && String(a.entry || "") === String(b.entry || "")
    && Math.abs(Number(a.startedAt || 0) - Number(b.startedAt || 0)) < 5000;
}

/** 这个 pid 还活着吗（Windows/Unix 通用：process.kill(pid, 0)）。 */
export function isAlive(pid) {
  try { process.kill(Number(pid), 0); return true; } catch (e) { return e && e.code === "EPERM"; }
}

/** 端口上有人监听吗（纯 TCP 探）。 */
export function portInUse(port, host = "127.0.0.1", timeoutMs = 600) {
  return new Promise((resolve) => {
    const s = net.connect({ port: Number(port), host });
    const done = (v) => { try { s.destroy(); } catch {} resolve(v); };
    s.setTimeout(timeoutMs);
    s.once("connect", () => done(true));
    s.once("timeout", () => done(false));
    s.once("error", () => done(false));
  });
}

/**
 * 判断「占着这个端口的，是不是一条已经僵死的旧小桥」。
 * 返回 { stale:boolean, reason, pid? }
 * - 指纹文件不存在 → 不是我们的小桥（stale=false）
 * - 指纹里的 pid 还活着 → 不是僵死（stale=false，让人家继续用）
 * - 指纹里 pid 死了 或 指纹对不上当前进程 → stale=true（可以清理）
 */
export function detectStaleBridge({ fpFile, port, probePid = isAlive } = {}) {
  if (!fpFile || !fs.existsSync(fpFile)) return { stale: false, reason: "no_fingerprint" };
  let fp = null;
  try { fp = JSON.parse(fs.readFileSync(fpFile, "utf8")); } catch { return { stale: true, reason: "bad_fingerprint" }; }
  if (!fp || !fp.pid) return { stale: true, reason: "empty_fingerprint" };
  if (!probePid(fp.pid)) return { stale: true, reason: "pid_dead", pid: fp.pid };
  return { stale: false, reason: "alive", pid: fp.pid, port };
}

export function writeFingerprint(fpFile, fp) {
  try {
    fs.mkdirSync(path.dirname(fpFile), { recursive: true });
    fs.writeFileSync(fpFile, JSON.stringify(fp, null, 1));
    return true;
  } catch { return false; }
}

export function readFingerprint(fpFile) {
  try { return JSON.parse(fs.readFileSync(fpFile, "utf8")); } catch { return null; }
}

export function clearFingerprint(fpFile, myPid = process.pid) {
  try {
    const fp = readFingerprint(fpFile);
    if (fp && Number(fp.pid) !== Number(myPid)) return false;   // 别人的指纹，不动
    fs.unlinkSync(fpFile);
    return true;
  } catch { return false; }
}

/** 默认指纹文件位置：~/.ai-browser-helper/bridge.json（跨 MCP 进程共享）。 */
export function defaultFingerprintPath() {
  return path.join(os.homedir(), ".ai-browser-helper", "bridge.json");
}
