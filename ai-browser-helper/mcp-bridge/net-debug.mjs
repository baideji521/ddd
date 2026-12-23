// 排查 console_network 为 0 的问题：先触发一个新请求，再看有没有抓到
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "net-debug", version: "1.0.0" });
await client.connect(transport);
const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

let b = null;
for (let i = 0; i < 20; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("❌ 扩展没连上"); process.exit(1); }

const tabs = J(T(await call("tabs", { browserId: BID })));
const page = (tabs.tabs || []).find((t) => /baidu\.com/.test(t.url || ""));
console.log("标签:", page?.id, page?.title);

// 1) 先 attach + 启用捕获（用 snapshot 触发）
await call("snapshot", { browserId: BID, tabId: page.id });
console.log("已 attach 并启用捕获");

// 2) 触发新请求：导航到另一个页面
console.log("触发 goto 产生新请求…");
const g = J(T(await call("goto", { browserId: BID, tabId: page.id, url: "https://www.baidu.com/s?wd=test123" })));
console.log("goto:", JSON.stringify(g)?.slice(0, 200));
await wait(4000);

// 3) 看抓到了没
let cn = J(T(await call("console_network", { browserId: BID })));
console.log("第一轮: console =", cn?.console?.length, " network =", cn?.network?.length);

// 4) 再等等看
await wait(3000);
cn = J(T(await call("console_network", { browserId: BID })));
console.log("再等3秒: console =", cn?.console?.length, " network =", cn?.network?.length);
if (cn?.network?.length) console.log("样本:", JSON.stringify(cn.network.slice(-3)).slice(0, 400));

await client.close();
process.exit(0);
