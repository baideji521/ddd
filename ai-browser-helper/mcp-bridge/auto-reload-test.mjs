// 用 reload_extension 自我重载扩展，然后验证遮挡判定修复 + 危险上下文判定
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "auto-reload", version: "1.0.0" });
await client.connect(transport);
const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

let b = null;
for (let i = 0; i < 40; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("❌ 扩展没连上"); await client.close(); process.exit(1); }
console.log("扩展在线，开始自我重载…");

const rl = J(T(await call("reload_extension", { browserId: BID })));
console.log("reload_extension 返回:", JSON.stringify(rl));

// 等扩展重连（重载后 service worker 重启，会重新连小桥）
let back = false;
for (let i = 0; i < 40; i++) {
  await wait(1000);
  const bb = J(T(await call("browsers", {})));
  if (bb?.browsers?.length && bb.browsers[0].connected) { back = true; console.log(`重载后 ${i + 1}s 重新连上`); break; }
}
if (!back) { console.log("❌ 重载后没连回来"); await client.close(); process.exit(1); }

// 验证：打开表单页，点 Submit 应被危险判定拦（而不是“被遮挡”）
const o = J(T(await call("open", { browserId: BID, url: "https://www.w3schools.com/html/html_forms.asp" })));
const tabId = o.tabId;
await wait(4000);
const snap = J(T(await call("snapshot", { browserId: BID, tabId, onlyVisible: false, limit: 400 })));
const sub = (snap?.nodes || []).find((n) => n.role === "button" && /submit/i.test(n.name || ""));
console.log("Submit 节点:", sub ? `ref=${sub.ref}` : "未找到");
if (sub) {
  const c = J(T(await call("click", { browserId: BID, ref: sub.ref })));
  console.log("\nclick 返回:", JSON.stringify(c).slice(0, 300));
  if (c?.needsConfirm) {
    console.log("✅ 危险判定生效！level =", c.level, " reasons =", JSON.stringify(c.reasons));
  } else if (c?.error && /遮挡/.test(c.error)) {
    console.log("⚠️ 仍被遮挡判定拦（遮挡修复没生效？）");
  } else {
    console.log("（其他结果，可能点了）ok =", c?.ok);
  }
}
await client.close();
process.exit(0);
