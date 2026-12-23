// 用一个真含有 submit 按钮的主页面测上下文危险判定
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "verify-ctx2", version: "1.0.0" });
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

// 主文档就有表单的页面（w3schools 的 HTML 表单章节）
const o = J(T(await call("open", { browserId: BID, url: "https://www.w3schools.com/html/html_forms.asp" })));
const tabId = o.tabId;
console.log("tabId =", tabId);
await wait(3500);

const snap = J(T(await call("snapshot", { browserId: BID, tabId, onlyVisible: false, limit: 400 })));
const buttons = (snap?.nodes || []).filter((n) => n.role === "button" || n.role === "link");
console.log("按钮/链接候选:", buttons.length, "个");
const submitLike = buttons.filter((n) => /submit|提交|发送|send/i.test(n.name || ""));
console.log("提交类:", submitLike.map((x) => `${x.ref}:${x.name}`));

let hit = null;
for (const btn of [...submitLike, ...buttons.slice(0, 6)]) {
  const c = J(T(await call("click", { browserId: BID, ref: btn.ref })));
  if (c?.needsConfirm) { hit = c; console.log(`\n触发于 ref=${btn.ref}「${(btn.name||'').slice(0,20)}」`); break; }
}
if (hit) {
  console.log("✅ 上下文危险判定生效");
  console.log("   level:", hit.level);
  console.log("   reasons:", JSON.stringify(hit.reasons));
  console.log("   error:", String(hit.error).slice(0, 140));
} else {
  console.log("⚠️ 未触发（换成直接查 submit 按钮属性）");
}

await client.close();
process.exit(0);
