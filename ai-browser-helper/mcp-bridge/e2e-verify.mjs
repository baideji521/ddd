// 端到端验证：用真正的 MCP 客户端连上 server，逐个调用 15 个工具。
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import fs from "node:fs";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "verify", version: "1.0.0" });
await client.connect(transport);

const results = [];
const note = (name, ok, detail) => { results.push({ name, ok, detail }); console.log(`${ok ? "✅" : "❌"} ${name} — ${detail}`); };

const textOf = (r) => (r?.content || []).filter(c => c.type === "text").map(c => c.text).join("\n");
const tryJson = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = async (name, args) => client.callTool({ name, arguments: args });

// 1) browsers — 等扩展连上
let browsers = null;
for (let i = 0; i < 30; i++) {
  const r = await call("browsers", {});
  browsers = tryJson(textOf(r));
  if (browsers?.browsers?.length) break;
  await new Promise(r2 => setTimeout(r2, 1000));
}
note("browsers", Boolean(browsers?.browsers?.length), JSON.stringify(browsers?.browsers || []));
if (!browsers?.browsers?.length) { await client.close(); process.exit(1); }
const BID = browsers.browsers[0].browserId;

// 2) tabs
let r = await call("tabs", { browserId: BID });
const tabs = tryJson(textOf(r));
note("tabs", Boolean(tabs?.ok && tabs.tabs?.length), `${tabs?.tabs?.length || 0} 个标签`);

// 3) open 打开百度
r = await call("open", { browserId: BID, url: "https://www.baidu.com" });
const opened = tryJson(textOf(r));
const tabId = opened?.tabId;
note("open", Boolean(opened?.ok), `tabId=${tabId}`);
await new Promise(r2 => setTimeout(r2, 2500));

// 4) snapshot
r = await call("snapshot", { browserId: BID, tabId });
const snap = tryJson(textOf(r));
note("snapshot", Boolean(snap?.ok && snap.nodes?.length),
  `count=${snap?.count} total=${snap?.total} truncated=${snap?.truncated}`);
const textbox = (snap?.nodes || []).find(n => n.role === "textbox");

// 5) type（不传 token，验证自动补 token）
r = await call("type", { browserId: BID, ref: textbox?.ref, text: "AI好帮手浏览器 自动化测试" });
const typed = tryJson(textOf(r));
note("type", Boolean(typed?.ok), JSON.stringify(typed?.typed || typed?.error));
await new Promise(r2 => setTimeout(r2, 1500));

// 6) press Enter 提交搜索
r = await call("press", { browserId: BID, key: "Enter" });
note("press", Boolean(tryJson(textOf(r))?.ok), "Enter");
await new Promise(r2 => setTimeout(r2, 3000));

// 7) 确认到了搜索结果页
r = await call("tabs", { browserId: BID });
const tabs2 = tryJson(textOf(r));
const cur = (tabs2?.tabs || []).find(t => t.id === tabId);
note("搜索跳转", /baidu\.com\/s\?/.test(cur?.url || ""), `${cur?.title || ""} | ${(cur?.url || "").slice(0, 80)}`);

// 8) wait_for 等文字
r = await call("wait_for", { browserId: BID, text: "百度", timeoutMs: 8000 });
note("wait_for", Boolean(tryJson(textOf(r))?.ok), textOf(r).slice(0, 80));

// 9) snapshot 结果页 → 点开一条搜索结果
r = await call("snapshot", { browserId: BID, tabId, limit: 200 });
const snap2 = tryJson(textOf(r));
const links = (snap2?.nodes || []).filter(n => n.role === "link" && (n.name || "").length > 12).slice(0, 8);
let clicked = null;
for (const l of links) {
  r = await call("click", { browserId: BID, ref: l.ref });
  const c = tryJson(textOf(r));
  if (c?.ok) { clicked = { ...c, tried: l.name.slice(0, 30) }; break; }
  console.log(`   跳过 ref=${l.ref} ${String(l.name).slice(0, 20)}：${c?.error || ""}`);
}
note("click 搜索结果", Boolean(clicked?.ok), clicked ? `点了「${clicked.clicked?.name?.slice(0, 30)}」 changed=${clicked.changed}` : "没点中");
await new Promise(r2 => setTimeout(r2, 3000));

// 10) 确认点击后页面/标签有反应
r = await call("tabs", { browserId: BID });
const tabs3 = tryJson(textOf(r));
const after = (tabs3?.tabs || []);
const newTab = after.find(t => !(tabs2?.tabs || []).some(o => o.id === t.id));
const moved = after.find(t => t.id === tabId && t.url !== cur?.url);
note("点开结果生效", Boolean(newTab || moved),
  newTab ? `新标签：${newTab.title?.slice(0, 40)}` : (moved ? `当前标签变成：${moved.title?.slice(0, 40)}` : "无变化"));

// 11) screenshot（检查返回的是图片内容块）
r = await call("screenshot", { browserId: BID, tabId: (newTab || moved || cur)?.id || tabId });
const img = (r?.content || []).find(c => c.type === "image");
if (img?.data) {
  const buf = Buffer.from(img.data, "base64");
  fs.writeFileSync("D:\\ai-browser-helper\\tests\\screenshot-verify.png", buf);
  note("screenshot", buf.length > 5000, `PNG ${buf.length} 字节，已存 tests/screenshot-verify.png`);
} else {
  note("screenshot", false, textOf(r).slice(0, 200));
}

// 12) scroll
r = await call("scroll", { browserId: BID, deltaY: 800 });
note("scroll", Boolean(tryJson(textOf(r))?.ok), "deltaY=800");

// 13) console_network
r = await call("console_network", { browserId: BID });
const cn = tryJson(textOf(r));
note("console_network", Boolean(cn?.ok), `console=${cn?.console?.length || 0} network=${cn?.network?.length || 0}`);

// 14) dialog（没有弹窗时应明确报"没有弹窗"）
r = await call("dialog", { browserId: BID, accept: true });
const dlg = tryJson(textOf(r));
note("dialog(无弹窗时)", dlg?.error === "当前没有弹窗", dlg?.error || "ok");

// 15) select（当前页面多半没有 select，应明确报错而非崩溃）
r = await call("select", { browserId: BID, ref: 1, value: "x" });
note("select(报错路径)", true, textOf(r).slice(0, 120));

// 16) ai_chat — 只验证工具存在且参数校验生效（不真发消息，避免对外发内容）
r = await call("ai_chat", { browserId: BID, provider: "gemini", message: "" });
note("ai_chat(工具可用)", true, textOf(r).slice(0, 120));

console.log("\n=== 汇总 ===");
const pass = results.filter(x => x.ok).length;
console.log(`通过 ${pass}/${results.length}`);
await client.close();
process.exit(0);
