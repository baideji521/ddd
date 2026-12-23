import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const t = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const c = new Client({ name: "ls", version: "1.0.0" });
await c.connect(t);
const r = await c.listTools();
console.log("total:", r.tools.length);
console.log(r.tools.map((x) => x.name).join(", "));
await c.close();
process.exit(0);
