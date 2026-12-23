// CDP 会话管理：attach/detach/send/事件订阅/导航后重挂。
// 每个 tabId 一个会话；命令串行化，避免竞态。
// MV3 的 SW 会被杀 → debugger 会话会静默断开，所以：
//   ① 所有 send 带超时（默认 8s）
//   ② 碰到「未附加 / 会话断开」错误 → 自动 re-attach 并重试一次
//   ③ tabId 列表存 storage.session，SW 被唤醒时能把已知会话重新挂上
const sessions = new Map(); // tabId -> { listeners, queue, children: Map<sessionId,{targetId,type,url}>, epoch }
const ATTACHED_KEY = "abh_attached_tabs";
// ChatGPT 评审 #4：attachment epoch —— 每次 attach/detach 递增。
// 动作用开始时的 epoch 与执行/出错时的 epoch 比对，能分辨「动作途中被 detach 了」。
let epochSeq = 0;
export function attachmentEpoch(tabId) { return sessions.get(tabId)?.epoch ?? 0; }
const SEND_TIMEOUT_MS = 8000;
export async function applyBrowserTimezone(tabId) {
  try {
    const got = await chrome.storage.local.get("tzLang");
    const cfg = got.tzLang || {};
    const timezoneId = cfg.enabled === false ? "" : (cfg.timezone || "America/Los_Angeles");
    await send(tabId, "Emulation.setTimezoneOverride", { timezoneId }); return true;
  } catch { return false; }
}

const lastErr = () => {
  const e = chrome.runtime.lastError;
  return e?.message || null;
};

// 记住哪些 tab 是我们 attach 的（SW 重启后能据此 re-attach）
async function rememberAttached() {
  try {
    if (chrome.storage?.session?.set) {
      await chrome.storage.session.set({ [ATTACHED_KEY]: [...sessions.keys()] });
    }
  } catch {}
}

/** SW 被唤醒时调：把上次 attach 过的 tab 重新挂上（能挂上就挂）。 */
export async function restoreAttached() {
  try {
    const got = await chrome.storage?.session?.get?.(ATTACHED_KEY);
    const list = got?.[ATTACHED_KEY];
    if (!Array.isArray(list)) return [];
    const ok = [];
    for (const tabId of list) {
      if (!sessions.has(tabId) && await attach(tabId)) ok.push(tabId);
    }
    return ok;
  } catch { return []; }
}

export function onDebuggerEvent(listener) {
  if (!chrome.debugger.onEvent.hasListener(listener)) chrome.debugger.onEvent.addListener(listener);
}

export async function attach(tabId) {
  if (sessions.has(tabId)) { await applyBrowserTimezone(tabId); return true; }
  await new Promise((resolve) => {
    chrome.debugger.attach({ tabId }, "1.3", () => resolve());
  });
  if (lastErr()) return false;
  sessions.set(tabId, { listeners: new Set(), queue: Promise.resolve(), children: new Map(), epoch: ++epochSeq });
  rememberAttached();
  await applyBrowserTimezone(tabId);
  // 跨 origin iframe（OOPIF）是独立 target：flat 模式自动附加，之后用 sessionId 路由。
  // 失败不挡主会话（旧 Chrome / 无子 frame 时静默），同进程 iframe 仍走主会话 frameId。
  try {
    await send(tabId, "Target.setAutoAttach",
      { autoAttach: true, waitForDebuggerOnStart: false, flatten: true });
  } catch {}
  return true;
}

export async function detach(tabId) {
  if (!sessions.has(tabId)) return;
  await new Promise((resolve) => chrome.debugger.detach({ tabId }, () => resolve()));
  lastErr();
  sessions.delete(tabId);
  epochSeq += 1;   // 让被 detach 的 tab 的 epoch 也「动」一下（对不上即视为 stale）
  rememberAttached();
}

export function isAttached(tabId) { return sessions.has(tabId); }

/** ChatGPT/Grok 评审 #2：内存里的 session 可能和真实 debugger 状态不一致（SW 被杀 / 用户点“取消”）。
 *  用 chrome.debugger.getTargets() 核一遍；发现实际没连着就把内存里的 stale 会话清掉（返回 false）。 */
export async function verifyAttached(tabId) {
  if (!sessions.has(tabId)) return false;
  try {
    const targets = await new Promise((resolve) => {
      chrome.debugger.getTargets((list) => resolve(Array.isArray(list) ? list : []));
    });
    const t = targets.find((x) => x.tabId === tabId);
    if (t && t.attached) return true;
    // 实际没连着 → 清掉内存里的 stale 会话（下次用会重新 attach）
    sessions.delete(tabId);
    rememberAttached();
    return false;
  } catch { return sessions.has(tabId); }
}
export function attachedTabs() { return [...sessions.keys()]; }

// 看一个错误是不是「没 attach / 会话断了」这类可自愈的错误
function isDetachLike(err) {
  return /not attached|no tab with given id|detached|Session closed|Target closed/i.test(String(err || ""));
}

// ChatGPT 指出：超时后自动重发非幂等命令会重复执行（重复点击/重复提交）。
// 只有读类/幂等命令允许自动重试；写类命令超时就报 uncertain，交上层处理。
const IDEMPOTENT = /^(Accessibility\.|DOM\.(get|describe|query)|Runtime\.(evaluate|getProperties)|Page\.(get|captureScreenshot)|Network\.get|Performance\.get|Browser\.get)/;
function canRetry(method) { return IDEMPOTENT.test(String(method || "")); }

// 命令串行化：同一 tab 的 CDP 调用排队，避免 snapshot 和 click 交叉。
// 带超时；只有幂等命令在掉线时自动 re-attach 重试一次。
export function send(tabId, method, params = {}, { timeoutMs = SEND_TIMEOUT_MS, sessionId = null } = {}) {
  const target = sessionId ? { tabId, sessionId } : { tabId };
  const s = sessions.get(tabId);
  if (!s) return Promise.reject(new Error(`标签 ${tabId} 未附加调试`));
  const retryOK = canRetry(method);
  // 弹窗/拦截处理必须直通：它们要解开正卡在队列里的 evaluate/fetch，排队就死锁
  const bypass = /^(Page\.handleJavaScriptDialog|Fetch\.(fulfillRequest|failRequest|continueRequest))$/.test(method);
  const job = (bypass ? Promise.resolve() : s.queue).then(() => new Promise((resolve) => {
    let done = false;
    const timer = setTimeout(() => {
      if (done) return;
      done = true;
      // 超时：标记结果不确定，绝不自动重发非幂等操作
      resolve({
        __cdpError: `CDP 命令超时（${timeoutMs}ms）：${method}`,
        uncertain: !retryOK,
        timedOut: true,
      });
    }, timeoutMs);
    chrome.debugger.sendCommand(target, method, params, (result) => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      const err = lastErr();
      resolve(err ? { __cdpError: err } : (result ?? {}));
    });
  }));
  if (!bypass) s.queue = job.catch(() => {});
  // 掉线（未附加）→ 只对幂等命令自动 re-attach 再试一次
  return job.then(async (r) => {
    if (r && r.__cdpError && !r.timedOut && retryOK && isDetachLike(r.__cdpError)) {
      try {
        if (await attach(tabId)) {
          return await new Promise((resolve) => {
            chrome.debugger.sendCommand(target, method, params, (result) => {
              const err = lastErr();
              resolve(err ? { __cdpError: err } : (result ?? {}));
            });
          });
        }
      } catch {}
    }
    return r;
  });
}

export function subscribe(tabId, listener) {
  const s = sessions.get(tabId);
  if (!s) return () => {};
  s.listeners.add(listener);
  return () => s.listeners.delete(listener);
}

export function childSessions(tabId) {
  const s = sessions.get(tabId);
  return s ? [...s.children.entries()].map(([sessionId, v]) => ({ sessionId, ...v })) : [];
}

/** 按 frameId（OOPIF 的 targetId 通常等于 frameId）或唯一 URL 找子会话。 */
export function sessionForFrame(tabId, frameId, url = "") {
  const kids = childSessions(tabId);
  const byId = kids.find((k) => k.targetId === frameId);
  if (byId) return byId.sessionId;
  if (url) {
    const byUrl = kids.filter((k) => k.url === url);
    if (byUrl.length === 1) return byUrl[0].sessionId;
  }
  return null;
}

function isForeignExtensionUrl(url) {
  const u = String(url || "");
  if (!u.startsWith("chrome-extension://")) return false;
  try { return !u.startsWith(`chrome-extension://${chrome.runtime.id}/`); } catch { return true; }
}

async function onChildAttached(tabId, params) {
  const s = sessions.get(tabId);
  const info = params?.targetInfo || {};
  const sessionId = params?.sessionId;
  if (!s || !sessionId) return;
  if (info.type !== "iframe" || isForeignExtensionUrl(info.url)) {
    // 不接管别人的扩展 frame / worker：立刻 detach，避免锁死整个 tab 的调试会话
    try { await send(tabId, "Target.detachFromTarget", { sessionId }); } catch {}
    return;
  }
  s.children.set(sessionId, { targetId: info.targetId || "", type: info.type, url: info.url || "" });
  // 子会话里启用快照/动作要用的域，并继续自动附加嵌套 OOPIF
  for (const m of ["Page.enable", "Runtime.enable", "DOM.enable", "Accessibility.enable"]) {
    try { await send(tabId, m, {}, { sessionId }); } catch {}
  }
  try {
    await send(tabId, "Target.setAutoAttach",
      { autoAttach: true, waitForDebuggerOnStart: false, flatten: true }, { sessionId });
  } catch {}
}

// 由 background 统一转发 chrome.debugger.onEvent 到对应会话的订阅者
export function dispatchEvent(source, method, params) {
  const tabId = source?.tabId;
  const s = sessions.get(tabId);
  // chrome.debugger.onDetach（用户点了“取消”、Chrome 回收、扩展重载…）→ 把内存会话删掉，
  // 否则 isAttached 仍为 true，后续命令全报 "Debugger is not attached to the tab"（实测）。
  if (method === "___detached") {
    if (s) {
      for (const l of s.listeners) { try { l(method, params, tabId, null); } catch {} }
      sessions.delete(tabId);
      rememberAttached();
    }
    return;
  }
  if (!s) return;
  if (method === "Target.attachedToTarget") onChildAttached(tabId, params).catch(() => {});
  if (method === "Target.detachedFromTarget" && params?.sessionId) s.children.delete(params.sessionId);
  for (const l of s.listeners) {
    try { l(method, params, tabId, source?.sessionId || null); } catch {}
  }
}

// 页面导航后 CDP 会话仍有效，但某些域要重新启用；由 actions 层按需调用。
export async function detachAll() {
  for (const tabId of attachedTabs()) await detach(tabId);
}

// 仅供单测（生产代码不要用）
export const __test = { sessions };
