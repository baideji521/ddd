// 验证：加了 Origin 校验后，扩展是否还能正常连上
import { Bridge } from "./bridge.js";

const b = new Bridge({ log: (s) => console.log("[bridge]", s) });
await b.listen();
console.log("bridge up (origin check enabled), waiting 30s...");
let ok = false;
for (let i = 0; i < 100; i++) {
  await new Promise((r) => setTimeout(r, 1000));
  const list = b.listBrowsers();
  if (list.length) {
    console.log(`✅ 扩展连上（${i + 1}s）:`, JSON.stringify(list));
    ok = true;
    break;
  }
}
if (!ok) console.log("❌ 30s 内没有扩展连上（可能 Origin 校验把扩展也拒了）");
b.close();
process.exit(0);
