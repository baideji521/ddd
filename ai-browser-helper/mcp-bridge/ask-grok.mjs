// 第 7 轮：用工具去问 Grok 当前方案还有什么问题（复用一个 MCP 客户端）
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "ask-grok", version: "1.0.0" });
await client.connect(transport);
const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

let b = null;
for (let i = 0; i < 90; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("❌ 扩展没连上（等90秒）"); await client.close(); process.exit(1); }
console.log("扩展在线:", b.browsers[0].name);

// 找 Grok 的标签
const tabs = J(T(await call("tabs", { browserId: BID })));
const grok = (tabs?.tabs || []).find((t) => /grok\.com/.test(t.url || ""));
if (!grok) { console.log("没找到 grok 标签，先开一个"); await client.close(); process.exit(0); }
console.log("Grok 标签:", grok.id);

// 用 page_text 拿页面文本定位输入框
const pt = J(T(await call("page_text", { browserId: BID, tabId: grok.id, selector: "footer, form, textarea" })));
console.log("page_text:", (pt?.text || "").slice(0, 120).replace(/\n/g, " "));

// 用 snapshot 找 textbox
let snap = J(T(await call("snapshot", { browserId: BID, tabId: grok.id, limit: 200, onlyVisible: true })));
let tb = (snap?.nodes || []).find((n) => n.role === "textbox");
console.log("输入框:", tb ? `ref=${tb.ref}` : "未找到（fallback 用全量）");
if (!tb) {
  snap = J(T(await call("snapshot", { browserId: BID, tabId: grok.id, limit: 400, onlyVisible: false })));
  tb = (snap?.nodes || []).find((n) => n.role === "textbox");
  console.log("全量里输入框:", tb ? `ref=${tb.ref}` : "还是没找到");
}
if (!tb) { await client.close(); process.exit(0); }

const msg = `我把你前面提的建议都实现了（双层屏蔽、真实字节、视口快照、候选打分、重连退避、截图落盘、page_text、reload_extension 自动重载、alarms 定时唤醒、Origin 校验、allFrames 全帧快照、会话锁）。

现在请给我下一轮最值得做的 5 件事，按收益排序。重点说：
1) 还有哪些真 bug 或隐患容易踩（比如 MV3 生命周期、CDP 竞态、会话锁死锁、内存/缓冲增长）？
2) 我的 allFrames 是逐个 frame 调 Accessibility.getFullAXTree({frameId})，多 frame 页面会不会很慢？有更快办法吗？
3) 会话锁 2 分钟 TTL 合理吗？如果客户端崩了锁一直不放怎么办？
4) evaluate 工具默认关，要不要做成开关 + 域名白名单？具体怎么设计？
5) 还有什么该做但没做的功能（例如：网络拦截改 mock、上传文件、下载、PDF、性能指标、多标签并发）？

简洁、中文、每条给可执行建议。`;

const t = J(T(await call("type", { browserId: BID, ref: tb.ref, text: msg })));
console.log("输入:", t?.ok ? `ok（${t.typed?.length} 字）` : JSON.stringify(t).slice(0, 100));
if (t?.ok) {
  const p = J(T(await call("press", { browserId: BID, key: "Enter" })));
  console.log("发送:", p?.ok ? "ok" : JSON.stringify(p));
} else {
  console.log("输入失败，可能被危险判定拦:", JSON.stringify(t).slice(0, 200));
}

await client.close();
process.exit(0);
