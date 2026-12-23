// 验证 fetch 模式能拦住「没有扩展名的图片」（百度 CDN 那种 URL）
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "probe-fetch", version: "1.0.0" });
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
const tabId = page.id;
console.log("标签:", tabId);

// 1) 基线：不屏蔽
await call("console_network", { browserId: BID, clear: true });
await call("goto", { browserId: BID, tabId, url: "https://image.baidu.com" });
await wait(4500);
let cn = J(T(await call("console_network", { browserId: BID })));
const base = cn?.summary || {};
console.log(`[不屏蔽] bytes=${base.bytes}  Image=${base.byType?.Image || 0}  请求=${base.requests}`);

// 2) url 模式
await call("block", { browserId: BID, tabId, categories: ["images"], mode: "url" });
await call("console_network", { browserId: BID, clear: true });
await call("goto", { browserId: BID, tabId, url: "https://image.baidu.com" });
await wait(4500);
cn = J(T(await call("console_network", { browserId: BID })));
const urlMode = cn?.summary || {};
console.log(`[url 模式] bytes=${urlMode.bytes}  Image=${urlMode.byType?.Image || 0}  请求=${urlMode.requests}`);

// 3) fetch 模式（按 resourceType）
const blk = J(T(await call("block", { browserId: BID, tabId, categories: ["images"], mode: "fetch", reset: true })));
console.log("block(fetch):", JSON.stringify(blk).slice(0, 200));
await call("console_network", { browserId: BID, clear: true });
await call("goto", { browserId: BID, tabId, url: "https://image.baidu.com" });
await wait(4500);
cn = J(T(await call("console_network", { browserId: BID })));
const fetchMode = cn?.summary || {};
const info = J(T(await call("blocked_info", { browserId: BID })));
console.log(`[fetch 模式] bytes=${fetchMode.bytes}  Image=${fetchMode.byType?.Image || 0}  请求=${fetchMode.requests}  拦截=${info?.blockedCount}`);

console.log("\n=== 对比 ===");
console.log(`不屏蔽:  ${base.bytes} 字节, Image ${base.byType?.Image || 0}`);
console.log(`url 模式: ${urlMode.bytes} 字节, Image ${urlMode.byType?.Image || 0}`);
console.log(`fetch:   ${fetchMode.bytes} 字节, Image ${fetchMode.byType?.Image || 0}, 拦截 ${info?.blockedCount} 次`);

await call("block", { browserId: BID, tabId, categories: [] });
await client.close();
process.exit(0);
