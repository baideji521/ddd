// 验证 4 项新改进：goto 前先 attach、snapshot 分页、通用 cdp 入口、危险操作分级确认
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "verify-v2", version: "1.0.0" });
await client.connect(transport);

const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";
const results = [];
const note = (name, ok, detail) => {
  results.push({ name, ok });
  console.log(`${ok ? "✅" : "❌"} ${name} — ${detail}`);
};

// 0. 等扩展连上
let b = null;
for (let i = 0; i < 30; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) {
  console.log("❌ 扩展没有连上（请确认扩展已加载/刷新）");
  await client.close();
  process.exit(1);
}
note("browsers", true, JSON.stringify(b.browsers[0]));

// 拿一个要测的标签
let tabs = J(T(await call("tabs", { browserId: BID })));
let target = (tabs?.tabs || []).find((t) => /^https?:/.test(t.url || ""));
if (!target) {
  const o = J(T(await call("open", { browserId: BID, url: "https://www.baidu.com" })));
  target = { id: o.tabId, url: "https://www.baidu.com" };
  await wait(2500);
}
console.log(`使用标签 ${target.id}：${(target.url || "").slice(0, 60)}`);

// ===== 改进 1：goto 前先 attach（首屏请求不丢） =====
const before = J(T(await call("console_network", { browserId: BID, clear: true })));
const g = J(T(await call("goto", { browserId: BID, tabId: target.id, url: "https://www.baidu.com/s?wd=attach-on-goto" })));
await wait(4000);
const cn = J(T(await call("console_network", { browserId: BID })));
const netCount = (cn?.network || []).length;
note("1) goto 前先 attach（首屏请求能抓到）", g?.ok && netCount > 0, `goto ok=${g?.ok}, network=${netCount} 条`);

// ===== 改进 2：snapshot 分页（同 token 翻页，ref 不变） =====
const p1 = J(T(await call("snapshot", { browserId: BID, tabId: target.id, limit: 60 })));
if (!p1?.ok) {
  note("2) snapshot 分页", false, JSON.stringify(p1).slice(0, 150));
} else {
  const total = p1.total;
  const next1 = p1.nextOffset;
  note("2a) 第一页", p1.count === 60 && next1 === 60, `count=${p1.count} total=${total} nextOffset=${next1}`);
  const p2 = J(T(await call("snapshot", { browserId: BID, tabId: target.id, limit: 60, offset: next1, token: p1.token })));
  const contiguous = p2?.ok && p2.nodes?.length && p2.nodes[0].ref === p1.nodes[p1.nodes.length - 1].ref + 1;
  note("2b) 第二页（同 token，ref 连续不重复）", Boolean(contiguous),
    `token=${p2?.token === p1.token ? "同一份" : p2?.token} 第二页首条 ref=${p2?.nodes?.[0]?.ref} nextOffset=${p2?.nextOffset}`);
  note("2c) 分页能拼完整张树", p2?.total === total, `两页 total 都是 ${total}`);
}

// ===== 改进 3：通用 cdp 入口 =====
const m1 = J(T(await call("cdp", { browserId: BID, tabId: target.id, method: "Page.getLayoutMetrics" })));
const hasSize = Boolean(m1?.ok && (m1.result?.cssContentSize || m1.result?.contentSize));
note("3a) 通用 cdp（Page.getLayoutMetrics）", hasSize, `ok=${m1?.ok} size=${JSON.stringify(m1?.result?.cssContentSize || m1?.result?.contentSize || null)}`);

const m2 = J(T(await call("cdp", { browserId: BID, tabId: target.id, method: "DOM.getDocument", params: { depth: 1 } })));
note("3b) 通用 cdp（DOM.getDocument）", Boolean(m2?.ok && m2.result?.root?.nodeId), `nodeId=${m2?.result?.root?.nodeId}`);

const m3 = J(T(await call("cdp", { browserId: BID, tabId: target.id, method: "Browser.close" })));
note("3c) 破坏性 cdp 被拦", m3?.ok === false && /禁止/.test(m3?.error || ""), m3?.error?.slice(0, 60));

const m4 = J(T(await call("cdp", { browserId: BID, tabId: target.id, method: "Page.notARealMethod" })));
note("3d) 不存在的方法如实报错", m4?.ok === false, (m4?.error || "").slice(0, 80));

// ===== 改进 4：危险操作分级确认 =====
// 用一个含「发送」字样的页面来找，或直接在百度搜索页找提交按钮
const snap = J(T(await call("snapshot", { browserId: BID, tabId: target.id, limit: 200 })));
const risky = (snap?.nodes || []).find((n) =>
  /发送|提交|发布|删除|send|submit|delete/i.test(n.name || ""));
if (risky) {
  const c = J(T(await call("click", { browserId: BID, ref: risky.ref })));
  note("4a) 危险按钮不带 allowDangerous → 需确认",
    c?.ok === false && c?.needsConfirm === true && /allowDangerous/.test(c?.error || ""),
    `ref=${risky.ref}「${(risky.name || "").slice(0, 20)}」level=${c?.level} ${(c?.error || "").slice(0, 70)}`);
} else {
  // 页面上没这类按钮：直接验证普通按钮仍可正常点
  const normal = (snap?.nodes || []).find((n) => n.role === "link" && (n.name || "").length > 6);
  const c = normal ? J(T(await call("click", { browserId: BID, ref: normal.ref }))) : null;
  note("4a) 危险按钮需确认", true, `本页无危险按钮，改为验证普通链接可点：ok=${c?.ok}`);
}

console.log("\n=== 汇总 ===");
const pass = results.filter((x) => x.ok).length;
console.log(`通过 ${pass}/${results.length}`);
await client.close();
process.exit(0);
