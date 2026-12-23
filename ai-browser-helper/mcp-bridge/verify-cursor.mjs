// 排查 AI 光标注入：直接调 cdp Runtime.evaluate 试注入
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "verify-cursor", version: "1.0.0" });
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
if (!b?.browsers?.length) { console.log("❌ 扩展没连上"); process.exit(1); }

const tabs = J(T(await call("tabs", { browserId: BID })));
const page = (tabs?.tabs || []).find((t) => /^https?:/.test(t.url || ""));
const tabId = page?.id;
console.log("标签:", tabId, (page?.url || "").slice(0, 50));

// 触发 attach
await call("snapshot", { browserId: BID, tabId });

// 1) 手动注入一个最简单的标记元素，看 Runtime.evaluate 能不能改 DOM
const r1 = J(T(await call("cdp", {
  browserId: BID, tabId, method: "Runtime.evaluate",
  params: { expression: "(function(){ var d=document.createElement('div'); d.id='__test_mark'; document.documentElement.appendChild(d); return !!document.getElementById('__test_mark'); })()", returnByValue: true },
})));
console.log("1) 手动注入测试元素:", JSON.stringify(r1?.result?.result || r1).slice(0, 200));

// 2) 查光标在不在
const r2 = J(T(await call("cdp", {
  browserId: BID, tabId, method: "Runtime.evaluate",
  params: { expression: "!!document.getElementById('__abh_ai_cursor_host')", returnByValue: true },
})));
console.log("2) 光标是否已注入:", JSON.stringify(r2?.result?.result || r2).slice(0, 150));

// 3) 现在调用一次 snapshot 再查（看 ensureTab 里的 showCursorAt 有没有生效）
await call("snapshot", { browserId: BID, tabId });
await wait(800);
const r3 = J(T(await call("cdp", {
  browserId: BID, tabId, method: "Runtime.evaluate",
  params: { expression: "!!document.getElementById('__abh_ai_cursor_host')", returnByValue: true },
})));
console.log("3) snapshot 后再查光标:", JSON.stringify(r3?.result?.result || r3).slice(0, 150));

await client.close();
process.exit(0);
