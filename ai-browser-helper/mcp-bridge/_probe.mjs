import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
const t = new StdioClientTransport({ command: process.execPath, args: ["D:/ai-browser-helper/mcp-bridge/index.js"] });
const c = new Client({ name: "probe", version: "1" });
await c.connect(t);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
for (let i = 0; i < 12; i++) {
  const b = await c.callTool({ name: "browsers", arguments: {} });
  const s = (b.content || []).map((x) => x.text).join("");
  try { const j = JSON.parse(s); if (j.browsers?.length) { console.log("CONNECTED", JSON.stringify(j.browsers)); break; } } catch {}
  await sleep(500);
}
await c.close();
process.exit(0);
