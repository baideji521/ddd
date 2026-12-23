import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const t = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const c = new Client({ name: "read-answers", version: "1.0.0" });
await c.connect(t);
const T = (r) => (r?.content || []).filter((x) => x.type === "text").map((x) => x.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => c.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

let b = null;
for (let i = 0; i < 60; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("扩展没连上"); process.exit(1); }

// 用 snapshot 只读拿页面结构（page_text 会把多轮对话混在一起难定位）
for (const site of [{ n: "Grok", u: "grok.com" }, { n: "ChatGPT", u: "chatgpt.com" }]) {
  const tabs = J(T(await call("tabs", { browserId: BID })));
  const tab = (tabs?.tabs || []).find((x) => x.url && x.url.includes(site.u));
  if (!tab) { console.log(site.n + ": 无标签"); continue; }
  const snap = J(T(await call("snapshot", { browserId: BID, tabId: tab.id, onlyVisible: false, limit: 300 })));
  const nodes = snap?.nodes || [];
  // 拿最后 60 个 StaticText（最新回复在末尾）
  const texts = nodes.filter((n) => n.role === "StaticText").slice(-60).map((n) => String(n.name || ""));
  console.log(`\n=== ${site.n}（末尾文本）===`);
  console.log(texts.join(" ").slice(0, 2500));
}
await c.close();
process.exit(0);
