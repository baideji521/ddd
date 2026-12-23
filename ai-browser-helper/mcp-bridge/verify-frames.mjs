// 验证全帧快照：先自动重载扩展加载新代码，然后用一个带 iframe 的页面测 allFrames
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "verify-frames", version: "1.0.0" });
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
console.log("扩展在线");

// 自动重载扩展，确保跑的是最新代码
console.log("触发自动重载…");
const rl = J(T(await call("reload_extension", { browserId: BID })));
console.log("  reload:", JSON.stringify(rl));
for (let i = 0; i < 40; i++) {
  await wait(1000);
  const bb = J(T(await call("browsers", {})));
  if (bb?.browsers?.length) { console.log(`  重载后 ${i + 1}s 重新连上`); break; }
}

// 带 iframe 的页面：w3schools 的 tryit 编辑器（编辑器在 iframe 里）
const o = J(T(await call("open", { browserId: BID, url: "https://www.w3schools.com/html/tryit.asp?filename=tryhtml_form_submit" })));
const tabId = o.tabId;
console.log("打开 iframe 测试页 tabId =", tabId);
await wait(4000);

// 主文档快照（不含 iframe）
const main = J(T(await call("snapshot", { browserId: BID, tabId, onlyVisible: false, limit: 500 })));
console.log("\n[主文档] 节点:", main?.total, " 帧信息:", JSON.stringify(main?.frames || null));

// 全帧快照
const all = J(T(await call("snapshot", { browserId: BID, tabId, onlyVisible: false, limit: 500, allFrames: true })));
console.log("[全帧]   节点:", all?.total, " 帧数:", (all?.frames || []).length);
for (const f of (all?.frames || []).slice(0, 5)) console.log("    frame:", f.id.slice(0, 12), f.url.slice(0, 70));

const inFrame = (all?.nodes || []).filter((n) => n.frameId).length;
console.log("带 frameId 的节点数:", inFrame);

console.log("\n=== 结论 ===");
console.log((all?.total || 0) > (main?.total || 0)
  ? `✅ 全帧快照有效：${main?.total} → ${all?.total} 个节点`
  : `⚠️ 没有变化（${main?.total} → ${all?.total}）`);

await client.close();
process.exit(0);
