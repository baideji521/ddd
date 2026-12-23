import { WebSocket } from "ws";

// 用「只读查询」的方式问 29192 的桥：连上 17601 并发送 hello，
// 桥会回 hello-ack，里面带 browsers: 当前已连接的浏览器列表。
// 注意：这会在桥的 clients Map 里新增一个 id=probe-xxx 的条目（临时），
// 断开后 onclose 会把它清掉并把 broadcast 恢复原状。
const ws = new WebSocket("ws://127.0.0.1:17601", { headers: { Origin: "chrome-extension://aibcilgcgfdagfgddigmabjdcmpjjjif" } });
const done = new Promise((res) => {
  const to = setTimeout(() => res({ error: "timeout 8s" }), 8000);
  ws.on("open", () => ws.send(JSON.stringify({ type: "hello", browserId: "probe-readonly-xxx", browserName: "probe", port: 17601 })));
  ws.on("message", (m) => {
    const s = String(m);
    if (s.includes("hello-ack") || s.includes('"browsers"')) { clearTimeout(to); res(JSON.parse(s)); }
  });
  ws.on("error", (e) => { clearTimeout(to); res({ error: e.message }); });
});
const r = await done;
console.log(JSON.stringify(r, null, 1).slice(0, 1200));
try { ws.close(); } catch {}
setTimeout(() => process.exit(0), 800);
