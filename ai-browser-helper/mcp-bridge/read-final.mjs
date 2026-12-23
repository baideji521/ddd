import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const t = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const c = new Client({ name: "read-final", version: "1.0.0" });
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

const marker = "中文简洁";
for (const site of [{ n: "Grok", u: "grok.com" }, { n: "ChatGPT", u: "chatgpt.com" }]) {
  const tabs = J(T(await call("tabs", { browserId: BID })));
  const tab = (tabs?.tabs || []).find((x) => x.url && x.url.includes(site.u));
  if (!tab) { console.log(site.n + ": 无标签"); continue; }
  const pt = J(T(await call("page_text", { browserId: BID, tabId: tab.id, maxLength: 30000 })));
  const text = pt?.text || "";
  const idx = text.lastIndexOf(marker);
  const ans = idx >= 0 ? text.slice(idx + marker.length) : text.slice(-1500);
  console.log(`\n=== ${site.n} ===`);
  console.log(ans.slice(0, 2200).replace(/\n{3,}/g, "\n\n"));
}
await c.close();
process.exit(0);
