// 读 Grok / ChatGPT 对会话锁设计的最新回复
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "read-both", version: "1.0.0" });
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
if (!b?.browsers?.length) { console.log("扩展没连上"); process.exit(1); }

const marker = "给出最关键的两点";
for (const t of [{ name: "Grok", id: "grok.com" }, { name: "ChatGPT", id: "chatgpt.com" }]) {
  const tabs = J(T(await call("tabs", { browserId: BID })));
  const tab = (tabs?.tabs || []).find((x) => x.url && x.url.includes(t.id));
  if (!tab) { console.log(`${t.name}: 没标签`); continue; }
  const pt = J(T(await call("page_text", { browserId: BID, tabId: tab.id, maxLength: 30000 })));
  const text = pt?.text || "";
  const idx = text.lastIndexOf(marker);
  const ans = idx >= 0 ? text.slice(idx + marker.length) : text.slice(-1500);
  console.log(`\n=== ${t.name} 回复 ===`);
  console.log(ans.slice(0, 1800).replace(/\n{3,}/g, "\n\n"));
}
await client.close();
process.exit(0);
