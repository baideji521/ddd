import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const t = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const c = new Client({ name: "ask-both2", version: "1.0.0" });
await c.connect(t);
const T = (r) => (r?.content || []).filter((x) => x.type === "text").map((x) => x.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => c.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

let b = null;
for (let i = 0; i < 60; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("扩展没连上"); process.exit(1); }

// 先清掉所有残留锁
const st = J(T(await call("lock_status", { browserId: BID })));
for (const l of (st?.locks || [])) {
  await call("force_unlock", { browserId: BID, tabId: l.tabId, reason: "ask cleanup" });
}
console.log("残留锁已清理");

// 拿到我的 clientId/connectionId（从 lock_status 返回）
const me = J(T(await call("lock_status", { browserId: BID })));
console.log("我:", me?.myClientId, me?.connectionId);

const q = "allFrames 快照里，跨 origin iframe 的 backendNodeId 属于子 frame 的 DOM，主 frame 的 DOM.getBoxModel 取不到坐标；而且页面一变 ref 就过期。请给两个具体方案：1) 怎么给每个 frame 拿正确的坐标并换算成主页面视口坐标（含 iframe 偏移）？2) 快照 generation 字段怎么设计，才能让 click(ref) 在页面变化后明确报过期而不是点错？中文、代码优先、简洁。";

for (const site of [{ n: "Grok", u: "grok.com" }, { n: "ChatGPT", u: "chatgpt.com" }]) {
  const tabs = J(T(await call("tabs", { browserId: BID })));
  const tab = (tabs?.tabs || []).find((x) => x.url && x.url.includes(site.u));
  if (!tab) { console.log(site.n + ": 无标签"); continue; }
  let s = J(T(await call("snapshot", { browserId: BID, tabId: tab.id, limit: 200, onlyVisible: true })));
  let tb = (s?.nodes || []).find((n) => n.role === "textbox");
  if (!tb) {
    s = J(T(await call("snapshot", { browserId: BID, tabId: tab.id, limit: 400, onlyVisible: false })));
    tb = (s?.nodes || []).find((n) => n.role === "textbox");
  }
  if (!tb) { console.log(site.n + ": 无输入框"); continue; }
  const r = J(T(await call("type", { browserId: BID, ref: tb.ref, text: q })));
  console.log(site.n + " type:", r?.ok ? "ok" : String(r?.error).slice(0, 90));
  if (r?.ok) {
    await call("press", { browserId: BID, key: "Enter" });
    console.log(site.n + ": 已发送");
  }
  // 释放这个标签的锁，给下一个站点让路
  await call("force_unlock", { browserId: BID, tabId: tab.id, reason: "sent question" });
}
await c.close();
process.exit(0);
