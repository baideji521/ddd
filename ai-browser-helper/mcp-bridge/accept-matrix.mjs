// 真机验收矩阵（Muse 推荐顺序第 1 项）
// 用法：先停掉 Cherry 的 ai-browser-helper MCP 进程（释放 17601），再跑本脚本。
// 覆盖：OOPIF 交互 / generation stale / 登录关（login_required）/ dialog pending /
//       task 会话全链 / wait_event / 下载事件 / 快照模式(interactive+diff)
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import fs from "node:fs";

const t = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const c = new Client({ name: "accept-matrix", version: "1.0.0" });
await c.connect(t);
const T = (r) => (r?.content || []).filter((x) => x.type === "text").map((x) => x.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return { raw: String(s).slice(0, 300) }; } };
const call = (n, a) => c.callTool({ name: n, arguments: a });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let bid = null;
for (let i = 0; i < 60; i++) {
  const b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) { bid = b.browsers[0].browserId; break; }
  await sleep(1000);
}
if (!bid) { console.log("FAIL: 扩展没连上（60s 内）"); await c.close(); process.exit(1); }
console.log("connected:", bid);

const tabs = J(T(await call("tabs", { browserId: bid })));
const tab = (tabs.tabs || []).find((x) => /127\.0\.0\.1:8801/.test(x.url || "")) || (tabs.tabs || [])[0];
const tabId = tab.id;
console.log("tab:", tabId, tab.url);

const R = [];
const rec = (name, ok, info) => { R.push({ name, ok }); console.log((ok ? "PASS " : "FAIL ") + name + " | " + String(info).slice(0, 320)); };

async function freshTab(url) {
  await call("force_unlock", { browserId: bid, tabId, reason: "matrix" });
  const g = J(T(await call("goto", { browserId: bid, tabId, url })));
  await sleep(1600);
  return g;
}
async function snap(extra = {}) {
  await call("force_unlock", { browserId: bid, tabId, reason: "matrix" });
  return J(T(await call("snapshot", { browserId: bid, tabId, limit: 200, ...extra })));
}

// ═══ C：OOPIF 交互（t3.html：main → localhost:8802 c.html，跨 origin）═══
try {
  await freshTab("http://127.0.0.1:8801/t3.html");
  // OOPIF 是独立 target，attach 需要时间（实测 ~2-3s）；等它挂上再拍快照
  let s = null;
  for (let i = 0; i < 10; i++) {
    s = await snap({ allFrames: true });
    if ((s.nodes || []).some((n) => n.role === "button" && /inner-target/.test(n.name || ""))) break;
    await sleep(700);
  }
  const inner = (s.nodes || []).find((n) => n.role === "button" && /inner-target/.test(n.name || ""));
  rec("C1 OOPIF 节点进快照（有 sessionId + frameChain）", Boolean(inner && inner.sessionId && (inner.frameChain || []).length > 0),
    JSON.stringify({ n: (s.nodes || []).length, frames: (s.frames || []).length, sid: inner && !!inner.sessionId, chain: inner && (inner.frameChain || []).length }));
  if (!inner) throw new Error("no inner-target");
  await call("force_unlock", { browserId: bid, tabId, reason: "matrix" });
  const ck = J(T(await call("click", { browserId: bid, ref: inner.ref, token: s.token })));
  await sleep(300);
  await call("force_unlock", { browserId: bid, tabId, reason: "matrix" });
  const ev = J(T(await call("cdp", { browserId: bid, tabId, method: "Runtime.evaluate", params: { expression: "JSON.stringify({clicks: window.__clicks, m: window.__mclick})", returnByValue: true } })));
  const got = String(ev?.result?.result?.value || ev?.result?.value || "");
  rec("C2 点 OOPIF 里的 inner-target 命中", ck.ok === true && got.includes("inner-target"),
    JSON.stringify({ ok: ck.ok, got: got.slice(0, 200) }));
} catch (e) { rec("C OOPIF", false, e.message); }

// ═══ D：generation stale（旧 token 在导航后必报过期）═══
try {
  const s = await snap();
  await freshTab("http://127.0.0.1:8801/t6.html");
  await call("force_unlock", { browserId: bid, tabId, reason: "matrix" });
  const ck = J(T(await call("click", { browserId: bid, ref: 1, token: s.token })));
  rec("D 导航后旧 token → stale 不点错", ck.ok === false && ck.stale === true, JSON.stringify({ ok: ck.ok, stale: ck.stale, err: (ck.error || "").slice(0, 100) }));
} catch (e) { rec("D stale", false, e.message); }

// ═══ E：登录关（t7.html 密码框）→ login_required ═══
try {
  await call("force_unlock", { browserId: bid, tabId, reason: "matrix" });
  const g = J(T(await call("goto", { browserId: bid, tabId, url: "http://127.0.0.1:8801/t7.html" })));
  rec("E goto 登录页 → login_required + evidence", g.ok === true && g.userActionRequired?.type === "login_required"
      && Array.isArray(g.userActionRequired?.evidence) && g.userActionRequired.evidence.length > 0,
    JSON.stringify({ type: g.userActionRequired?.type, ev: (g.userActionRequired?.evidence || []).length, ec: g.errorCode }));
} catch (e) { rec("E login gate", false, e.message); }

// ═══ F：dialog pending → dialog accept ═══
try {
  await freshTab("http://127.0.0.1:8801/t6.html");
  const s = await snap();
  const btn = (s.nodes || []).find((n) => n.role === "button" && n.name === "弹窗");
  await call("force_unlock", { browserId: bid, tabId, reason: "matrix" });
  const t0 = Date.now();
  const ck = J(T(await call("click", { browserId: bid, ref: btn.ref, token: s.token })));
  const dt = Date.now() - t0;
  rec("F1 点弹窗 → gate 立即 user_action_required（不等 8s）", ck.ok === false && ck.errorCode === "user_action_required" && ck.pendingType === "dialog" && dt < 8000,
    JSON.stringify({ ec: ck.errorCode, pt: ck.pendingType, dt }));
  const d = J(T(await call("dialog", { browserId: bid, accept: true })));
  rec("F2 dialog accept + releaseCompensated", d.ok === true && d.releaseCompensated !== false, JSON.stringify({ ok: d.ok, rc: d.releaseCompensated }));
  await call("force_unlock", { browserId: bid, tabId, reason: "matrix" });
  const s2 = J(T(await call("snapshot", { browserId: bid, tabId, limit: 50 })));
  rec("F3 弹窗处理后 snapshot 恢复", s2.ok === true, JSON.stringify({ ok: s2.ok, n: s2.count }));
} catch (e) { rec("F dialog", false, e.message); }

// ═══ G：task 会话全链 ═══
try {
  await freshTab("http://127.0.0.1:8801/t6.html");
  // 同一个标签只允许一个 active 任务（设计如此）→ 先把这标签上遗留的 active/waiting_user 任务收掉
  const all = J(T(await call("task_status", { browserId: bid })));
  for (const t of (all.tasks || [])) {
    if (t.tabId === tabId && ["active", "waiting_user", "interrupted"].includes(t.status)) {
      await call("task_complete", { taskId: t.taskId, status: "abandoned" });
      console.log("  (cleanup leftover task " + t.taskId + " " + t.status + ")");
    }
  }
  const ts = J(T(await call("task_start", { browserId: bid, tabId, goal: "矩阵验收 task 会话" })));
  const tid = ts.taskId;
  rec("G1 task_start → active", ts.ok === true && ts.status === "active", JSON.stringify(ts).slice(0, 200));
  await call("force_unlock", { browserId: bid, tabId, reason: "matrix" });
  const s = J(T(await call("snapshot", { browserId: bid, tabId, limit: 200, taskId: tid })));
  await call("force_unlock", { browserId: bid, tabId, reason: "matrix" });
  const ck = J(T(await call("click", { browserId: bid, ref: 3, token: s.token, taskId: tid })));
  const st = J(T(await call("task_status", { taskId: tid })));
  const steps = st.task?.stepLog || [];
  rec("G2 带 taskId 的调用进 stepLog", steps.length >= 2 && steps.some((x) => x.tool === "click"),
    JSON.stringify({ steps: steps.length, tools: steps.map((x) => x.tool) }));
  // 错标签应被拒
  const bad = J(T(await call("snapshot", { browserId: bid, tabId: tabId + 9999, taskId: tid })));
  rec("G3 taskId 错标签被拒（task_reject）", bad.ok === false && bad.errorCode === "task_reject", JSON.stringify({ ec: bad.errorCode, err: (bad.error || "").slice(0, 80) }));
  const done = J(T(await call("task_complete", { taskId: tid, result: "matrix ok" })));
  rec("G4 task_complete → completed", done.ok === true && done.status === "completed", JSON.stringify(done));
  const after = J(T(await call("snapshot", { browserId: bid, tabId, taskId: tid })));
  rec("G5 completed 后带 taskId 调用被拒", after.ok === false && /已完成/.test(after.error || ""), JSON.stringify({ err: (after.error || "").slice(0, 80) }));
} catch (e) { rec("G task", false, e.message); }

// ═══ H：快照模式 interactive / diff ═══
try {
  await freshTab("http://127.0.0.1:8801/t6.html");
  const full = await snap();
  const inter = await snap({ mode: "interactive" });
  rec("H1 interactive 压缩（节点数 <= full）", inter.ok === true && (inter.nodes || []).length <= (full.nodes || []).length,
    JSON.stringify({ full: (full.nodes || []).length, inter: (inter.nodes || []).length }));
  await snap();
  const d = await snap({ mode: "diff" });
  rec("H2 diff 模式可用", d.ok === true && (d.mode === "diff" || d.mode === "interactive"), JSON.stringify({ mode: d.mode, added: (d.added || []).length, fallback: d.diffFallback }));
} catch (e) { rec("H snapshot modes", false, e.message); }

// ═══ I：wait_event 超时（无事件时返回 timedOut）═══
try {
  const ev = J(T(await call("events", { browserId: bid, allTabs: true })));
  const seq = ev.seq || 0;
  const w = J(T(await call("wait_event", { browserId: bid, types: ["captcha"], sinceSeq: seq, timeoutMs: 1200 })));
  rec("I wait_event 无事件 → timedOut + nextSeq", w.ok === false && w.timedOut === true && typeof w.nextSeq === "number",
    JSON.stringify({ ok: w.ok, timedOut: w.timedOut, nextSeq: w.nextSeq }));
} catch (e) { rec("I wait_event", false, e.message); }

// ═══ J：下载事件（t6 下载按钮）═══
try {
  await freshTab("http://127.0.0.1:8801/t6.html");
  const s = await snap();
  const dl = (s.nodes || []).find((n) => n.role === "button" && n.name === "下载");
  await call("force_unlock", { browserId: bid, tabId, reason: "matrix" });
  await call("click", { browserId: bid, ref: dl.ref, token: s.token });
  await sleep(1200);
  const dls = J(T(await call("downloads", { browserId: bid })));
  const last = (dls.downloads || []).slice(-1)[0];
  rec("J1 下载被 chrome.downloads 记录（有 name/state；默认不给完整路径）", Boolean(last && last.state === "complete" && last.name),
    JSON.stringify({ n: (dls.downloads || []).length, state: last?.state, name: last?.name, hasPath: Boolean(last?.filePath) }));
  const ev = J(T(await call("events", { browserId: bid, allTabs: true })));
  const hasDl = (ev.events || []).some((x) => x.type === "download_completed");
  rec("J2 events(allTabs) 有 download_completed", hasDl, JSON.stringify({ seq: ev.seq, types: (ev.events || []).map((x) => x.type).slice(-6) }));
} catch (e) { rec("J download", false, e.message); }

console.log("\n=== SUMMARY ===");
for (const r of R) console.log((r.ok ? "PASS " : "FAIL ") + r.name);
console.log("pass:", R.filter((x) => x.ok).length, "/", R.length);
fs.writeFileSync("D:/ai-browser-helper/mcp-bridge/.accept-matrix-result.json", JSON.stringify(R, null, 1));
await c.close();
process.exit(0);
