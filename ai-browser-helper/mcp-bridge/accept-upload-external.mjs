// 直连 MCP server 的验收脚本（Muse 方案②：绕开 Cherry 缓存的 35 个工具表）
// 用法：先停掉 Cherry 的 ai-browser-helper MCP 进程（释放 17601），再跑本脚本。
// 扩展的 connectLoop 会在 ≤30s 内自动连到本脚本起的小桥。
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const t = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const c = new Client({ name: "accept", version: "1.0.0" });
await c.connect(t);
const T = (r) => (r?.content || []).filter((x) => x.type === "text").map((x) => x.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return { raw: String(s).slice(0, 300) }; } };
const call = (n, a) => c.callTool({ name: n, arguments: a });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// 0) 等扩展连上（≤60s）
let bid = null;
for (let i = 0; i < 60; i++) {
  const b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) { bid = b.browsers[0].browserId; break; }
  await sleep(1000);
}
if (!bid) { console.log("FAIL: 扩展没连上（60s 内）"); await c.close(); process.exit(1); }
console.log("connected:", bid);

// 找 t8/t9 所在 tab
const tabs = J(T(await call("tabs", { browserId: bid })));
const tab = (tabs.tabs || []).find((x) => /127\.0\.0\.1:8801/.test(x.url || "")) || (tabs.tabs || [])[0];
if (!tab) { console.log("FAIL: 没有可用标签"); await c.close(); process.exit(1); }
const tabId = tab.id;
console.log("tab:", tabId, tab.url);

const results = [];
const rec = (name, ok, info) => { results.push({ name, ok }); console.log((ok ? "PASS " : "FAIL ") + name + " | " + info); };

// ════════ 验收 A：file_chooser → upload + expect ════════
try {
  await call("force_unlock", { browserId: bid, tabId, reason: "accept" });
  const g = J(T(await call("goto", { browserId: bid, tabId, url: "http://127.0.0.1:8801/t9.html" })));
  await sleep(1500);
  const s = J(T(await call("snapshot", { browserId: bid, tabId, limit: 200 })));
  const btn = (s.nodes || []).find((n) => n.role === "button" && /选择文件/.test(n.name || ""));
  if (!btn) throw new Error("没找到「选择文件」按钮: " + JSON.stringify((s.nodes || []).map((n) => n.name)).slice(0, 200));
  await call("force_unlock", { browserId: bid, tabId, reason: "accept" });
  const ck = J(T(await call("click", { browserId: bid, ref: btn.ref, token: s.token })));
  rec("A1 click → file_chooser pending", ck.ok === false && ck.errorCode === "user_action_required" && ck.pendingType === "file_chooser",
    JSON.stringify(ck).slice(0, 300));
  const pid = ck.pendingId;
  if (!pid) throw new Error("没有 pendingId");

  // 造一个测试文件
  const fs = await import("node:fs");
  const fpath = "D:/tool/abh-fixture/upload-accept.txt";
  fs.writeFileSync(fpath, "accept test");

  // call upload with expect
  const up = J(T(await call("upload", { browserId: bid, pendingId: pid, files: [fpath],
    expect: { text: "上传成功" }, waitMs: 5000 })));
  rec("A2 upload + expect{text:上传成功}", up.ok === true && up.pendingResolved === true && up.expect && up.expect.ok === true,
    JSON.stringify({ ok: up.ok, pendingResolved: up.pendingResolved, expect: up.expect, uploaded: up.uploaded, wait: up.wait, errorCode: up.errorCode }).slice(0, 400));
} catch (e) { rec("A upload", false, String(e).slice(0, 300)); }

// ════════ 验收 B：external_protocol → 批准 → 重试 ════════
try {
  await call("force_unlock", { browserId: bid, tabId, reason: "accept" });
  const g = J(T(await call("goto", { browserId: bid, tabId, url: "http://127.0.0.1:8801/t8.html" })));
  await sleep(1500);
  const s = J(T(await call("snapshot", { browserId: bid, tabId, limit: 200 })));
  const link = (s.nodes || []).find((n) => n.role === "link" && /打开微信/.test(n.name || ""));
  if (!link) throw new Error("没找到 weixin 链接");
  await call("force_unlock", { browserId: bid, tabId, reason: "accept" });
  const ck = J(T(await call("click", { browserId: bid, ref: link.ref, token: s.token })));
  rec("B1 click weixin → external_protocol pending", ck.ok === false && ck.errorCode === "user_action_required" && ck.pendingType === "external_protocol",
    JSON.stringify({ ok: ck.ok, ec: ck.errorCode, pt: ck.pendingType, pid: ck.pendingId }).slice(0, 200));
  const pid = ck.pendingId;
  if (!pid) throw new Error("没有 pendingId");

  await call("force_unlock", { browserId: bid, tabId, reason: "accept" });
  const pr = J(T(await call("pending_resolve", { browserId: bid, pendingId: pid, userConfirmed: true })));
  rec("B2 pending_resolve(userConfirmed) → approval", pr.ok === true && pr.approval && pr.approval.scheme === "weixin",
    JSON.stringify({ ok: pr.ok, approval: pr.approval, next: pr.next, error: pr.error }).slice(0, 300));

  // 批准后再点同一个 ref：应通过 scheme 预检（不再 user_action_required）
  await call("force_unlock", { browserId: bid, tabId, reason: "accept" });
  const s2 = J(T(await call("snapshot", { browserId: bid, tabId, limit: 200 })));
  const link2 = (s2.nodes || []).find((n) => n.role === "link" && /打开微信/.test(n.name || ""));
  const ck2 = J(T(await call("click", { browserId: bid, ref: link2.ref, token: s2.token })));
  rec("B3 批准后重点 → 不再被挡（不是 user_action_required）", ck2.errorCode !== "user_action_required",
    JSON.stringify({ ok: ck2.ok, ec: ck2.errorCode, err: (ck2.error || "").slice(0, 120), pendingType: ck2.pendingType }).slice(0, 300));
} catch (e) { rec("B external", false, String(e).slice(0, 300)); }

console.log("\n=== SUMMARY ===");
for (const r of results) console.log((r.ok ? "PASS " : "FAIL ") + r.name);
console.log("pass:", results.filter((r) => r.ok).length, "/", results.length);
await c.close();
process.exit(0);
