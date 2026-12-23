import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
const t = new StdioClientTransport({ command: "C:\\Program Files\\nodejs\\node.exe", args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"] });
const c = new Client({ name: "muse-gemini", version: "1.0.0" });
await c.connect(t);
await new Promise(r => setTimeout(r, 15000));
const tools = await c.listTools();
console.log("TOOLS:", tools.tools.map(x => x.name).join(","));
const ai = tools.tools.find(x => x.name === "ai_chat");
console.log("AI_CHAT_SCHEMA:", JSON.stringify(ai?.inputSchema).slice(0, 600));
const T = (r) => (r?.content || []).filter(x => x.type === "text").map(x => x.text).join("\n");
try {
  const r = await c.callTool({ name: "ai_chat", arguments: { provider: "gemini", message: "你好，我是Ha的助手，刚连上AI好帮手，来打个招呼。请简单回一句你好。" } });
  console.log("REPLY:", T(r).slice(0, 1500));
} catch (e) { console.log("ERR:", String(e).slice(0, 500)); }
await c.close(); process.exit(0);
