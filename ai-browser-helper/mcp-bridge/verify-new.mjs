// 验证新功能：图片屏蔽 block / blocked_info + AI 光标（注入是否成功）
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import fs from "node:fs";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "verify-new", version: "1.0.0" });
await client.connect(transport);
const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";
const results = [];
const note = (name, ok, detail) => { results.push({ name, ok }); console.log(`${ok ? "✅" : "❌"} ${name} — ${detail}`); };

// 等扩展
let b = null;
for (let i = 0; i < 30; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("❌ 扩展没连上"); process.exit(1); }
note("扩展在线", true, b.browsers[0].name);

// 打开一个有大量图片的页面
const o = J(T(await call("open", { browserId: BID, url: "https://image.baidu.com" })));
const tabId = o.tabId;
console.log("打开 image.baidu.com, tabId =", tabId);
await wait(2000);

// ===== 1. 开屏蔽前：看网络请求数量 =====
await call("snapshot", { browserId: BID, tabId }); // 触发 attach + 捕获
let cn = J(T(await call("console_network", { browserId: BID, clear: true })));
// 重新加载页面以观察请求
const g1 = J(T(await call("goto", { browserId: BID, tabId, url: "https://image.baidu.com" })));
await wait(4000);
const before = J(T(await call("console_network", { browserId: BID })));
const beforeNet = (before?.network || []).length;
note("1) 未屏蔽时加载（基线）", beforeNet > 0, `network=${beforeNet} 条`);

// ===== 2. 开启图片屏蔽，再加载一次 =====
const blk = J(T(await call("block", { browserId: BID, tabId, categories: ["images", "media", "fonts"] })));
note("2) block 工具可用", Boolean(blk?.ok), JSON.stringify(blk).slice(0, 160));
if (!blk?.ok) {
  console.log("block 失败（扩展可能还没刷新）:", JSON.stringify(blk));
  await client.close();
  process.exit(0);
}

await call("console_network", { browserId: BID, clear: true });
const g2 = J(T(await call("goto", { browserId: BID, tabId, url: "https://image.baidu.com" })));
await wait(5000);
const after = J(T(await call("console_network", { browserId: BID })));
const afterNet = (after?.network || []).length;
const info = J(T(await call("blocked_info", { browserId: BID })));
note("3) 屏蔽后已拦次数 > 0", (info?.blockedCount || 0) > 0, `blocked=${JSON.stringify(info?.blocked)}, 拦截 ${info?.blockedCount} 次`);
note("4) 屏蔽后 network 条数变少", afterNet < beforeNet, `${beforeNet} → ${afterNet} 条`);

// ===== 3. 恢复不屏蔽 =====
const rsv = J(T(await call("block", { browserId: BID, tabId, categories: [] })));
note("5) 恢复全部资源", Boolean(rsv?.ok) && (rsv?.blocked || []).length === 0, JSON.stringify(rsv).slice(0, 120));

// ===== 4. AI 光标：注入检查 =====
// 通过 cdp 工具查页面里有没有光标元素（只看 DOM，不动页面）
const chk = J(T(await call("cdp", {
  browserId: BID, tabId, method: "Runtime.evaluate",
  params: { expression: "!!document.getElementById('__abh_ai_cursor_host')", returnByValue: true },
})));
note("6) AI 光标已注入页面", Boolean(chk?.result?.result?.value), JSON.stringify(chk?.result?.result || chk).slice(0, 120));

console.log("\n=== 汇总 ===");
console.log(`通过 ${results.filter((x) => x.ok).length}/${results.length}`);
await client.close();
process.exit(0);
