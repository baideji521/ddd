import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const t = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const c = new Client({ name: "unlock", version: "1.0.0" });
await c.connect(t);
const T = (r) => (r?.content || []).filter((x) => x.type === "text").map((x) => x.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => c.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

let b = null;
for (let i = 0; i < 60; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("扩展没连上"); process.exit(1); }
const st = J(T(await call("lock_status", { browserId: "port-17601" })));
console.log("锁:", JSON.stringify(st?.locks));
for (const l of (st?.locks || [])) {
  const r = J(T(await call("force_unlock", { browserId: "port-17601", tabId: l.tabId, reason: "new round cleanup" })));
  console.log("unlock", l.tabId, r?.ok);
}
await c.close();
process.exit(0);
