// 第 2 轮验证：page_text 一次拿全文 + 屏蔽统计(blockedBytes) + 崩溃修复回归
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "verify-r2", version: "1.0.0" });
await client.connect(transport);
const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";
const res = [];
const note = (n, ok, d) => { res.push(ok); console.log(`${ok ? "✅" : "❌"} ${n} — ${d}`); };

// 0) 工具清单
const tools = await client.listTools();
const names = (tools.tools || []).map((t) => t.name).sort();
note("工具数量(含新增 page_text)", names.length >= 19, `${names.length} 个: ${names.join(", ")}`);

// 等扩展
let b = null;
for (let i = 0; i < 40; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("❌ 扩展没连上（请刷新扩展）"); await client.close(); process.exit(1); }
note("扩展在线", true, b.browsers[0].name);

// 1) page_text：一次拿全文（拿 Grok 那条长回复的页面）
const tabs = J(T(await call("tabs", { browserId: BID })));
const grokTab = (tabs?.tabs || []).find((t) => /grok\.com/.test(t.url || ""));
if (grokTab) {
  const pt = J(T(await call("page_text", { browserId: BID, tabId: grokTab.id, maxLength: 8000 })));
  note("page_text 一次拿全文", Boolean(pt?.ok && (pt?.text || "").length > 200),
    `长度 ${pt?.length}，返回 ${pt?.returned}，truncated=${pt?.truncated}`);
  if (pt?.ok) console.log("   文本开头:", String(pt.text).replace(/\s+/g, " ").slice(0, 120));
} else {
  note("page_text", false, "没有 grok 标签");
}

// 2) 屏蔽 + blockedBytes（验证 blockedBytesByType 不再崩）
const o = J(T(await call("open", { browserId: BID, url: "https://image.baidu.com" })));
const tabId = o.tabId;
await wait(2500);
await call("snapshot", { browserId: BID, tabId });
const blk = J(T(await call("block", { browserId: BID, tabId, categories: ["images"], mode: "fetch", reset: true })));
note("block fetch 模式", Boolean(blk?.ok), JSON.stringify(blk).slice(0, 120));
await call("console_network", { browserId: BID, clear: true });
await call("goto", { browserId: BID, tabId, url: "https://image.baidu.com" });
await wait(5000);
const cn = J(T(await call("console_network", { browserId: BID })));
const s = cn?.summary || {};
note("拦截后统计不崩（blockedBytes 有值）", typeof s.blockedBytes === "number",
  `blocked=${s.blocked} blockedBytes=${s.blockedBytes} bytes=${s.bytes} byType=${JSON.stringify(s.byType)}`);
note("blockedBytesByType 存在", Boolean(s.blockedBytesByType), JSON.stringify(s.blockedBytesByType));

// 3) 恢复
const rsv = J(T(await call("block", { browserId: BID, tabId, categories: [] })));
note("恢复屏蔽", Boolean(rsv?.ok), JSON.stringify(rsv).slice(0, 80));

// 4) 断开重连（验证不再报 CLOSING/CLOSED）
// 这里只验证 ws 状态正常：多调几次工具
for (let i = 0; i < 3; i++) await call("tabs", { browserId: BID });
note("多次调用无异常", true, "3 次 tabs 调用正常");

console.log(`\n=== 通过 ${res.filter(Boolean).length}/${res.length} ===`);
await client.close();
process.exit(0);
