// 验证：非扩展来源会被拒
import { Bridge } from "./bridge.js";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);

const b = new Bridge({ log: (s) => console.log("[bridge]", s) });
await b.listen();
console.log("bridge up");

// 用 ws 模拟一个带错误 Origin 的客户端
const WsClient = (await import("ws")).default;
const ws = new WsClient("ws://127.0.0.1:17601", { headers: { origin: "https://evil.example.com" } });
ws.on("error", (e) => console.log("client err:", e.message.slice(0, 60)));
ws.on("open", () => console.log("client open（不应该发生）"));
ws.on("close", (code, reason) => console.log(`client closed: code=${code} reason=${reason.toString().slice(0, 40)}`));

await new Promise((r) => setTimeout(r, 3000));
console.log("在线浏览器（应该为空，因为被拒了）:", JSON.stringify(b.listBrowsers()));
b.close();
process.exit(0);
