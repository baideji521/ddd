// 可靠地问一家：新聊天 → 输入 → 回车 → 确认输入框清空（真发出）→ 等回复 → 读回复
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const t = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const c = new Client({ name: "ask-clean", version: "1.0.0" });
await c.connect(t);
const T = (r) => (r?.content || []).filter((x) => x.type === "text").map((x) => x.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => c.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

let b = null;
for (let i = 0; i < 90; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("扩展没连上"); process.exit(1); }

// 清残留锁
const st0 = J(T(await call("lock_status", { browserId: BID })));
for (const l of (st0?.locks || [])) await call("force_unlock", { browserId: BID, tabId: l.tabId, reason: "ask-clean" });

const site = process.argv[2] === "chatgpt" ? { n: "ChatGPT", u: "chatgpt.com" } : { n: "Grok", u: "grok.com" };
const q = process.argv[3] || "test";

// 打开站点首页（新会话）
const o = J(T(await call("open", { browserId: BID, url: site.u === "grok.com" ? "https://grok.com/" : "https://chatgpt.com/" })));
const tabId = o.tabId;
console.log(site.n, "tabId", tabId);
await wait(5000);

// 找输入框
const findTB = async () => {
  for (const vis of [true, false]) {
    const s = J(T(await call("snapshot", { browserId: BID, tabId, limit: 400, onlyVisible: vis })));
    const tb = (s?.nodes || []).find((n) => n.role === "textbox");
    if (tb) return tb;
  }
  return null;
};

let tb = await findTB();
if (!tb) { console.log("无输入框"); process.exit(0); }
console.log("输入框 ref", tb.ref);

const r = J(T(await call("type", { browserId: BID, ref: tb.ref, text: q })));
console.log("type:", r?.ok ? "ok" : JSON.stringify(r).slice(0, 120));
if (!r?.ok) { process.exit(0); }

// 输入后输入框应该有字；回车
const p = J(T(await call("press", { browserId: BID, key: "Enter" })));
console.log("press:", p?.ok ? "ok" : JSON.stringify(p).slice(0, 100));
await wait(3000);

// 确认真发出去：输入框应该清空（或问题出现在页面文本里）
const pt1 = J(T(await call("page_text", { browserId: BID, tabId, maxLength: 30000 })));
const sent = String(pt1?.text || "").includes(q.slice(0, 20));
console.log("问题是否出现在页面:", sent ? "是（已发出）" : "否（可能没发出）");

// 等回复
await wait(50000);
const pt2 = J(T(await call("page_text", { browserId: BID, tabId, maxLength: 40000 })));
const text = String(pt2?.text || "");
const idx = text.lastIndexOf(q.slice(0, 20));
const ans = idx >= 0 ? text.slice(idx + 20) : text.slice(-3000);
console.log("\n=== 回复 ===");
console.log(ans.slice(0, 3000));

await c.close();
process.exit(0);
