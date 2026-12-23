// 确认 summary 里 blockedByType 生效
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "probe2", version: "1.0.0" });
await client.connect(transport);
const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

let b = null;
for (let i = 0; i < 20; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("扩展没连上"); await client.close(); process.exit(0); }

const o = J(T(await call("open", { browserId: BID, url: "https://image.baidu.com" })));
const tabId = o.tabId;
await wait(2500);
await call("snapshot", { browserId: BID, tabId });
await call("block", { browserId: BID, tabId, categories: ["images"], mode: "fetch", reset: true });
await call("console_network", { browserId: BID, clear: true });
await call("goto", { browserId: BID, tabId, url: "https://image.baidu.com" });
await wait(5000);
const cn = J(T(await call("console_network", { browserId: BID })));
console.log("summary =", JSON.stringify(cn?.summary, null, 1));
await call("block", { browserId: BID, tabId, categories: [] });
await client.close();
process.exit(0);
