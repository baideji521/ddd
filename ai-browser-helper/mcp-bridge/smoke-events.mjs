import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const t = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const c = new Client({ name: "smoke-events", version: "1.0.0" });
await c.connect(t);
const T = (r) => (r?.content || []).filter((x) => x.type === "text").map((x) => x.text).join("\n");
const call = (n, a) => c.callTool({ name: n, arguments: a });
const J = (s) => { try { return JSON.parse(s); } catch { return { raw: String(s).slice(0, 200) }; } };

// 等待扩展连上（Cherry 的 bridge 占着端口，这里起的进程 listen 会失败 -> browsers 为空）
const bs = J(T(await call("browsers", {})));
console.log("browsers:", JSON.stringify(bs).slice(0, 200));

// events：不需要浏览器也能读（空队列）
const ev = J(T(await call("events", { browserId: "port-17601" })));
console.log("events:", JSON.stringify({ ok: ev.ok, seq: ev.seq, count: ev.count }).slice(0, 300));

await c.close();
process.exit(0);
