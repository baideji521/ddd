// 同一个问题分别问 Grok 和 ChatGPT，用 page_text 一次拿回复
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "ask-both", version: "1.0.0" });
await client.connect(transport);
const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

let b = null;
for (let i = 0; i < 90; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("❌ 扩展没连上"); process.exit(1); }
console.log("扩展在线");

const question = process.argv[2] || "会话锁 TTL 从 2 分钟改成 5 分钟、加心跳和 force_unlock，这个设计合理吗？有什么坑？";
const targets = [
  { name: "Grok", id: "grok.com" },
  { name: "ChatGPT", id: "chatgpt.com" },
];

for (const t of targets) {
  const tabs = J(T(await call("tabs", { browserId: BID })));
  const tab = (tabs?.tabs || []).find((x) => x.url && x.url.includes(t.id));
  if (!tab) { console.log(`${t.name}: 没找到标签，跳过`); continue; }
  console.log(`\n=== 问 ${t.name} (${tab.id}) ===`);

  // 找输入框：先可见快照
  let snap = J(T(await call("snapshot", { browserId: BID, tabId: tab.id, limit: 200, onlyVisible: true })));
  let tb = (snap?.nodes || []).find((n) => n.role === "textbox");
  if (!tb) {
    snap = J(T(await call("snapshot", { browserId: BID, tabId: tab.id, limit: 400, onlyVisible: false })));
    tb = (snap?.nodes || []).find((n) => n.role === "textbox");
  }
  if (!tb) { console.log(`${t.name}: 没找到输入框，跳过`); continue; }

  const r = J(T(await call("type", { browserId: BID, ref: tb.ref, text: question })));
  if (!r?.ok) { console.log(`${t.name}: 输入失败`, JSON.stringify(r).slice(0, 150)); continue; }
  const p = J(T(await call("press", { browserId: BID, key: "Enter" })));
  console.log(`已发送 (${question.length} 字):`, p?.ok ? "ok" : JSON.stringify(p).slice(0, 80));
}

await client.close();
process.exit(0);
