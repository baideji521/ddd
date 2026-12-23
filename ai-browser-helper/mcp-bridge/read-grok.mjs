// 读 Grok 的最新回复（用 page_text 一次拿全文，快）
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "read-grok", version: "1.0.0" });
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
if (!b?.browsers?.length) { console.log("扩展没连上"); await client.close(); process.exit(1); }

const tabs = J(T(await call("tabs", { browserId: BID })));
const grok = (tabs?.tabs || []).find((t) => /grok\.com/.test(t.url || ""));
if (!grok) { console.log("没 grok 标签"); await client.close(); process.exit(0); }

// page_text 一次拿全文（限 30000 字）
const pt = J(T(await call("page_text", { browserId: BID, tabId: grok.id, maxLength: 30000 })));
const text = pt?.text || "";
console.log("页面全文长度:", pt?.length, " 返回:", text.length);

// 找最新一轮回复：从最后一条我的提问之后开始
const marker = "简洁、中文、每条给可执行建议";
const idx = text.lastIndexOf(marker);
const answer = idx >= 0 ? text.slice(idx + marker.length) : text.slice(-6000);
console.log("\n=== Grok 回复（末段）===");
console.log(answer.slice(0, 3500));

await client.close();
process.exit(0);
