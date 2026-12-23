#!/usr/bin/env node
// 常驻桥（2026-12-22 Ha架构定版）：全系统只有一个桥。
// 桥监听 17601-17610 接 AI好帮手扩展，监听共享口 17698 接所有 MCP 客户端。
// MCP 永不监听 17601-17610、永不报端口占用。
// 链：1号 → MCP（客户端） → 桥（中转/解释器，本进程） → AI好帮手扩展 → 浏览器。
// 已有桥在跑时本进程自动退出（单实例靠端口绑定），不抢、不杀已有桥。
import { Bridge, SHARED_PORT } from "./bridge.js";
import { fingerprintOf, writeFingerprint, clearFingerprint, defaultFingerprintPath } from "./lifecycle.js";

const log = (...a) => process.stderr.write("[常驻桥] " + a.join(" ") + "\n");
const bridge = new Bridge({ log });
const ports = await bridge.listen();
if (!ports.length && bridge.sharedClient) {
  log(`已有常驻桥在跑（共享口${SHARED_PORT}），本进程退出，不抢端口`);
  process.exit(0);
}
if (!ports.length) {
  log("⚠ 常驻桥启动失败：扩展口与共享口都无响应，退出等看门狗/下次拉起");
  process.exit(1);
}
const FP_FILE = defaultFingerprintPath();
writeFingerprint(FP_FILE, fingerprintOf({
  pid: process.pid, startedAt: Date.now(), entry: "mcp-bridge/bridge-server.mjs" }));
log(`常驻桥就绪 pid=${process.pid} 扩展口=${ports.join(",")} 共享口=${SHARED_PORT}（MCP客户端连这里）`);
const cleanup = () => { try { clearFingerprint(FP_FILE, process.pid); } catch {} };
process.on("exit", cleanup);
process.on("SIGINT", () => { cleanup(); process.exit(0); });
process.on("SIGTERM", () => { cleanup(); process.exit(0); });
// 常驻不退出
setInterval(() => {}, 1 << 30);
