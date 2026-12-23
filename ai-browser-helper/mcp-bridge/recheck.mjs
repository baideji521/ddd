import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

// Cheap re-check of whether the extension has reconnected to a bridge.
const NODE = "C:\\Program Files\\nodejs\\node.exe";
const SERVER = "D:\\ai-browser-helper\\mcp-bridge\\index.js";
const t = new StdioClientTransport({ command: NODE, args: [SERVER] });
const c = new Client({ name: "recheck", version: "1.0.0" });
await c.connect(t);
const T = (r) => (r?.content || []).filter((x) => x.type === "text").map((x) => x.text).join("\n");
const b = JSON.parse(T(await c.callTool({ name: "browsers", arguments: {} })));
console.log("browsers:", JSON.stringify(b.browsers || b));
await c.close();
process.exit(0);
