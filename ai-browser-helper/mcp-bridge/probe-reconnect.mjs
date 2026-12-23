// 观察扩展连接生命周期：是不是在反复断开重连
import { Bridge } from "./bridge.js";

const t0 = Date.now();
const b = new Bridge({ log: (s) => console.log(`[${Date.now() - t0}ms] ${s}`) });
await b.listen();
console.log("bridge listening...");

setInterval(() => {
  const list = b.listBrowsers();
  console.log(`[${Date.now() - t0}ms] 在线: ${list.map((x) => x.name).join(",") || "(无)"}`);
}, 3000);

await new Promise((r) => setTimeout(r, 30000));
b.close();
process.exit(0);
