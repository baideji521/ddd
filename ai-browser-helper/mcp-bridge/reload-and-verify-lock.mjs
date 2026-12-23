// 先 reload_extension 让扩展加载锁代码，再验证 lock_status
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "reload-lock", version: "1.0.0" });
await client.connect(transport);
const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

let b = null;
for (let i = 0; i < 60; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("❌ 扩展没连上"); await client.close(); process.exit(1); }
console.log("扩展在线，自动重载…");
const rl = J(T(await call("reload_extension", { browserId: BID })));
console.log("reload:", JSON.stringify(rl));
for (let i = 0; i < 40; i++) {
  await wait(1000);
  const bb = J(T(await call("browsers", {})));
  if (bb?.browsers?.length) { console.log(`重载后 ${i + 1}s 连上`); break; }
}

// 验证 lock_status
const st = J(T(await call("lock_status", { browserId: BID })));
console.log("lock_status:", JSON.stringify(st).slice(0, 300));

// 开标签 + 写操作（应拿锁）
const o = J(T(await call("open", { browserId: BID, url: "https://www.baidu.com" })));
const tabId = o.tabId;
await wait(2500);
const snap = J(T(await call("snapshot", { browserId: BID, tabId })));
const tb = (snap?.nodes || []).find((n) => n.role === "textbox");
const t = J(T(await call("type", { browserId: BID, tabId, ref: tb?.ref, text: "锁测试" })));
console.log("type:", t?.ok ? "ok（已拿锁）" : String(t?.error).slice(0, 80));

const st2 = J(T(await call("lock_status", { browserId: BID })));
console.log("写入后 lock_status:", JSON.stringify(st2?.locks || st2).slice(0, 300));

console.log("\n=== 结论 ===");
console.log((st2?.locks || []).length ? "✅ 会话锁生效" : "⚠️ 没看到锁记录");

await client.close();
process.exit(0);
