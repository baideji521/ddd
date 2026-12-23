import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { WebSocket } from "ws";

// Connect straight to the ALREADY-RUNNING bridge's WS endpoint as a client,
// to see what the extension side reports without spawning a second server.
const seen = [];
for (let p = 17601; p <= 17610; p++) {
  try {
    const ws = new WebSocket(`ws://127.0.0.1:${p}`, { headers: { Origin: "chrome-extension://aibcilgcgfdagfgddigmabjdcmpjjjif" } });
    const info = await new Promise((res, rej) => {
      const to = setTimeout(() => rej(new Error("timeout")), 4000);
      ws.on("open", () => {});
      ws.on("message", (m) => { clearTimeout(to); res(String(m).slice(0, 300)); });
      ws.on("error", (e) => { clearTimeout(to); rej(e); });
    }).catch((e) => "ERR " + e.message);
    seen.push([p, info]);
    ws.close();
  } catch (e) { seen.push([p, "EX " + e.message]); }
}
console.log(JSON.stringify(seen, null, 1).slice(0, 2500));
process.exit(0);
