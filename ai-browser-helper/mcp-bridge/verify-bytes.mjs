// 验证 blockedBytes（预估节省）是否有值
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "verify-bytes", version: "1.0.0" });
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
if (!b?.browsers?.length) { console.log("扩展没连上"); await client.close(); process.exit(0); }

const o = J(T(await call("open", { browserId: BID, url: "https://image.baidu.com" })));
const tabId = o.tabId;
await wait(3000);
await call("snapshot", { browserId: BID, tabId });
await call("block", { browserId: BID, tabId, categories: ["images"], mode: "fetch", reset: true });
await call("console_network", { browserId: BID, clear: true });
await call("goto", { browserId: BID, tabId, url: "https://image.baidu.com" });
await wait(5500);
const cn = J(T(await call("console_network", { browserId: BID })));
const s = cn?.summary || {};
console.log("blocked:", s.blocked);
console.log("blockedBytes:", s.blockedBytes);
console.log("blockedBytesByType:", JSON.stringify(s.blockedBytesByType));
console.log("bytes(落地):", s.bytes);
console.log("byType:", JSON.stringify(s.byType));
console.log("blockedByType:", JSON.stringify(s.blockedByType));
await call("block", { browserId: BID, tabId, categories: [] });
await client.close();
process.exit(0);
