// 查图片为什么没被拦：看 Image 请求的 URL 长什么样
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "probe", version: "1.0.0" });
await client.connect(transport);
const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

await wait(3000);
const tabs = J(T(await call("tabs", { browserId: BID })));
const page = (tabs?.tabs || []).find((t) => /image\.baidu/.test(t.url || ""));
if (!page) { console.log("没找到图片页"); await client.close(); process.exit(0); }
console.log("标签:", page.id, page.url);

await call("console_network", { browserId: BID, clear: true });
await call("goto", { browserId: BID, tabId: page.id, url: "https://image.baidu.com" });
await wait(4500);

const cn = J(T(await call("console_network", { browserId: BID })));
const all = cn?.network || [];
console.log("byType:", JSON.stringify(cn?.summary?.byType));
console.log("bytes:", cn?.summary?.bytes);
const imgs = all.filter((x) => x.type === "Image" && x.kind === "req").slice(0, 10);
console.log("\nImage 请求 URL 样例:");
for (const i of imgs) console.log("  ", (i.url || "").slice(0, 130));

await client.close();
process.exit(0);
