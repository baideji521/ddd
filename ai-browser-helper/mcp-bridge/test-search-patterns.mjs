// 对比测试：有图模式 vs 无图模式（屏蔽 images/media/fonts）做同样的百度搜索
// 指标：网络请求条数、被拦次数、搜索结果页耗时、是否成功拿到结果
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "search-compare", version: "1.0.0" });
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

const KEYWORD = "浏览器自动化测试";

// 跑一次搜索：返回耗时 + 网络条数 + 结果数
async function runSearch(tabId, blockImages) {
  if (blockImages) {
    await call("block", { browserId: BID, tabId, categories: ["images", "media", "fonts"], reset: true });
  } else {
    await call("block", { browserId: BID, tabId, categories: [] });
  }
  await call("console_network", { browserId: BID, clear: true });

  const t0 = Date.now();
  await call("goto", { browserId: BID, tabId, url: `https://www.baidu.com/s?wd=${encodeURIComponent(KEYWORD)}` });
  // 等结果出来（等标题出现）
  let ok = false;
  for (let i = 0; i < 20; i++) {
    await wait(500);
    const snap = J(T(await call("snapshot", { browserId: BID, tabId, limit: 80 })));
    if (snap?.nodes?.some((n) => n.role === "heading" && (n.name || "").length > 4)) { ok = true; break; }
  }
  const ms = Date.now() - t0;
  const cn = J(T(await call("console_network", { browserId: BID })));
  const info = J(T(await call("blocked_info", { browserId: BID })));
  const snap = J(T(await call("snapshot", { browserId: BID, tabId, limit: 400 })));
  const headings = (snap?.nodes || []).filter((n) => n.role === "heading").length;
  const links = (snap?.nodes || []).filter((n) => n.role === "link").length;
  return { ms, ok, net: (cn?.network || []).length, blocked: info?.blockedCount || 0,
    summary: cn?.summary || {}, headings, links, total: snap?.total || 0 };
}

// 开一个标签
const o = J(T(await call("open", { browserId: BID, url: "https://www.baidu.com" })));
const tabId = o.tabId;
console.log("测试标签:", tabId, "\n关键词:", KEYWORD, "\n");
await wait(2500);

console.log("=== 第 1 轮：有图模式（不屏蔽）===");
const A = await runSearch(tabId, false);
console.log("  耗时:", A.ms, "ms | 请求:", A.summary?.requests, "| 按类型:", JSON.stringify(A.summary?.byType));
console.log("  结果标题:", A.headings, "| 链接:", A.links, "| 快照节点:", A.total);

console.log("\n=== 第 2 轮：无图模式（屏蔽 images/media/fonts）===");
const B = await runSearch(tabId, true);
console.log("  耗时:", B.ms, "ms | 请求:", B.summary?.requests, "| 按类型:", JSON.stringify(B.summary?.byType));
console.log("  拦截:", B.blocked, "次 | 被拦请求:", B.summary?.blocked, "| 结果标题:", B.headings, "| 链接:", B.links);

console.log("\n=== 对比 ===");
console.log(`耗时: ${A.ms}ms → ${B.ms}ms  (${B.ms < A.ms ? "快了 " + (A.ms - B.ms) + "ms" : "慢了 " + (B.ms - A.ms) + "ms"})`);
const aReq = A.summary?.requests ?? A.net, bReq = B.summary?.requests ?? B.net;
console.log(`请求数: ${aReq} → ${bReq}  (${bReq < aReq ? "少了 " + (aReq - bReq) + " 条" : "多了 " + (bReq - aReq) + " 条"})`);
console.log(`Image 类: ${A.summary?.byType?.Image ?? 0} → ${B.summary?.byType?.Image ?? 0}`);
console.log(`屏蔽拦截: ${B.blocked} 次（被拦请求 ${B.summary?.blocked ?? 0}）`);
console.log(`搜索结果: 有图 ${A.headings} 标题 / ${A.links} 链接 → 无图 ${B.headings} 标题 / ${B.links} 链接`);

// 恢复
await call("block", { browserId: BID, tabId, categories: [] });
console.log("\n已恢复不屏蔽。");
await client.close();
process.exit(0);
