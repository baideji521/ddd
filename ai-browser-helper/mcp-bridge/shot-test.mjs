// 等页面加载完再截图，验证截图与 console/network
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import fs from "node:fs";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "shot-test", version: "1.0.0" });
await client.connect(transport);
const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

let b = null;
for (let i = 0; i < 30; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("❌ 扩展没连上"); process.exit(1); }

// 找一个已有内容的标签（百度搜索页）
const tabs = J(T(await call("tabs", { browserId: BID })));
const page = (tabs.tabs || []).find((t) => /baidu\.com\/s\?/.test(t.url || "")) || (tabs.tabs || []).find((t) => /baidu/.test(t.url || ""));
console.log("用标签:", page?.id, page?.title);
if (!page) { console.log("没有百度页"); process.exit(1); }

// 先 snapshot 触发 attach + 启用事件捕获
const s = J(T(await call("snapshot", { browserId: BID, tabId: page.id })));
console.log("snapshot:", s?.ok, "count=", s?.count);
await wait(1500);

// 等页面稳定后截图
const shot = await call("screenshot", { browserId: BID, tabId: page.id });
const img = (shot?.content || []).find((c) => c.type === "image");
if (img?.data) {
  const buf = Buffer.from(img.data, "base64");
  fs.writeFileSync("D:\\ai-browser-helper\\tests\\screenshot-final.png", buf);
  console.log("✅ 截图", buf.length, "字节 → tests/screenshot-final.png");
} else console.log("❌ 截图失败:", T(shot).slice(0, 200));

// 再 scroll 一下让页面产生新请求，然后看 console/network
await call("scroll", { browserId: BID, deltaY: 500 });
await wait(1500);
const cn = J(T(await call("console_network", { browserId: BID })));
console.log("console =", cn?.console?.length, " network =", cn?.network?.length);
if (cn?.network?.length) {
  console.log("最近的请求示例:", (cn.network || []).slice(-3).map((x) => (x.url || x.error || "").slice(0, 80)));
}
await client.close();
process.exit(0);
