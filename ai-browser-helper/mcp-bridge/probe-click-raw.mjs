// 直接看 click Submit 的原始返回，判断是没拦还是报别的错
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "probe-click", version: "1.0.0" });
await client.connect(transport);
const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

let b = null;
for (let i = 0; i < 40; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("扩展没连上"); await client.close(); process.exit(1); }

const o = J(T(await call("open", { browserId: BID, url: "https://www.w3schools.com/html/html_forms.asp" })));
const tabId = o.tabId;
await wait(4000);
const snap = J(T(await call("snapshot", { browserId: BID, tabId, onlyVisible: false, limit: 400 })));
const sub = (snap?.nodes || []).find((n) => n.role === "button" && /submit/i.test(n.name || ""));
console.log("Submit 节点:", JSON.stringify(sub));
if (sub) {
  const c = J(T(await call("click", { browserId: BID, ref: sub.ref })));
  console.log("click 原始返回:", JSON.stringify(c));
}
await client.close();
process.exit(0);
