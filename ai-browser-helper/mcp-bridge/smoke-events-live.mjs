import { WebSocket } from "ws";

// 直连正在运行的 bridge（Cherry 拉起的那个），用合法扩展 Origin 冒充一个客户端，
// 直接发 events / wait_event 命令，验证第 5 项的功能。
const ws = new WebSocket("ws://127.0.0.1:17601", {
  headers: { Origin: "chrome-extension://aibcilgcgfdagfgddigmabjdcmpjjjif" },
});
let seq = 0;
const pending = new Map();
const send = (action, params = {}) => new Promise((resolve) => {
  const id = `p${++seq}`;
  pending.set(id, resolve);
  ws.send(JSON.stringify({ type: "command", id, action, params }));
});
ws.on("message", (raw) => {
  const m = JSON.parse(raw.toString());
  if (m.type === "result" && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
});
await new Promise((res, rej) => { ws.on("open", res); ws.on("error", rej); });
ws.send(JSON.stringify({ type: "hello", browserId: "probe-ev-xxx", browserName: "probe-ev", port: 17601 }));
await new Promise((r) => setTimeout(r, 500));

const ev = await send("events", { browserId: "port-17601" });
console.log("events:", JSON.stringify({ ok: ev.ok, seq: ev.seq, count: ev.count, sample: (ev.events || []).slice(-3) }).slice(0, 600));

const we = await send("wait_event", { types: ["dialog"], timeoutMs: 1500 });
console.log("wait_event timeout:", JSON.stringify({ ok: we.ok, timedOut: we.timedOut, nextSeq: we.nextSeq, error: (we.error || "").slice(0, 60) }).slice(0, 400));

ws.close();
process.exit(0);
