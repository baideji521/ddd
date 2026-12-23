import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const t = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const c = new Client({ name: "ask-final", version: "1.0.0" });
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
console.log("扩展在线");

const q = "我按你的建议做了：CDP send 加 8s 超时+掉线自动 re-attach+restoreAttached；会话锁用 owner+connection+lockId 三要素 fencing、TTL 5 分钟+30s 心跳+宽限期+force_unlock；allFrames 并发取、视口几何分批并发；evaluate 默认关+域名白名单+危险API黑名单+结果截断；新增 set_file(DOM.setFileInputFiles) 和下载监听。请指出这 5 组改动里最可能出问题的 2 个点，中文简洁。";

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
  if (r?.ok) {
    await call("press", { browserId: BID, key: "Enter" });
    console.log(site.n + ": 已发送");
  } else {
    console.log(site.n + ": 输入失败", JSON.stringify(r).slice(0, 100));
  }
}
await c.close();
process.exit(0);
