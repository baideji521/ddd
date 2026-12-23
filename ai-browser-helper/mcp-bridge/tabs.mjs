import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const NODE = "C:\\Program Files\\nodejs\\node.exe";
const SERVER = "D:\\ai-browser-helper\\mcp-bridge\\index.js";
const t = new StdioClientTransport({ command: NODE, args: [SERVER] });
const c = new Client({ name: "tabs", version: "1.0.0" });
await c.connect(t);
const T = (r) => (r?.content || []).filter((x) => x.type === "text").map((x) => x.text).join("\n");
const b = JSON.parse(T(await c.callTool({ name: "browsers", arguments: {} })));
console.log("BROWSERS:", JSON.stringify(b).slice(0, 500));
for (const br of b.browsers || []) {
  const tabs = JSON.parse(T(await c.callTool({ name: "tabs", arguments: { browserId: br.id } })));
  console.log("--- browser", br.id, "---");
  for (const x of tabs.tabs || tabs || []) {
    console.log("  tab", x.tabId, "|", String(x.url || "").slice(0, 95), "|", String(x.title || "").slice(0, 45));
  }
}
await c.close();
process.exit(0);
