// 验证图片屏蔽：不屏蔽 vs url 模式 vs fetch 模式（自带完整流程，不依赖旧标签）
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "verify-block", version: "1.0.0" });
await client.connect(transport);
const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

// 等扩展
let b = null;
for (let i = 0; i < 30; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("❌ 扩展没连上"); await client.close(); process.exit(1); }
console.log("扩展在线:", b.browsers[0].name);

// 自己开一个图片页
const o = J(T(await call("open", { browserId: BID, url: "https://image.baidu.com" })));
const tabId = o.tabId;
console.log("打开图片页 tabId =", tabId);
await wait(3000);

// 触发 attach
await call("snapshot", { browserId: BID, tabId, onlyVisible: false });
await wait(500);

async function measure(label) {
  await call("console_network", { browserId: BID, clear: true });
  await call("goto", { browserId: BID, tabId, url: "https://image.baidu.com" });
  await wait(5000);
  const cn = J(T(await call("console_network", { browserId: BID })));
  const info = J(T(await call("blocked_info", { browserId: BID })));
  const s = cn?.summary || {};
  console.log(`[${label}] bytes=${s.bytes} 请求=${s.requests} Image=${s.byType?.Image || 0} 拦截=${info?.blockedCount || 0}`);
  return { bytes: s.bytes || 0, requests: s.requests || 0, image: s.byType?.Image || 0, blocked: info?.blockedCount || 0 };
}

// 1) 基线：不屏蔽
await call("block", { browserId: BID, tabId, categories: [] });
const base = await measure("不屏蔽");

// 2) url 模式
let blk = J(T(await call("block", { browserId: BID, tabId, categories: ["images"], mode: "url", reset: true })));
console.log("block(url):", JSON.stringify(blk).slice(0, 160));
const urlMode = await measure("url 模式");

// 3) fetch 模式
blk = J(T(await call("block", { browserId: BID, tabId, categories: ["images"], mode: "fetch", reset: true })));
console.log("block(fetch):", JSON.stringify(blk).slice(0, 160));
const fetchMode = await measure("fetch 模式");

console.log("\n=== 对比 ===");
console.log(`不屏蔽:   ${base.bytes} 字节, Image ${base.image}`);
console.log(`url 模式: ${urlMode.bytes} 字节, Image ${urlMode.image}, 拦截 ${urlMode.blocked}`);
console.log(`fetch:    ${fetchMode.bytes} 字节, Image ${fetchMode.image}, 拦截 ${fetchMode.blocked}`);

// 恢复
await call("block", { browserId: BID, tabId, categories: [] });
await client.close();
process.exit(0);
