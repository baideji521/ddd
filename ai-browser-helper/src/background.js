// AI好帮手浏览器 · service worker（薄入口）
// 只做：连小桥、心跳重连、命令分发、弹窗问答。所有重活都在 cdp/* 和 recipes/*。
import { connectLoop, loadConfig, saveName, savePort } from "./bridge-client.js";
import * as cdp from "./cdp/client.js";
import { takeSnapshot, pageOf, getSnapshot, bumpGeneration, handlePageEvent, clearSnapshots, nodeAt, currentGeneration } from "./cdp/snapshot.js";
import { click, typeText, pressKey, scroll, selectOption, pollAfterAction, fingerprint } from "./cdp/actions.js";
import { beginCapture, getLogs, handleDialog, screenshot, screenshotToFile, currentDialog, dialogAutoOf } from "./cdp/events.js";
import { debugOp } from "./cdp/debug.js";
import { setBlocked, blockedOf, reapplyBlocking, blockedCount, resetBlockedCount, CATEGORIES, modeOf } from "./cdp/blocking.js";
import { aiChat, providerTab, isProviderUrl, PROVIDER_HOME } from "./recipes/ai-chat.js";
import { waitReady, sendPrompt, readAnswer, chatState } from "./recipes/site-bridge.js";
import { ensureCursor, moveCursor, hideCursor as cdpHideCursor } from "./cdp/cursor.js";
import { pageText } from "./cdp/text.js";
import { evaluate as cdpEvaluate, evaluateConfig } from "./cdp/evaluate.js";
import { setFileInputFiles, watchDownloads, getDownloads, cancelDownload, installDownloadsWatcher, publicDownloads } from "./cdp/files.js";
import { validateUpload, publicFileMeta, settleUploadResult } from "./cdp/upload.js";
import { EventBus, findEvent, detectUserGate } from "./cdp/event-bus.js";
import { makePending, isExpired, timeoutDefaultFor, blocksAction, canResumeByProbe, settlePending } from "./cdp/pending.js";
import { markNeedsRelease, needsRelease, takeRelease, clearRelease, getInputState } from "./cdp/input-state.js";
import { classifyUrl, externalSummary, makeApproval, consumeApproval } from "./cdp/scheme.js";
import { hiddenHint } from "./cdp/visibility.js";
import {
  acquire as acquireLock, release as releaseLock, lockInfo,
  heartbeat as lockHeartbeat, validate as validateLock, forceRelease as forceUnlock,
} from "./cdp/session-lock.js";

const LOG = "[AI好帮手浏览器]";
const log = (...a) => console.info(LOG, ...a);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// 显示 AI 光标，并把它挪到指定视口坐标（clicking=true 时闪一下波纹）
// 走 CDP 注入（附加了调试就能用，不需 host 权限）
async function showCursorAt(tabId, x, y, clicking = false) {
  if (!tabId) return;
  try {
    if (typeof x === "number" && typeof y === "number") {
      await moveCursor(tabId, x, y, clicking);
    } else {
      await ensureCursor(tabId);
    }
  } catch { /* 页面可能正在导航，下一轮再试 */ }
}

// 隐藏（断开或暂停时）
async function hideCursor(tabId) {
  if (!tabId) return;
  try { await cdpHideCursor(tabId); } catch {}
}

let status = { connected: false, port: 17601, browserName: "", browsers: [] };
// 暂停状态必须跨 service worker 重启保留：用户点「暂停操控」后，AI 超时/重连/SW 回收
// 都不能自动恢复操控，只有用户再次点「恢复操控」才可接手。存 chrome.storage.local。
let paused = false;
async function loadPaused() {
  try {
    const s = await chrome.storage.local.get("paused");
    paused = s.paused === true;
  } catch { paused = false; }
  return paused;
}
async function savePaused(v) {
  paused = v;
  try { await chrome.storage.local.set({ paused: v }); } catch {}
}
loadPaused();
// —— 强制时区语言（popup 勾选框+下拉，默认开 America/Los_Angeles · en-US）——
const TZ_ZONES = {"America/Los_Angeles":"src/tzcfg/la.js","America/New_York":"src/tzcfg/ny.js","America/Chicago":"src/tzcfg/chi.js","America/Denver":"src/tzcfg/den.js","America/Phoenix":"src/tzcfg/phx.js","Pacific/Honolulu":"src/tzcfg/hnl.js","Asia/Shanghai":"src/tzcfg/sha.js","Asia/Tokyo":"src/tzcfg/tyo.js","Europe/London":"src/tzcfg/lon.js","Europe/Paris":"src/tzcfg/par.js","UTC":"src/tzcfg/utc.js"};
let tzLang = { enabled: true, timezone: "America/Los_Angeles", language: "en-US" };
async function applyTzLang(cfg) {
  tzLang = { enabled: cfg?.enabled !== false, timezone: TZ_ZONES[cfg?.timezone] ? cfg.timezone : "America/Los_Angeles", language: "en-US" };
  try { await chrome.storage.local.set({ tzLang }); } catch {}
  try { await chrome.declarativeNetRequest.updateEnabledRulesets(tzLang.enabled ? { enableRulesetIds: ["accept_language_en_us"] } : { disableRulesetIds: ["accept_language_en_us"] }); } catch {}
  try {
    const old = await chrome.scripting.getRegisteredContentScripts({ ids: ["tz-lang-fixed"] }).catch(() => []);
    if (old.length) await chrome.scripting.unregisterContentScripts({ ids: ["tz-lang-fixed"] });
    if (tzLang.enabled) await chrome.scripting.registerContentScripts([{ id: "tz-lang-fixed", matches: ["<all_urls>"], js: [TZ_ZONES[tzLang.timezone], "src/tz-la.js"], runAt: "document_start", world: "MAIN", allFrames: true, persistAcrossSessions: true }]);
  } catch (e) { log("tz-lang register fail", e?.message || e); }
  try { await chrome.action.setTitle({ title: tzLang.enabled ? ("AI好帮手 · " + tzLang.timezone + " · en-US 已开启") : "AI好帮手 · 时区语言固定已关闭" }); } catch {}
  try { await chrome.action.setBadgeText({ text: tzLang.enabled ? "US" : "" }); await chrome.action.setBadgeBackgroundColor({ color: "#21a366" }); } catch {}
  applyTzToAllTabs();
  return tzLang;
}
async function loadTzLang() { try { const g = await chrome.storage.local.get("tzLang"); return await applyTzLang(g.tzLang || tzLang); } catch { return tzLang; } }
loadTzLang();
try { chrome.alarms.create("tz-lang-reapply", { periodInMinutes: 1 }); chrome.alarms.onAlarm.addListener((a) => { if (a.name === "tz-lang-reapply") loadTzLang(); }); } catch {}
let tabId = null;          // 当前被操控的标签
let tabTitle = "";          // 当前被操控标签的标题（弹窗显示）
let lastAction = "等待 AI 的第一个动作";
let currentWs = null;

// —— 事件总线（Muse 第 5 项）：把值得 AI 知道的页面/浏览器事件统一成有序事件 ——
const eventBus = new EventBus();
let CUR_BROWSER_ID = "";       // 当前连上来的 browserId（onWs 时设置）
let CUR_TASK_ID = "";          // 最近一次带 taskId 的调用
let EPOCH = Date.now();        // 进程代号：SW 重启后 epoch 会变（Muse：事件带 epoch 判是否断过）
// Muse 9：gateWaiters —— dialog 到达就立刻唤醒正在派发 Input 的等待者，
// 不用等 CDP 的 8 秒超时（Promise.race 立刻以 user_action_required 返回）。
const gateWaiters = new Map();   // tabId -> Set<resolve>
function addGateWaiter(tab, resolve) {
  if (!gateWaiters.has(tab)) gateWaiters.set(tab, new Set());
  gateWaiters.get(tab).add(resolve);
  return () => gateWaiters.get(tab)?.delete(resolve);
}
function notifyGate(tab, pending) {
  const set = gateWaiters.get(tab);
  if (!set) return;
  for (const resolve of [...set]) { try { resolve({ gate: pending }); } catch {} }
  set.clear();
}

function pushEvent(type, tab, payload = {}, extra = {}) {
  return eventBus.push({ tabId: tab, type, payload,
    browserId: CUR_BROWSER_ID, taskId: CUR_TASK_ID, epoch: EPOCH, ...extra });
}

// —— pending 闭环（Muse 第 5 项补强）：dialog / file_chooser / external_protocol 卡住时 ——
const pendingByTab = new Map();   // tabId -> pending
// Muse 4：外部协议 pending 的原始动作（只放扩展内存 —— 重启即丢，要求重新触发）
const pendingActions = new Map(); // pendingId -> { kind:"click"|"goto", url, tabId, ... }
const pendingApprovals = new Map(); // tabId -> approval（60 秒一次性）
// 上传后有些站点（DeepSeek/ChatGPT 等）会立刻清空 input[type=file]，把文件转成预览卡片/附件 chip。
// 这时按「input 里还有没有文件」复核会误判成失败并让 pending 卡死。
// 所以 input 空时再探一次页面：文件名/basename 是否出现在 img[alt|src] / 元素文本 / title 里。
// 纯 CDP，不改产品状态。返回命中的证据数组（空数组=没找到）。
async function probeUploadEvidence(id, fileNames = []) {
  const names = (fileNames || []).map((n) => String(n).split(/[\/]/).pop()).filter(Boolean);
  if (!names.length) return [];
  const expr = `(() => {
    const names = ${JSON.stringify(names)};
    const hits = new Set();
    for (const n of names) {
      // 图片预览 alt / src
      for (const img of document.querySelectorAll('img')) {
        const alt = img.getAttribute('alt') || '';
        const src = img.getAttribute('src') || '';
        if (alt.includes(n) || src.includes(n)) hits.add('img:' + n);
      }
      // 任意叶子节点文本 / title / aria-label
      for (const el of document.querySelectorAll('[title],[aria-label]')) {
        const t = (el.getAttribute('title') || '') + ' ' + (el.getAttribute('aria-label') || '');
        if (t.includes(n)) hits.add('attr:' + n);
      }
      if ((document.body?.innerText || '').includes(n)) hits.add('text:' + n);
    }
    return JSON.stringify([...hits]);
  })()`;
  const r = await cdp.send(id, "Runtime.evaluate", { expression: expr, returnByValue: true }).catch(() => null);
  if (r && r.__cdpError) return [];
  try { return JSON.parse(r?.result?.value || "[]"); } catch { return []; }
}

function currentPending(tab) {
  const p = pendingByTab.get(tab);
  if (!p) return null;
  if (p.status === "pending" && isExpired(p)) { expirePending(tab); return null; }
  return p.status === "pending" ? p : null;
}

// 把 pending 的变化告诉小桥（Muse 3：小桥是权威存储）
function syncPendingToBridge(op, p, extra = {}) {
  try {
    if (!currentWs || currentWs.readyState !== 1) return;
    currentWs.send(JSON.stringify({
      type: "pending_sync", op, taskId: CUR_TASK_ID || "",
      pendingId: p?.id || extra.pendingId || "", version: ++pendingSyncSeq,
      pending: op === "upsert" ? {
        pendingId: p.id, type: p.type, status: p.status,
        createdAt: p.createdAt, expiresAt: p.expiresAt,
        eventSeq: p.eventSeq || 0, browserId: CUR_BROWSER_ID,
        context: p.context || {},
      } : null,
      ...extra,
    }));
  } catch {}
}
let pendingSyncSeq = 0;

function setPending(tab, p) { pendingByTab.set(tab, p); syncPendingToBridge("upsert", p); }
function clearPending(tab, p, status = "resolved") {
  const cur = pendingByTab.get(tab);
  if (cur && (!p || cur.id === p.id)) pendingByTab.delete(tab);
  if (p) pendingActions.delete(p.id);
  if (p) {
    pushEvent(`pending_${status}`, tab, { pendingId: p.id, type: p.type });
    syncPendingToBridge("settle", p, { status });
  }
}
let pendingTimer = null;
function ensurePendingTimer() {
  if (pendingTimer) return;
  pendingTimer = setInterval(() => {
    for (const [tab] of [...pendingByTab.entries()]) {
      const p = pendingByTab.get(tab);
      if (p && p.status === "pending" && isExpired(p)) expirePending(tab);
    }
  }, 1000);
  try { pendingTimer.unref?.(); } catch {}
}
function expirePending(tab) {
  const p = pendingByTab.get(tab);
  if (!p) return;
  const def = timeoutDefaultFor({ type: p.type, dialogType: p.context?.dialogType });
  p.status = "expired"; p.defaultAction = def.action;
  pushEvent("pending_expired", tab, { pendingId: p.id, type: p.type, defaultAction: def.action, note: def.note });
  if (p.type === "dialog") { handleDialog(tab, { accept: def.action === "accept" }).catch(() => {}); }
  syncPendingToBridge("settle", p, { status: "expired" });
  pendingByTab.delete(tab);
}

// 页面导航后可能需要重新挂事件；这里监听 debugger 事件统一转发给 events 层
cdp.onDebuggerEvent((source, method, params) => {
  // 页面导航/SPA 路由/换文档 -> generation 推进，旧快照编号立即作废（防点错硬闸）
  if (source?.tabId && !source?.sessionId) handlePageEvent(source.tabId, method, params);
  cdp.dispatchEvent(source, method, params);
  // —— 事件总线提取（Muse 第 5 项）——
  try {
    const t = source?.tabId;
    if (method === "Runtime.bindingCalled" && params.name === "__abhPauseToggle") {
      setPausedAll(params.payload !== "resume", "floating-button").catch(() => {});
    } else if (method === "Page.javascriptDialogOpening") {
      pushEvent("dialog", t, { message: params.message || "", type: params.type || "", url: params.url || "" });
      // Muse：dialog 到达即建 pending（超时后按安全默认识别 alert accept / confirm dismiss）
      const autoDlg = t != null ? dialogAutoOf(t) : null;
      if (autoDlg) {
        pushEvent("dialog_auto", t, { action: autoDlg, type: params.type || "" });
        handleDialog(t, { accept: autoDlg === "accept", promptText: params.defaultPrompt || "" }).catch(() => {});
      } else if (t != null) {
        const pendDlg = makePending({ type: "dialog", tabId: t, browserId: CUR_BROWSER_ID, taskId: CUR_TASK_ID,
          context: { dialogType: params.type || "", message: (params.message || "").slice(0, 200) }, eventSeq: eventBus.seq });
        setPending(t, pendDlg);
        ensurePendingTimer();
        notifyGate(t, pendDlg);   // 立刻唤醒正在等 Input 的调用（不用等 8s 超时）
      }
    } else if (method === "Page.frameNavigated" && !params.frame?.parentId) {
      pushEvent("navigation", t, { url: params.frame?.url || "" });
    } else if (method === "Runtime.consoleAPICalled" && (params.type === "error" || params.type === "assert")) {
      const text = (params.args || []).map((a) => a.value ?? a.description ?? a.type).join(" ").slice(0, 300);
      pushEvent("console_error", t, { text });
    } else if (method === "Network.loadingFailed") {
      pushEvent("network_error", t, { error: params.errorText || "", type: params.type || "" });
    } else if (method === "Network.responseReceived" && (params.response?.status === 401 || params.response?.status === 403)) {
      pushEvent("login_required", t, { url: params.response?.url || "", status: params.response.status });
    } else if (method === "Page.fileChooserOpened") {
      pushEvent("file_chooser", t, { mode: params.mode || "" });
      if (t != null) {
        const pendFc = makePending({ type: "file_chooser", tabId: t, browserId: CUR_BROWSER_ID, taskId: CUR_TASK_ID,
          context: { mode: params.mode || "" }, eventSeq: eventBus.seq });
        setPending(t, pendFc);
        ensurePendingTimer();
        notifyGate(t, pendFc);
      }
    } else if (method === "Browser.downloadWillBegin") {
      pushEvent("download_started", t, { filename: params.suggestedFilename || "", url: params.url || "" });
    } else if (method === "Browser.downloadProgress" && params.state === "completed") {
      pushEvent("download_completed", t, { filename: params.suggestedFilename || "", url: params.url || "" });
    }
  } catch {}
});
async function applyTzToTab(tab) {
  try {
    const id = tab?.id; if (!id) return;
    const url = tab.url || tab.pendingUrl || "";
    if (url && !/^https?:|^about:blank/.test(url)) return;
    await cdp.attach(id);
  } catch {}
}
async function applyTzToAllTabs() {
  try { const tabs = await chrome.tabs.query({}); for (const tab of tabs) applyTzToTab(tab); } catch {}
}
chrome.tabs.onUpdated.addListener((id, info, tab) => {
  if (info.url || info.status === "loading") bumpGeneration(id, "tab-updated", info.url || "");
  if (info.status === "loading" || info.status === "complete" || info.url) applyTzToTab(tab || { id, url: info.url || "" });
});
// 下载事件（Muse：chrome.downloads 的 onCreated/onChanged 才是可靠的来源）
installDownloadsWatcher();
try {
  chrome.downloads?.onCreated?.addListener((item) => {
    pushEvent("download_started", tabId, {
      filename: String(item.filename || "").slice(0, 200), downloadId: item.id ?? null,
      url: String(item.url || "").slice(0, 200),
    });
  });
  chrome.downloads?.onChanged?.addListener((delta) => {
    if (delta?.state?.current === "complete") {
      pushEvent("download_completed", tabId, { downloadId: delta.id ?? null,
        filename: String(delta.filename?.current || "").slice(0, 200) });
    } else if (delta?.state?.current === "interrupted") {
      pushEvent("download_failed", tabId, { downloadId: delta.id ?? null,
        reason: String(delta.error?.current || "") });
    }
  });
} catch {}

chrome.tabs.onCreated?.addListener((tab) => { try { pushEvent("tab_created", tab.id, { url: tab.url || tab.pendingUrl || "" }, { openerTabId: tab.openerTabId }); } catch {}  applyTzToTab(tab); });
chrome.debugger.onDetach.addListener((source) => {
  cdp.dispatchEvent(source, "___detached", {});
  log("CDP 断开", source.tabId);
});
chrome.tabs.onRemoved.addListener((id) => { clearSnapshots(id); if (id === tabId) tabId = null; });

const CURRENT_BY_AGENT = new Map();  // ABH-PARALLEL-20261223 每号自己的当前标签
async function ensureTab(commandTabId, ownerKey) {
  let id = commandTabId || (ownerKey ? CURRENT_BY_AGENT.get(ownerKey) : null) || tabId;
  // 没指定也没选定时，自动拿当前活动标签（跳过 chrome:// 等控不了的页）
  if (!id) {
    const [active] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
    if (active && active.id && /^https?:/.test(active.url || "")) {
      id = active.id;
      tabTitle = active.title || "";
    }
  }
  if (!id) return { error: "还没有可操控的标签；先用 open 打开一个网页，或用 tabs 查看后指定 tabId" };
  // ChatGPT/Grok #2：动作前核一遍 debugger 是否真还连着（SW 被杀/用户点取消会让内存里的 session stale）
  const reallyAttached = cdp.isAttached(id) ? await cdp.verifyAttached(id) : false;
  if (!reallyAttached) {
    const ok = await cdp.attach(id);
    if (!ok) return { error: `附加标签 ${id} 失败；检查标签是否被 DevTools 占用或是 chrome:// 页面` };
    await beginCapture(id);
    await reapplyBlocking(id);   // 之前设过的屏蔽设置，重新挂上
  }
  tabId = id; if (ownerKey) CURRENT_BY_AGENT.set(ownerKey, id);
  // 一选定标签就把 AI 光标亮出来（只要 AI 在操控就必须能看见它在哪）
  if (!paused) showCursorAt(id).catch(() => {});
  return { tabId: id };
}

// 后台标签页（document.visibilityState === "hidden"）下 Chrome 会静默丢弃
// Input.dispatchMouseEvent / dispatchKeyEvent（实测），所以动作前先把它激活。

// Muse 第 5 项：动作后探一下是不是卡在「需要用户亲自处理」的关口（登录 / 验证码 / 支付）。
// 不改任何快照 token（只读 DOM），命中就返回 { type, prompt }。
// 动作后探关口并把结果并入响应（Muse：type/press/click 都一样处理）
async function withGate(res, id) {
  if (!res || res.ok !== true) return res;
  const gate = await probeUserGate(id);
  if (!gate) return res;
  pushEvent(gate.type, id, { prompt: gate.prompt, evidence: gate.evidence });
  return { ...res, userActionRequired: gate, errorCode: "user_action_required",
    nextAction: gate.prompt + " 处理完告诉我，再继续。" };
}

async function probeUserGate(id) {
  try {
    const r = await cdp.send(id, "Runtime.evaluate", {
      expression: `(() => {
        const out = [];
        const q = (sel) => Array.from(document.querySelectorAll(sel)).slice(0, 30);
        for (const el of q("input")) {
          out.push({ role: "textbox", name: el.getAttribute("aria-label") || el.placeholder || el.name || "",
            type: el.type || "", autocomplete: el.autocomplete || "", id: el.id || "" });
        }
        for (const el of q("iframe")) out.push({ role: "link", name: (el.title || "") + " " + (el.src || "") });
        for (const el of q("button, a, h1, h2, label")) out.push({ role: "button", name: (el.innerText || "").slice(0, 80) });
        return JSON.stringify({ nodes: out, url: location.href, title: document.title,
          text: (document.body && document.body.innerText || "").slice(0, 3000) });
      })()`,
      returnByValue: true,
    });
    if (r?.__cdpError) return null;
    let parsed = {};
    try { parsed = JSON.parse(r?.result?.value || "{}"); } catch { return null; }
    const nodes = parsed.nodes || [];
    // ChatGPT 评审 #5：多信号判定（URL + DOM 结构 + input type + 文案），带 evidence，避免误判
    const gate = detectUserGate(nodes, { url: parsed.url || "", title: parsed.title || "", text: parsed.text || "" });
    if (!gate) return null;
    if (!gate.evidence) gate.evidence = [];
    return gate;
  } catch { return null; }
}


// Muse 4：click 前看目标元素的 href —— 只查有 href 的（link 等），拿不到就放行（让 click 自己处理）。
async function preflightClickHref(id, ref, token) {
  try {
    const found = nodeAt(id, token, ref);
    if (found.error || !found.node) return null;
    const node = found.node;
    const sid = node.sessionId || null;
    const r = await cdp.send(id, "DOM.resolveNode", { backendNodeId: node.backendNodeId }, { sessionId: sid }).catch(() => null);
    const objId = r?.object?.objectId;
    if (!objId) return null;
    const hr = await cdp.send(id, "Runtime.callFunctionOn", {
      objectId: objId,
      functionDeclaration: `function(){ const a = this.closest ? this.closest('a[href]') : null; const el = a || this; return (el.getAttribute && (el.getAttribute('href') || el.getAttribute('formaction'))) || ''; }`,
      returnByValue: true,
    }, { sessionId: sid }).catch(() => null);
    const href = String(hr?.result?.value || "").trim();
    if (!href) return null;
    // 相对 URL 的 scheme 为空 → classifyUrl 会判 allow（符合预期：不算外部协议）
    const c = classifyUrl(href);
    return { ...c, url: href };
  } catch { return null; }
}

async function ensureTabVisible(id) {
  try {
    const t = await chrome.tabs.get(id);
    if (!t) return false;
    const w = await chrome.windows.get(t.windowId).catch(()=>null);
    if (t.active && w && w.focused) return true;
    if (!w || !w.focused) await chrome.windows.update(t.windowId, { focused: true }).catch(()=>{});
    if (!t.active) { await chrome.tabs.update(id, { active: true }); await sleep(30); }
    return true;
  } catch { return false; }
}

// OpenCLI #2520/#2664：document.visibilityState 才是「输入会不会被 Chrome 丢掉」的真凭据。
// （tab.active 在窗口最小化/被完全遮挡时仍是 true，但渲染器是 hidden → Input 会被静默丢弃。）
async function probeVisibility(id) {
  try {
    const r = await cdp.send(id, "Runtime.evaluate", { expression: "document.visibilityState", returnByValue: true });
    if (r && r.__cdpError) return "";
    return String(r?.result?.value || "");
  } catch { return ""; }
}

/**
 * 派发原生 Input 前调用：先激活 tab（同窗口切 active），再记一下 visibilityState。
 * 注意（本机实测修正 2026-12-19）：Chrome 窗口「不在前台」时所有 tab 都是 hidden，但**点击/按键仍然能成功**。
 * 所以这里**不拦截**，只返回 hiddenHint；动作失败时把提示附在结果里，让用户去还原窗口/切回 tab。
 */
async function noteInputVisibility(id, { skip = false } = {}) {
  if (!skip) await ensureTabVisible(id);  // ABH-PARALLEL background时不切活动标签
  if (skip) return null;
  return hiddenHint(await probeVisibility(id));
}

/** 把 hidden 提示附加到动作结果上（只对「没生效」或「失败」的结果附，避免正常动作里噪音）。 */
function withHiddenHint(result, hint) {
  if (!hint || !hint.hidden || !result) return result;
  // 成功且 changed（或成功但本身就是不需要 changed 的 press/scroll）→ 不啰嗦；失败/没变化才提示
  const needHint = !result.ok || result.changed === false || result.errorCode;
  if (!needHint) return result;
  return { ...result, visibilityState: result.visibilityState || "hidden", visibilityNote: hint.note };
}

// 每个命令统一入口：返回 { ok, ... }
// 只读命令不拿会话锁（可以多人同时看），写操作必须持锁
const READ_ONLY_LOCK = new Set(["tabs", "snapshot", "screenshot", "console_network", "page_text", "blocked_info", "wait_for", "downloads", "evaluate_config", "lock_status", "debug"]);

async function handle(action, params) {
  // tabs / open 不需要先有被操控标签（否则永远选不出标签）
  if (action === "pause_status") return { ok: true, paused, owner: paused ? "Ha" : "agent" };
  if (action === "pause") return setPausedAll(true, "agent-request");
  if (action === "resume") return setPausedAll(false, "agent-resume");
  if (action === "tabs") {
    const tabs = await chrome.tabs.query({});
    // 传了 tabId 就是选定这个标签作为被操控目标
    if (typeof params.tabId === "number" && tabs.some((x) => x.id === params.tabId)) {
      tabId = params.tabId;
      tabTitle = tabs.find((x) => x.id === params.tabId)?.title || "";
      lastAction = `选定标签 ${tabTitle || params.tabId}`;
    }
    return { ok: true, current: tabId, tabs: tabs.map((x) => ({ id: x.id, title: x.title, url: x.url })) };
  }
  if (action === "release_lock") {
    // 主动释放会话锁：必须 owner + connectionId + lockId 三者匹配
    const owner = String(params.client || "default");
    return releaseLock(params.tabId ?? tabId, owner, params.connection || "", params.lockId || "");
  }
  if (action === "force_unlock") {
    // 管理级：强制解锁（仅本地，记录原因）
    return forceUnlock(params.tabId ?? tabId, { by: params.by || "local", reason: params.reason || "" });
  }
  if (action === "lock_heartbeat") {
    return lockHeartbeat(params.tabId ?? tabId, String(params.client || "default"),
      params.connection || "", params.lockId || "");
  }
  if (action === "lock_status") {
    return { ok: true, locks: lockInfo(), current: tabId ? lockInfo().find((x) => x.tabId === tabId) || null : null };
  }
  if (action === "reconnect_debugger") {
    // 手动救场：把已知 tab 重新 attach（或传 tabId 单独重挂）
    if (typeof params.tabId === "number") {
      await cdp.detach(params.tabId).catch(() => {});
      const ok = await cdp.attach(params.tabId);
      return { ok, tabId: params.tabId };
    }
    const restored = await cdp.restoreAttached();
    return { ok: true, attached: cdp.attachedTabs(), restored };
  }
  if (action === "reload_extension") {
    // 自我重载不需要标签（之前放在 switch 里被 ensureTab 拦了）
    try {
      setTimeout(() => { try { chrome.runtime.reload(); } catch {} }, 200);
      return { ok: true, reloading: true };
    } catch (e) { return { ok: false, error: e.message || String(e) }; }
  }
  if (action === "open") {
    const tab = await chrome.tabs.create({ url: "about:blank", active: !params.background });  // ABH-PARALLEL
    try { if (await cdp.attach(tab.id)) await beginCapture(tab.id); } catch {}
    await chrome.tabs.update(tab.id, { url: params.url });
    bumpGeneration(tab.id, "open", params.url);
    tabId = tab.id; CURRENT_BY_AGENT.set(String(params.agent_id || params.client || "default"), tab.id);
    tabTitle = params.url;
    lastAction = `打开 ${params.url}`;
    await sleep(1200);
    injectPauseButton(tab.id).catch(() => {});
    return { ok: true, tabId: tab.id };
  }

  const t = await ensureTab(params.tabId, String(params.agent_id || params.client || "default"));  // ABH-PARALLEL
  if (t.error) return { ok: false, error: t.error };
  const id = t.tabId;
  injectPauseButton(id).catch(() => {});
  const base = { token: params.token };
  // ChatGPT 评审 #4：记下动作开始时的 attachment epoch；中途被 detach（用户点了“取消”/SW 被杀）
  // 动作结束后 epoch 会变 → 统一转成 debugger_detached，不重放非幂等动作。
  const epochBefore = cdp.attachmentEpoch(id);

  // Muse 3：上一轮按钮按下被中断（needsRelease）→ 先补发一次 mouseReleased（控制通道），
  // 成功才清标记；补不上就拦写动作（返回 unknown_outcome），绝不自动重点。
  if (needsRelease(id) && !READ_ONLY_LOCK.has(action) && action !== "dialog" && action !== "pending_resolve") {
    const pos = takeRelease(id);
    if (pos) {
      const r = await cdp.send(id, "Input.dispatchMouseEvent", {
        type: "mouseReleased", x: pos.x, y: pos.y, button: pos.button || "left", clickCount: 1,
      }).catch(() => null);
      if (r && !r.__cdpError) clearRelease(id);
      else return { ok: false, errorCode: "input_state_uncertain", retryable: false,
        error: "上次点击的 mousePressed 已发出但没确认松开（补发 mouseReleased 失败）",
        nextAction: "先 snapshot 看现场；不要重试点击（可能已经生效）；必要时 reload 页面清掉输入状态" };
    }
  }

  // Muse 第 5 项补强：有 pending（dialog / file_chooser 卡着）时，写动作会被挡，
  // 返回 user_action_required + pendingId，让 AI 先处理 pending（不挂死）。
  const pend = currentPending(id);
  if (pend && blocksAction(pend, action, [...READ_ONLY_LOCK, "dialog", "dialog_answer", "set_file", "upload", "pending_list", "pending_resolve", "debug"])) {
    return { ok: false, errorCode: "user_action_required", pendingId: pend.id, pendingType: pend.type,
      error: `标签 ${id} 上有待处理的 ${pend.type}（pendingId=${pend.id}），先处理它再继续`,
      nextAction: pend.type === "dialog" ? "调用 dialog 工具 accept/dismiss 处理弹窗"
        : (pend.type === "file_chooser" ? "用 set_file 提交文件，或让用户处理" : "等用户确认") };
  }

  // 会话锁：写操作要先拿锁（只读命令不拿），防两个客户端同时改同一个标签
  const owner = String(params.client || "default");
  const connection = String(params.connection || "");
  // 动作级锁：写操作拿锁，跑完 switch 无论成功/超时/报错都在 finally 里释放。
  // （Muse 8：TTL 只做崩溃兜底，不该让一次超时的 click 把标签占 5 分钟）
  let actionLockId = null;
  if (!READ_ONLY_LOCK.has(action)) {
    const got = acquireLock(id, owner, connection);
    if (!got.ok) return got;
    // 后续业务操作校验：fencing token 还在不在（防止中途被接管）
    const check = validateLock(id, owner, connection, got.lockId);
    if (!check.ok) return check;
    actionLockId = got.lockId;
  }
  try {
  // ChatGPT 评审 #6：gate waiter 必须在动作开始**之前**注册（否则 dialog 事件在
  // waiter 注册前到达就丢了）。所以先注册，再跑动作。
  const GATEABLE_PRE = new Set(["click", "type", "press", "scroll", "select", "goto"]);
  let cancelWaiter = () => {};
  let gateP = null;
  if (GATEABLE_PRE.has(action)) {
    let resolveGate;
    gateP = new Promise((resolve) => { resolveGate = resolve; });
    cancelWaiter = addGateWaiter(id, resolveGate);
  }
  // 把 switch 包成 Promise，便于和「dialog 到达」的 gate 做 race（Muse 9）。
  const runAction = (async () => {
  switch (action) {
    case "goto": {
      // Muse 4：goto 前先看 scheme —— javascript/file/chrome 等直拒；外部协议建 pending 等批准
      const gv = classifyUrl(params.url);
      if (gv.verdict === "reject") {
        return { ok: false, errorCode: "scheme_rejected", retryable: false, scheme: gv.scheme,
          error: gv.reason, nextAction: "这个协议不允许导航；换 http/https 地址" };
      }
      if (gv.verdict === "confirm") {
        const ap = pendingApprovals.get(id) || null;
        const okApprove = ap && consumeApproval(ap, { pendingId: ap.pendingId, scheme: gv.scheme }).ok;
        if (!okApprove) {
          const pend = makePending({ type: "external_protocol", tabId: id, browserId: CUR_BROWSER_ID, taskId: CUR_TASK_ID,
            context: externalSummary(params.url, { action: "goto", tabId: id, generation: currentGeneration(id) }),
            eventSeq: eventBus.seq });
          setPending(id, pend);
          pendingActions.set(pend.id, { kind: "goto", url: params.url, tabId: id });
          ensurePendingTimer();
          return { ok: false, errorCode: "user_action_required", pendingId: pend.id, pendingType: "external_protocol",
            error: `goto 目标是外部协议 ${gv.scheme}（pendingId=${pend.id}），要用户批准`,
            nextAction: "把这件事告诉用户；批准后调 pending_resolve({pendingId, approve:true}) 重试" };
        }
        if (ap) pendingApprovals.delete(id);
      }
      // 先 attach 再导航：这样从首字节开始的请求/控制台都能抓到（参考 chrome-bridge）
      if (!cdp.isAttached(id)) {
        const ok = await cdp.attach(id);
        if (ok) await beginCapture(id);
      }
      bumpGeneration(id, "goto", params.url);
      const _gt=await chrome.tabs.update(id, params.background ? { url: params.url } : { url: params.url, active: true });  // ABH-PARALLEL 后台导航不抢前台
      if (!params.background) await chrome.windows.update(_gt.windowId, { focused: true }).catch(()=>{});
      tabTitle = params.url;
      lastAction = `跳转到 ${params.url}`;
      for (let _i=0;_i<20;_i++){ try{ const _r=await cdp.send(id,"Runtime.evaluate",{expression:"document.readyState+'|'+location.href",returnByValue:true}); const _v=String(_r?.result?.value||""); if((_v.startsWith("interactive|")||_v.startsWith("complete|")) && !_v.includes("about:blank")) break; }catch{} await sleep(150); }
      // 导航会把 CDP 的 file chooser 拦截状态清掉（实测 t9 上 goto 后点「选择文件」没 pending）→ 重新设上
      try { await cdp.send(id, "Page.setInterceptFileChooserDialog", { enabled: true }); } catch {}
      return await withGate({ ok: true, tabId: id, background: !!params.background }, id);
    }
    case "snapshot": {
      // 传了 token + offset 就是翻页（不再重新取树）；否则重新取一份
      if (params.token && (params.offset !== undefined || params.page)) {
        return pageOf(params.token, { limit: params.limit, offset: params.offset });
      }
      const snap = await takeSnapshot(id, {
        limit: params.limit, offset: params.offset,
        onlyVisible: params.onlyVisible, allFrames: Boolean(params.allFrames),
        mode: params.mode || "full", query: params.query || "", max: params.max || 60,
      });
      if (snap.ok) lastAction = `快照 ${snap.count ?? snap.total ?? 0} 项`;
      return snap;
    }
    case "cdp": {
      // 通用 CDP 入口：任意 CDP 方法（参考 chrome-bridge 的 chrome_cdp）
      // 只拦破坏性的（关浏览器/崩溃/清数据/改安全设置），其余全放
      const method = String(params.method || "");
      if (!/^[A-Za-z]+\.[A-Za-z]+$/.test(method)) {
        return { ok: false, error: `CDP 方法写法不对：${method}（应形如 Page.getLayoutMetrics）` };
      }
      const DENY = /^(Browser\.(close|crash|setPermission)|Target\.(closeTarget|closeBrowserContext)|Storage\.clearDataForOrigin|Network\.(clearBrowserCookies|clearBrowserCache|deleteCookies)|Security\.|Page\.(setDocumentContent|removeScriptToEvaluateOnNewDocument)|Origin|Tethering\.|SystemInfo\.)/;
      if (DENY.test(method)) return { ok: false, error: `该方法被禁止（破坏性）：${method}` };
      const r = await cdp.send(id, method, params.params || {});
      if (r.__cdpError) return { ok: false, error: r.__cdpError };
      return { ok: true, method, result: r };
    }
    case "debug": {
      const r = await debugOp(id, params);
      if (r.ok) lastAction = `debug ${params.op || ""}`;
      return r;
    }
    case "screenshot":
      // toFile=true 时落盘（不返回大 base64，不会把 stdio 撑爆）
      return params.toFile
        ? screenshotToFile(id, params)
        : screenshot(id, params);
    case "click": {
      // 窗口不在前台时 visibilityState=hidden，但点击依然可能成功 → 不拦截，只在失败时附提示
      const visHint1 = await noteInputVisibility(id, { skip: !!params.background });  // ABH-PARALLEL
      // Muse 5：开文件选择拦截（只有开了它 Chrome 才发 Page.fileChooserOpened，
      // file_chooser pending 才能建起来）。失败不挡（旧 Chrome 可能没有这方法）。
      try { await cdp.send(id, "Page.setInterceptFileChooserDialog", { enabled: true }); } catch {}
      // Muse 4：click 前预检目标 href —— javascript/file/chrome 直拒；外部协议建 pending 等用户批准
      const hv = await preflightClickHref(id, params.ref, params.token);
      if (hv && hv.verdict === "reject") {
        return { ok: false, errorCode: "scheme_rejected", retryable: false, scheme: hv.scheme,
          error: hv.reason, nextAction: "这个链接的协议不允许点击" };
      }
      if (hv && hv.verdict === "confirm") {
        const ap = pendingApprovals.get(id) || null;
        const okApproved = ap && consumeApproval(ap, { pendingId: ap.pendingId, scheme: hv.scheme }).ok;
        if (!okApproved) {
          const pend = makePending({ type: "external_protocol", tabId: id, browserId: CUR_BROWSER_ID, taskId: CUR_TASK_ID,
            context: externalSummary(hv.url, { action: "click", tabId: id, ref: params.ref, generation: currentGeneration(id) }),
            eventSeq: eventBus.seq });
          setPending(id, pend);
          pendingActions.set(pend.id, { kind: "click", url: hv.url, tabId: id, ref: params.ref, token: params.token });
          ensurePendingTimer();
          return { ok: false, errorCode: "user_action_required", pendingId: pend.id, pendingType: "external_protocol",
            error: `这个链接是外部协议 ${hv.scheme}（pendingId=${pend.id}），点了会唤起外部程序 —— 要用户批准`,
            nextAction: "告诉用户；批准后调 pending_resolve({pendingId, userConfirmed:true}) 再点" };
        }
        if (ap) pendingApprovals.delete(id);
      }
      const r = await click(id, { ...base, ref: params.ref, allowDangerous: Boolean(params.allowDangerous),
        expect: params.expect || null,
        waitMs: typeof params.waitMs === "number" ? params.waitMs : 5000,
        onPoint: async (x, y, clicking) => { await showCursorAt(id, x, y, clicking); } });
      if (r.ok) lastAction = `点击 ${r.clicked.name || r.clicked.ref}`;
      return withHiddenHint(r.ok ? await withGate(r, id) : r, visHint1);
    }
    case "type": {
      const visHint2 = await noteInputVisibility(id, { skip: !!params.background });  // ABH-PARALLEL
      const r = await typeText(id, { ...base, ref: params.ref, text: params.text, clear: params.clear,
        onPoint: async (x, y, clicking) => { await showCursorAt(id, x, y, clicking); } });
      if (r.ok) lastAction = `输入 ${r.typed.length} 字`;
      return withHiddenHint(r.ok ? await withGate(r, id) : r, visHint2);
    }
    case "close_tab": {
      await chrome.tabs.remove(id);
      if (tabId === id) tabId = null;
      return { ok: true, closedTabId: id };
    }
    case "press": {
      const visHint3 = await noteInputVisibility(id, { skip: !!params.background });  // ABH-PARALLEL
      const r = await pressKey(id, { ...params, key: params.key });
      return withHiddenHint(r.ok ? await withGate(r, id) : r, visHint3);
    }
    case "scroll": {
      const visHint4 = await noteInputVisibility(id, { skip: !!params.background });  // ABH-PARALLEL
      return withHiddenHint(await scroll(id, params), visHint4);
    }
    case "select": return selectOption(id, { ...base, ref: params.ref, value: params.value });
    case "wait_for": {
      const deadline = Date.now() + (params.timeoutMs || 10000);
      for (;;) {
        const r = await cdp.send(id, "Runtime.evaluate", {
          expression: `(() => { ${params.text ? `if(document.body?.innerText?.includes(${JSON.stringify(params.text)})) return true;` : ""} ${params.selector ? `if(document.querySelector(${JSON.stringify(params.selector)})) return true;` : ""} return false; })()`,
          returnByValue: true,
        });
        if (r.result?.value) return { ok: true, found: true };
        if (Date.now() > deadline) return { ok: false, error: "等待超时" };
        await sleep(300);
      }
    }
    case "pending_list": {
      // 查当前 pending（dailog/file_chooser/external_protocol 卡着的话 AI 能看到）
      const p = currentPending(id);
      return { ok: true, pending: p, pendingId: p?.id || null };
    }
    case "pending_resolve": {
      // Muse：恢复前先复探（dialog 看弹窗是否没了 / file_chooser 看 input 有没文件 / external 看用户确认）
      const p = currentPending(id);
      if (!p) return { ok: true, resolved: true, note: "当前没有 pending" };
      if (params.pendingId && params.pendingId !== p.id) {
        return { ok: false, error: `pendingId 不匹配（当前是 ${p.id}）`, pendingId: p.id };
      }
      let probe = {};
      if (p.type === "dialog") {
        const still = Boolean(currentDialog(id));
        probe = { dialogStillOpen: still };
      } else if (p.type === "file_chooser") {
        const r = await cdp.send(id, "Runtime.evaluate", {
          expression: `(() => { const els = Array.from(document.querySelectorAll('input[type=file]')); return els.some(e => e.files && e.files.length > 0); })()`,
          returnByValue: true,
        }).catch(() => null);
        probe = { ok: !r?.__cdpError, inputHasFiles: Boolean(r?.result?.value) };
        if (!probe.inputHasFiles && params.siteClearedInput && Array.isArray(params.uploadEvidence) && params.uploadEvidence.length) {
          probe.siteClearedInput = true;
          probe.evidence = params.uploadEvidence;
        }
      } else if (p.type === "external_protocol") {
        probe = { userConfirmed: Boolean(params.userConfirmed) };
      }
      const can = canResumeByProbe(p, probe);
      if (!can.ok) return { ok: false, error: can.reason, probe, pendingId: p.id, pendingType: p.type };
      // Muse 4：外部协议被批准 → 生成 60 秒一次性批准记录（绑定 pendingId/tabId/scheme），
      // 下一次同 scheme 的 click/goto 会被放行并消费掉它。
      let approval = null;
      if (p.type === "external_protocol" && params.userConfirmed) {
        approval = makeApproval({ pendingId: p.id, taskId: CUR_TASK_ID, tabId: id, scheme: p.context?.scheme || "" });
        pendingApprovals.set(id, approval);
      }
      const act = pendingActions.get(p.id);
      pendingActions.delete(p.id);
      clearPending(id, p, "resolved");
      return { ok: true, resolved: true, pendingId: p.id, probe, reason: can.reason,
        ...(approval ? { approval: { expiresAt: approval.expiresAt, scheme: approval.scheme },
          next: act?.kind === "goto" ? "再调 goto 相同 URL 即可（批准 60 秒内有效）" : "再调 click 同一个 ref 即可（批准 60 秒内有效）" } : {}) };
    }
    case "wait_event": {
      // Muse 第 5 项：等一个事件（新标签/下载/弹窗/登录/验证码/错误…），或立即返回队列里的。
      // params: { types?, sinceSeq?, predicate?, timeoutMs? }
      const sinceSeq = Number(params.sinceSeq) || 0;
      const types = params.types || [];
      const predicate = params.predicate || {};
      const deadline = Date.now() + Math.min(Number(params.timeoutMs) || 15000, 120000);
      const gap = eventBus.gapFor(sinceSeq);
      if (gap.length) {
        return { ok: false, event_gap: gap, nextSeq: eventBus.seq,
          error: "事件队列在你给的 sinceSeq 之后被挤掉了（历史不完整）；建议重新 snapshot 看现场再继续" };
      }
      for (;;) {
        const ev = findEvent(eventBus.events, { sinceSeq, types, predicate });
        if (ev) return { ok: true, event: ev, nextSeq: eventBus.seq };
        if (Date.now() > deadline) {
          return { ok: false, timedOut: true, nextSeq: eventBus.seq,
            error: "等待事件超时；可再 wait_event（nextSeq 续等），或 snapshot 看现场" };
        }
        await sleep(200);
      }
    }
    case "events": {
      // 查事件队列（给 AI 看最近发生了什么）
      const evs = eventBus.since(Number(params.sinceSeq) || 0, { tabId: params.allTabs ? null : id });
      const gap = eventBus.gapFor(Number(params.sinceSeq) || 0);
      return { ok: true, seq: eventBus.seq, count: evs.length, events: evs.slice(-50),
        ...(gap.length ? { event_gap: gap } : {}),
        ...(CUR_TASK_ID ? { taskId: CUR_TASK_ID, browserId: CUR_BROWSER_ID, epoch: EPOCH } : {}) };
    }
    case "console_network": return { ok: true, ...getLogs(id, params.clear) };
    case "page_text": return pageText(id, params);
    case "block": {
      // 屏蔽指定资源类别（如 images）或恢复（categories 传空）
      if (params.reset) resetBlockedCount(id);
      const r = await setBlocked(id, params.categories || [], params.mode || "url");
      if (r.ok) lastAction = r.blocked.length ? `屏蔽 ${r.blocked.join("/")}（${r.mode}）` : "已恢复全部资源";
      return { ...r, available: Object.keys(CATEGORIES) };
    }
    case "blocked_info": return {
      ok: true, blocked: blockedOf(id), mode: modeOf(id),
      blockedCount: blockedCount(id), available: Object.keys(CATEGORIES),
    };
    case "dialog": {
      const r = await handleDialog(id, params);
      // Muse：dialog 处理完 → 结算 pending（resolved / cancelled）
      const p = pendingByTab.get(id);
      if (p && p.type === "dialog") {
        clearPending(id, p, r.ok ? (params.accept === false ? "cancelled" : "resolved") : "resolved");
      }
      // Muse 3：弹窗没了后，把被中断的那次 mousePressed 补一个 mouseReleased（鼠标别卡在按下）
      if (r.ok && needsRelease(id)) {
        const pos = takeRelease(id);
        if (pos) {
          const rr = await cdp.send(id, "Input.dispatchMouseEvent", {
            type: "mouseReleased", x: pos.x, y: pos.y, button: pos.button || "left", clickCount: 1,
          }).catch(() => null);
          if (rr && !rr.__cdpError) clearRelease(id);
          return { ...r, releaseCompensated: Boolean(rr && !rr.__cdpError) };
        }
      }
      return r;
    }
    case "wait_ready": return waitReady(id, params);
    case "send_prompt": return sendPrompt(id, params);
    case "read_answer": return readAnswer(id, params);
    case "chat_state": return chatState(id, params);
    case "ai_chat": {
      // 目标标签必须真的是 provider 站点；找不到就新开，绝不退回活动标签
      // （曾把消息塞进已有 ChatGPT 会话、读回旧回答造成假成功）。
      let targetId = id;
      const cur = await chrome.tabs.get(id).catch(() => null);
      if (!isProviderUrl(params.provider, cur?.url || "")) {
        const all = await chrome.tabs.query({});
        const found = providerTab(params.provider, all);
        if (found?.id) {
          targetId = found.id;
        } else {
          const home = PROVIDER_HOME[String(params.provider || "gemini").toLowerCase()] || PROVIDER_HOME.gemini;
          const created = await chrome.tabs.create({ url: home });
          targetId = created.id;
          await sleep(2500);
        }
        const ensured = await ensureTab(targetId);
        if (ensured.error) return { ok: false, error: ensured.error };
        targetId = ensured.tabId;
      }
      const r = await aiChat(targetId, params);
      lastAction = r.ok ? `ai_chat 完成（${params.provider}）` : "ai_chat 失败";
      return { ...r, tabId: targetId };
    }
    case "evaluate": {
      // 带开关 + 域名白名单 + 危险 API 黑名单 + 结果截断
      const origin = String(params.origin || (id ? "" : ""));
      const r = await cdpEvaluate(id, { expression: params.expression, origin, contextId: params.contextId });
      return r;
    }
    case "upload": {
      // Muse 9：file_chooser pending 期间递交文件。校验 → setFileInputFiles → 复核 → 结算 pending。
      const p = currentPending(id);
      const v = validateUpload({ pending: p, pendingId: params.pendingId || "",
        files: params.files || [], accept: params.accept || "", multiple: Boolean(params.multiple),
        allowedDirs: params.allowedDirs || [], maxBytes: params.maxBytes });
      if (!v.ok) return v;   // 校验失败：不派发，pending 保留
      // 找 input 元素：先用调用方给的 backendNodeId；没有就 DOM 查（querySelector → describeNode → backendNodeId）
      let backendNodeId = Number(params.backendNodeId) || 0;
      if (!backendNodeId) {
        const doc = await cdp.send(id, "DOM.getDocument", { depth: 1 }).catch(() => null);
        const rootId = doc?.root?.nodeId;
        if (!rootId) return { ok: false, errorCode: "cdp_error", retryable: true, error: "拿不到 DOM 根节点", nextAction: "先 snapshot 看页面" };
        const q = await cdp.send(id, "DOM.querySelector", { nodeId: rootId, selector: "input[type=file]" }).catch(() => null);
        const nodeId = q?.nodeId;
        if (!nodeId) return { ok: false, errorCode: "not_found", retryable: true, error: "页面里找不到 file input", nextAction: "先 snapshot 看页面" };
        const desc = await cdp.send(id, "DOM.describeNode", { nodeId }).catch(() => null);
        backendNodeId = Number(desc?.node?.backendNodeId) || 0;
        if (!backendNodeId) return { ok: false, errorCode: "cdp_error", retryable: true, error: "拿不到 file input 的 backendNodeId", nextAction: "先 snapshot 看页面" };
      }
      // Muse 14：设置文件前拍基线（expect 的比较基准 + 总计时从派发前起算）
      const before = await fingerprint(id);
      const t0 = Date.now();
      const waitMs = Math.min(Math.max(Number(params.waitMs) || 5000, 0), 30000);
      const r2 = await setFileInputFiles(id, { backendNodeId, files: v.files });
      if (!r2.ok) return { ok: false, errorCode: "cdp_error", retryable: true, error: r2.error, nextAction: "先 snapshot 看页面" };
      // 先复核 input 本身（数量 / 名称 / 大小）
      const chk = await cdp.send(id, "Runtime.evaluate", {
        expression: `(() => { const el = document.querySelector('input[type=file]'); if (!el || !el.files) return null;
          return JSON.stringify(Array.from(el.files).map(f => ({ name: f.name, size: f.size }))); })()`,
        returnByValue: true,
      }).catch(() => null);
      let gotFiles = null;
      try { gotFiles = JSON.parse(chk?.result?.value || "null"); } catch {}
      const wantFiles = v.meta.map((m) => ({ name: m.name, size: m.size }));
      const inputOk = Array.isArray(gotFiles) && gotFiles.length === wantFiles.length
        && gotFiles.every((g, i) => g.name === wantFiles[i].name
          && (wantFiles[i].size == null || Number(g.size) === Number(wantFiles[i].size)));
      const expect = params.expect && typeof params.expect === "object" ? params.expect : null;
      const hasExpect = Boolean(expect && Object.keys(expect).length > 0);
      if (!inputOk) {
        // DeepSeek/ChatGPT 等：setFileInputFiles 后立刻清空 input 并转成预览卡片 → input 空但文件已上传。
        // 探测页面是否出现文件名证据（img alt/src、文本、title/aria-label），避免误判 + pending 卡死。
        let evidence = await probeUploadEvidence(id, v.meta.map((m) => m.name));
        if (!evidence.length) {
          // 给 UI 一点渲染时间再探一次（首次探得太早）
          await new Promise((res) => setTimeout(res, 350));
          evidence = await probeUploadEvidence(id, v.meta.map((m) => m.name));
        }
        if (evidence.length) {
          clearPending(id, p, "applied_unverified");
          return { ok: true, uploadApplied: true, inputClearedBySite: true, evidence,
            uploaded: publicFileMeta(v.meta), count: v.files.length, pendingResolved: true,
            errorCode: undefined,
            error: undefined,
            nextAction: undefined,
            note: "站点上传后清空了 file input 并生成预览；已用页面预览证据确认上传成功（未重试，避免重复上传）" };
        }
        const sr = settleUploadResult({ inputOk: false });
        return { ok: false, errorCode: sr.errorCode, retryable: sr.retryable, error: sr.nextAction,
          nextAction: sr.nextAction, files: publicFileMeta(v.meta), input: gotFiles };
      }
      // 再轮询 expect（复用 pollAfterAction，共用同一预算）
      let expectResult = null; let waited = null;
      if (hasExpect) {
        const remain = Math.max(waitMs - (Date.now() - t0), 50);
        waited = await pollAfterAction(id, { before, expect, waitMs: remain,
          check: async () => {
            if (!expect.selector) return null;
            try {
              const q = await cdp.send(id, "Runtime.evaluate", {
                expression: `Boolean(document.querySelector(${JSON.stringify(String(expect.selector))}))`,
                returnByValue: true,
              });
              return q.result?.value ? [String(expect.selector)] : [];
            } catch { return []; }
          } });
        expectResult = waited.expectResult;
      }
      const sr = settleUploadResult({ inputOk: true, hasExpect, expectOk: Boolean(expectResult && expectResult.ok), timedOut: Boolean(waited && waited.timedOut) });
      if (sr.status === "resolved") {
        clearPending(id, p, "resolved");
        return { ok: true, uploaded: publicFileMeta(v.meta), count: v.files.length, pendingResolved: true,
          ...(expectResult ? { expect: expectResult } : {}),
          ...(waited ? { wait: { timedOut: waited.timedOut, elapsedMs: Date.now() - t0 } } : {}) };
      }
      // applied_unverified：文件已应用但没验证到预期 → 结算为 applied_unverified（不再挡住），但禁止自动重传
      clearPending(id, p, "applied_unverified");
      return { ok: false, uploadApplied: true, expectPassed: false, errorCode: sr.errorCode,
        retryable: false, error: sr.nextAction, nextAction: sr.nextAction,
        uploaded: publicFileMeta(v.meta), count: v.files.length,
        ...(expectResult ? { expect: expectResult } : {}),
        ...(waited ? { wait: { timedOut: waited.timedOut, elapsedMs: Date.now() - t0 } } : {}) };
    }
    case "set_file": return setFileInputFiles(id, { backendNodeId: params.backendNodeId, files: params.files });
    case "downloads": {
      // Grok 评审：默认不把完整文件路径给 AI，只给文件名/大小/状态；要完整路径传 fullPath:true 或给 allowedDirs
      return { ok: true, downloads: publicDownloads(getDownloads(), { fullPath: Boolean(params.fullPath), allowedDirs: params.allowedDirs || [] }) };
    }
    case "cancel_download": return cancelDownload(params.guid);
    case "evaluate_config": return { ok: true, ...evaluateConfig() };
    default: return { ok: false, error: `未知命令 ${action}` };
  }
  })();
  // 动作中途被 detach → 标记 debugger_detached（不重放）
  const withEpochCheck = (res) => {
    if (res && res.__cdpError && /not attached|detached|Session closed/i.test(String(res.__cdpError))) {
      return { ok: false, errorCode: "debugger_detached", retryable: true, cdpError: res.__cdpError,
        error: "调试器在动作途中被断开了（用户点了取消 / SW 被回收）", nextAction: "重新 attach 后再试（snapshot 看现场）" };
    }
    if (res && res.ok === false && res.errorCode === "cdp_error" && cdp.attachmentEpoch(id) !== epochBefore) {
      return { ...res, errorCode: "debugger_detached", retryable: true,
        note: "动作途中 debugger 被 detach 了（epoch 变了）" };
    }
    return res;
  };
  // 只有会派发 Input / 改页面的动作才需要 gate race
  if (!gateP) return withEpochCheck(await runAction);
  // 动作失败不该变成未处理的 rejection
  runAction.catch(() => {});
  try {
    const winner = await Promise.race([runAction, gateP]);
    if (winner && winner.gate) {
      const g = winner.gate;
      // gate 中断：动作的 mousePressed 可能已经发出去 → 标「等补一次 mouseReleased」
      try { markNeedsRelease(id); } catch {}
      return { ok: false, errorCode: "user_action_required", pendingId: g.id, pendingType: g.type,
        error: `动作进行中弹出了 ${g.type}（pendingId=${g.id}），动作已中止，没等到 8s 超时`,
        nextAction: g.type === "dialog" ? "调用 dialog 工具 accept/dismiss 处理弹窗，然后 snapshot 复核"
          : "用 upload 提交文件，或让用户处理" };
    }
    return withEpochCheck(winner);
  } finally { cancelWaiter(); }
  } finally {
    if (actionLockId) {
      try { releaseLock(id, owner, connection, actionLockId); } catch {}
    }
  }
}


// —— 紧急暂停（2026-12-22 Ha：显眼悬浮按钮+快捷键，暂停归Ha，恢复只能Ha）——
const PAUSE_SCRIPT = `(() => {
  if (window.__abhPauseBtn && document.contains(window.__abhPauseBtn)) { window.__abhSetPaused && window.__abhSetPaused(window.__abhPaused); return "exists"; }
  window.__abhPaused = false;
  const btn = document.createElement("button");
  btn.id = "__abh_pause_btn";
  btn.textContent = "⏸ 暂停接管";
  btn.title = "紧急暂停：点我或按 Alt+Shift+P / F9，控制权归你";
  btn.style.cssText = "position:fixed;right:14px;bottom:132px;z-index:2147483647;" +
    "background:#d93025;color:#fff;border:3px solid #fff;border-radius:14px;" +
    "padding:6px 12px;font-size:13px;font-weight:700;cursor:pointer;" +
    "box-shadow:0 4px 18px rgba(0,0,0,.45);font-family:sans-serif";
  const banner = document.createElement("div");
  banner.id = "__abh_pause_banner";
  banner.textContent = "已暂停 — 现在归你操作（滑块验证等），弄完点这里或右侧恢复";
  banner.style.cssText = "position:fixed;left:50%;top:64px;transform:translateX(-50%);" +
    "z-index:2147483647;background:#188038;color:#fff;border-radius:12px;" +
    "padding:12px 20px;font-size:18px;font-weight:700;display:none;" +
    "box-shadow:0 4px 18px rgba(0,0,0,.4);font-family:sans-serif";
  window.__abhSetPaused = (v) => {
    window.__abhPaused = !!v;
    btn.textContent = v ? "▶ 恢复控制" : "⏸ 暂停接管";
    btn.style.background = v ? "#188038" : "#d93025";
    if (v) { btn.style.display = "block"; hideBtn.style.display = "block"; }
    banner.style.display = v ? "block" : "none";
    if (v) { clearTimeout(window.__abhBannerTimer);
      window.__abhBannerTimer = setTimeout(() => { banner.style.display = "none"; }, 1000); }
  };
  btn.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation();
    if (window.__abhPauseToggle) window.__abhPauseToggle(window.__abhPaused ? "resume" : "pause"); }, true);
  document.addEventListener("keydown", (e) => {
    if (e.key === "F9" || (e.altKey && e.shiftKey && (e.key === "P" || e.key === "p"))) {
      e.preventDefault(); e.stopPropagation();
      if (window.__abhPauseToggle) window.__abhPauseToggle(window.__abhPaused ? "resume" : "pause");
    }
  }, true);
  const hideBtn = document.createElement("button");
  hideBtn.textContent = "×"; hideBtn.title = "隐藏暂停按钮（Alt+Shift+P/F9 仍可用）";
  hideBtn.style.cssText = "position:fixed;right:14px;bottom:170px;z-index:2147483647;" +
    "background:rgba(0,0,0,.45);color:#fff;border:none;border-radius:50%;" +
    "width:20px;height:20px;font-size:13px;line-height:1;cursor:pointer;padding:0";
  hideBtn.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation();
    btn.style.display = "none"; hideBtn.style.display = "none"; }, true);
  banner.addEventListener("click", () => {
    if (window.__abhPauseToggle) window.__abhPauseToggle("resume"); });
  banner.style.cursor = "pointer";
  (document.body || document.documentElement).appendChild(btn);
  (document.body || document.documentElement).appendChild(hideBtn);
  (document.body || document.documentElement).appendChild(banner);
  window.__abhPauseBtn = btn;
  return "injected";
})()`;
async function injectPauseButton(id) {
  if (!id || !cdp.isAttached(id)) return false;
  try {
    await cdp.send(id, "Runtime.addBinding", { name: "__abhPauseToggle" });
    await cdp.send(id, "Page.addScriptToEvaluateOnNewDocument", { source: PAUSE_SCRIPT });
    const r = await cdp.send(id, "Runtime.evaluate", { expression: PAUSE_SCRIPT, returnByValue: true });
    await cdp.send(id, "Runtime.evaluate", {
      expression: `window.__abhSetPaused && window.__abhSetPaused(${paused})`, returnByValue: true });
    return !r.__cdpError;
  } catch { return false; }
}
async function setPausedAll(v, source) {
  await savePaused(v);
  lastAction = v ? `紧急暂停（${source}），归Ha操作` : `恢复控制（${source}）`;
  pushEvent(v ? "paused" : "resumed", tabId, { source });
  for (const id of cdp.attachedTabs()) {
    try { forceUnlock(id, { by: "pause", reason: source }); } catch {}
    if (v) hideCursor(id).catch(() => {});
    cdp.send(id, "Runtime.evaluate", {
      expression: `window.__abhSetPaused && window.__abhSetPaused(${v})`, returnByValue: true }).catch(() => {});
  }
  log(v ? "紧急暂停，归Ha" : "恢复控制", source);
  return { ok: true, paused: v, source };
}

// 右键菜单（2026-12-22 Ha）：显示/隐藏控制按钮 + 切换 AI控制/我控制
try {
  const setupMenus = () => {
    chrome.contextMenus.removeAll(() => {
      chrome.contextMenus.create({ id: "abh-toggle-pause", title: "切换控制（AI控制 ⇄ 我控制）", contexts: ["all"] });
      chrome.contextMenus.create({ id: "abh-showhide-btn", title: "显示/隐藏暂停按钮", contexts: ["all"] });
    });
  };
  chrome.runtime.onInstalled.addListener(setupMenus);
  setupMenus();
  chrome.contextMenus.onClicked.addListener(async (info, tab) => {
    if (info.menuItemId === "abh-toggle-pause") {
      await setPausedAll(!paused, "context-menu");
    } else if (info.menuItemId === "abh-showhide-btn" && tab?.id) {
      if (!cdp.isAttached(tab.id)) { try { await cdp.attach(tab.id); } catch {} }
      await injectPauseButton(tab.id);
      await cdp.send(tab.id, "Runtime.evaluate", { returnByValue: true, expression:
        `(()=>{const b=document.getElementById("__abh_pause_btn");if(!b)return "none";
          const hide=b.style.display!=="none"; b.style.display=hide?"none":"block";
          return hide?"hidden":"shown";})()` }).catch(() => {});
    }
  });
} catch {}
try {
  chrome.commands?.onCommand?.addListener((cmd) => {
    if (cmd === "toggle-pause") setPausedAll(!paused, "shortcut").catch(() => {});
  });
} catch {}

// 连接小桥：收到命令 -> 分发 -> 回结果。
// Ha 2026-12-22 纠正：停=只停当前任务，不锁死后续；新任务进来自动恢复能做。
const READ_ONLY = new Set(["pause_status", "pause", "resume"]);

let connectLoopRunning = false;
function ensureConnectLoop() {
  if (connectLoopRunning) return;
  connectLoopRunning = true;
  connectLoop(onWs, (s) => { status = { ...status, ...s }; })
    .catch((e) => { log("连接循环异常", e?.message || e); })
    .finally(() => { connectLoopRunning = false; });
}

async function onWs(ws, conn = {}) {
  currentWs = ws;
  CUR_BROWSER_ID = `port-${conn.port || 17601}`;
  await new Promise((resolve) => {
    ws.onmessage = async (ev) => {
      try {
        let msg;
        try { msg = JSON.parse(ev.data); } catch { return; }
        if (msg.type === "browsers") { status = { ...status, browsers: msg.browsers || [] }; return; }
        // 小桥保活心跳：收到 ping 立即回 pong（Chrome 116+ 收到 WS 消息会重置
        // MV3 service worker 的空闲计时器，所以这一来一回就是保活）
        if (msg.type === "ping") { try { ws.send(JSON.stringify({ type: "pong" })); } catch {} return; }
        if (msg.type !== "command") return;
        if (msg.params && typeof msg.params.taskId === "string" && msg.params.taskId) CUR_TASK_ID = msg.params.taskId;
        let result;
        if (paused && !READ_ONLY.has(msg.action)) {
          // 新任务自动恢复：暂停只停当时那一下，不锁后续任务
          await setPausedAll(false, "auto-resume-new-task");
        }
        {
          try { result = await handle(msg.action, msg.params || {}); }
          catch (e) { result = { ok: false, error: e.message || String(e) }; }
        }
        // 连接可能已经在处理命令期间断开：发之前先看状态，不要抛错
        if (ws.readyState !== 1) return;
        // Muse：每个动作的响应带 eventSeq —— AI 拿它当 wait_event 的 sinceSeq，不漏事件
        const out = (result && typeof result === "object" && !("eventSeq" in result))
          ? { ...result, eventSeq: eventBus.seq } : result;
        try { ws.send(JSON.stringify({ type: "result", id: msg.id, ...out })); } catch {}
        // 回完结果再亮光标（不阻塞 command 的返回时间）
        if (tabId && !paused) { try { await showCursorAt(tabId); } catch {} }
      } catch (e) {
        // 任何未预料的错误都不让它冒到顶（避免报错刷屏）
      }
    };
    ws.onclose = () => resolve();
    ws.onerror = () => resolve();
    // 刚连上就把光标显示出来（已连接 = AI 可操控）
    if (tabId) showCursorAt(tabId).catch(() => {});
  });
  currentWs = null;
  // 断开连接：把光标拿掉
  if (tabId) hideCursor(tabId).catch(() => {});
}

// 启动连接循环
ensureConnectLoop();

// popup 问答
chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg?.type === "status") {
    sendResponse({
      connected: status.connected, port: status.port, browserName: status.browserName,
      browsers: status.browsers || [],
      conflict: false, tabId, tabTitle, paused, lastAction, tzLang,
    });
    return;
  }
  if (msg?.type === "setTzLang") { applyTzLang(msg.tzLang).then((r) => sendResponse({ ok: true, tzLang: r })); return true; }
  if (msg?.type === "setName") { saveName(msg.name).then(() => sendResponse({ ok: true })); return true; }
  if (msg?.type === "setPort") { savePort(msg.port).then((r) => sendResponse(r)); return true; }
  if (msg?.type === "togglePause") {
    const next = !paused;
    setPausedAll(next, "popup").then(() => sendResponse({ ok: true, paused: next }))
      .catch(() => sendResponse({ ok: true, paused: next }));
    return true;
  }
  return false;
});

log("已启动");

// MV3 的 service worker 空闲 30s 会被 Chrome 杀掉。杀后没人唤醒就永远不再连小桥。
// 用 alarms 定时唤醒（Muse 建议 30s 一次，比 1 分钟更快恢复；Chrome 120+ 允许 sub-minute 周期），
// 醒来就把连小桥的循环拉起来。Chrome 不支持 sub-minute 时会报错退回 1 分钟。
const WAKE_ALARM = "abh-wake";
const WAKE_PERIOD_MIN = 0.5;

function ensureWakeAlarm() {
  try {
    chrome.alarms.create(WAKE_ALARM, { periodInMinutes: WAKE_PERIOD_MIN });
  } catch {
    try { chrome.alarms.create(WAKE_ALARM, { periodInMinutes: 1 }); } catch {}
  }
}
ensureWakeAlarm();

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm?.name !== WAKE_ALARM) return;
  // 醒后确保连接循环在跑（connectLoop 内部自己有重试，重复调用无害）
  ensureConnectLoop();
  // SW 被杀后 debugger 会话也断了：把上次 attach 过的 tab 重新挂上
  cdp.restoreAttached().catch(() => {});
});

chrome.runtime.onInstalled?.addListener(() => { ensureWakeAlarm(); });
chrome.runtime.onStartup?.addListener(() => { ensureConnectLoop(); cdp.restoreAttached().catch(() => {}); applyTzToAllTabs(); });
// 刚启动（SW 被唤醒）也补一次恢复
cdp.restoreAttached().catch(() => {});
applyTzToAllTabs();


// —— offscreen 保活（对标 chrome-bridge 的 20s SW 常驻心跳 / nekoro 的 content_scripts 心跳）——
// offscreen 文档活在隐藏页里（定时器不会被回收），每 15s 给 SW 发一条消息把它戳醒 →
// SW 不被空闲回收 → WebSocket 连接不断、debugger 会话不失效、不用等 alarms 30s。
const OFFSCREEN_URL = "src/offscreen.html";
async function ensureOffscreenKeepalive() {
  try {
    if (!chrome.offscreen) return { ok: false, error: "no chrome.offscreen" };
    const has = chrome.offscreen.hasDocument ? await chrome.offscreen.hasDocument() : false;
    if (has) return { ok: true, already: true };
    await chrome.offscreen.createDocument({
      url: OFFSCREEN_URL,
      reasons: ["WORKERS"],   // 合法理由；我们只用它跑定时器
      justification: "保持 service worker 存活，避免 WebSocket 连接被 Chrome 回收断开",
    });
    return { ok: true, created: true };
  } catch (e) { return { ok: false, error: e?.message || String(e) }; }
}
// 收到 offscreen 的 keepalive 消息：回一下（让这条消息算一次 SW 活动）
chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg?.type === "abh-keepalive") { sendResponse({ ok: true, t: Date.now() }); return; }
  return false;
});
chrome.runtime.onStartup?.addListener(() => { ensureOffscreenKeepalive().catch(() => {}); });
chrome.runtime.onInstalled?.addListener(() => { ensureOffscreenKeepalive().catch(() => {}); });
ensureOffscreenKeepalive().catch(() => {});
