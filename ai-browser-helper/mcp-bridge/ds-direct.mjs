// 直连 stdio 自起 MCP server，跑 DeepSeek ai_chat（绕开 Cherry 工具表缓存）
import { spawn } from "node:child_process";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({ command: "node", args: ["D:/ai-browser-helper/mcp-bridge/index.js"] });
const client = new Client({ name: "ds-test", version: "1.0" });
await client.connect(transport);
console.log("connected");
const r = await client.callTool({ name: "ai_chat", arguments: { provider: "deepseek", message: "请只回复四个字：通道正常" } });
const txt = (r.content || []).map(c => c.text || "").join("");
console.log("RESULT:", txt.slice(0, 400));
await client.close();
process.exit(0);
