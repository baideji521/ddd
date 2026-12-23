import { WebSocket } from "ws";

// 验证正在运行的 bridge 宿主进程（新代码）确实每 20s 发 ping。
// 以合法 chrome-extension Origin 连 17601，发 hello 注册，然后收 ping / 回 pong。
const ws = new WebSocket("ws://127.0.0.1:17601", {
  headers: { Origin: "chrome-extension://aibcilgcgfdagfgddigmabjdcmpjjjif" },
});
let pings = 0;
let pongs = 0;
const t0 = Date.now();
const stamp = () => `+${((Date.now() - t0) / 1000).toFixed(1)}s`;
ws.on("open", () => {
  ws.send(JSON.stringify({ type: "hello", browserId: "probe-hb-xxx", browserName: "probe-hb", port: 17601 }));
});
ws.on("message", (raw) => {
  let m; try { m = JSON.parse(raw.toString()); } catch { return; }
  if (m.type === "ping") {
    pings += 1;
    console.log(`${stamp()} PING #${pings}`);
    ws.send(JSON.stringify({ type: "pong" })); pongs += 1;
  } else if (m.type === "hello-ack") {
    console.log(`${stamp()} hello-ack browsers=${(m.browsers || []).length}`);
  } else if (m.type === "browsers") {
    console.log(`${stamp()} browsers=${(m.browsers || []).map((b) => b.browserId).join(",")}`);
  }
});
ws.on("close", () => { console.log(`${stamp()} CLOSED pings=${pings}`); process.exit(0); });
ws.on("error", (e) => { console.log("ERR", e.message); process.exit(1); });
setTimeout(() => { console.log(`DONE pings=${pings} pongs=${pongs}`); try { ws.close(); } catch {} process.exit(0); }, 47000);
