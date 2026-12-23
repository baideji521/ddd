// 用一个「能点到」的危险按钮验证 contextualRisk（滚动到它再点）
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "probe-danger", version: "1.0.0" });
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
if (!b?.browsers?.length) { console.log("扩展没连上"); await client.close(); process.exit(1); }

// 百度首页的搜索表单：按钮叫「百度一下」不命中词表。
// 改用一个带「提交」字样的表单演示页：httpbin 表单？
// 最直接：用 data URL 不行（扩展控不了）。改去 w3schools 的 input type submit 页，
// 把搜索结果里的按钮试一遍，看哪个能点到。
const o = J(T(await call("open", { browserId: BID, url: "https://www.w3schools.com/html/html_forms.asp" })));
const tabId = o.tabId;
await wait(4000);
const snap = J(T(await call("snapshot", { browserId: BID, tabId, onlyVisible: true, limit: 400 })));
const btns = (snap?.nodes || []).filter((n) => n.role === "button");
console.log("可见 button:", btns.slice(0, 12).map((x) => `${x.ref}:${(x.name || "").slice(0, 20)}`));

// 逐个点（可见的），看哪个触发危险判定
for (const btn of btns.slice(0, 12)) {
  const c = J(T(await call("click", { browserId: BID, ref: btn.ref })));
  if (c?.needsConfirm) {
    console.log(`\n✅ 危险判定触发: ref=${btn.ref}「${(btn.name || "").slice(0, 20)}」`);
    console.log("   level:", c.level, " reasons:", JSON.stringify(c.reasons));
    console.log("   error:", String(c.error).slice(0, 160));
    break;
  } else {
    console.log(`  ref=${btn.ref}「${(btn.name || "").slice(0, 16)}」→ ok=${c?.ok} ${c?.error ? String(c.error).slice(0, 50) : ""}`);
  }
}
await client.close();
process.exit(0);
