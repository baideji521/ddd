// 实测危险按钮上下文判定
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "verify-ctx", version: "1.0.0" });
await client.connect(transport);
const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

let b = null;
for (let i = 0; i < 30; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("❌ 扩展没连上"); await client.close(); process.exit(1); }
console.log("扩展在线");

// w3schools 的 HTML 表单提交演示页（有 Submit 按钮）
const o = J(T(await call("open", { browserId: BID, url: "https://www.w3schools.com/html/tryit.asp?filename=tryhtml_form_submit" })));
const tabId = o.tabId;
console.log("打开表单演示页 tabId =", tabId);
await wait(3500);

const snap = J(T(await call("snapshot", { browserId: BID, tabId, onlyVisible: false, limit: 300 })));
const buttons = (snap?.nodes || []).filter((n) => n.role === "button");
console.log("按钮:", buttons.slice(0, 10).map((x) => `${x.ref}:${(x.name || "").slice(0, 24)}`));

// 找 submit 类型的按钮
let hit = null;
for (const btn of buttons.slice(0, 10)) {
  const c = J(T(await call("click", { browserId: BID, ref: btn.ref })));
  console.log(`click ref=${btn.ref}「${(btn.name || "").slice(0, 20)}」→ ok=${c?.ok} ${c?.error ? "err:" + String(c.error).slice(0, 110) : "changed=" + c?.changed}`);
  if (c?.needsConfirm) { hit = c; break; }
}
if (hit) {
  console.log("\n✅ 上下文危险判定生效");
  console.log("   level:", hit.level, " reasons:", JSON.stringify(hit.reasons));
} else {
  console.log("\n⚠️ 本页没触发危险判定（可能按钮不符）");
}

await client.close();
process.exit(0);
