import { test } from "node:test";
import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { attachHeartbeat, HEARTBEAT_INTERVAL_MS } from "../mcp-bridge/bridge.js";

// 假的 ws：够 attachHeartbeat 用就行（EventEmitter + readyState + send + terminate）
function fakeWs() {
  const ws = new EventEmitter();
  ws.readyState = 1;
  ws.sent = [];
  ws.terminated = false;
  ws.send = (s) => ws.sent.push(JSON.parse(s));
  ws.terminate = () => { ws.terminated = true; ws.readyState = 3; ws.emit("close"); };
  return ws;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

test("心跳间隔默认 20 秒（Chrome 116+ 收到 WS 消息会重置 SW 空闲计时器）", () => {
  assert.equal(HEARTBEAT_INTERVAL_MS, 20000);
});

test("每个周期发一次 ping；收到 pong 就重置漏答计数", async () => {
  const ws = fakeWs();
  const stop = attachHeartbeat(ws, { intervalMs: 15, maxMissed: 3 });
  await sleep(60);
  assert.ok(ws.sent.filter((m) => m.type === "ping").length >= 2, "应该发了至少 2 次 ping");
  // 每次都回 pong：永远不该被 terminate
  for (let i = 0; i < 5; i += 1) {
    ws.emit("message", Buffer.from(JSON.stringify({ type: "pong" })));
    await sleep(16);
  }
  stop();
  assert.equal(ws.terminated, false);
});

test("连续漏答 pong 超过 maxMissed 就 terminate 并回调 onDead", async () => {
  const ws = fakeWs();
  let dead = 0;
  const stop = attachHeartbeat(ws, { intervalMs: 10, maxMissed: 2, onDead: () => { dead += 1; } });
  await sleep(80); // 足够 4+ 个周期：无一 pong → 第 3 次（>maxMissed）就断
  assert.equal(ws.terminated, true);
  assert.equal(dead, 1);
  stop();
});

test("stop() 之后不再发 ping", async () => {
  const ws = fakeWs();
  const stop = attachHeartbeat(ws, { intervalMs: 10, maxMissed: 5 });
  await sleep(25);
  stop();
  const n = ws.sent.length;
  await sleep(40);
  assert.equal(ws.sent.length, n);
});

test("连接已断（readyState!==1）时跳过，不发 ping", async () => {
  const ws = fakeWs();
  ws.readyState = 3;
  const stop = attachHeartbeat(ws, { intervalMs: 10, maxMissed: 2 });
  await sleep(35);
  stop();
  assert.equal(ws.sent.length, 0);
});
