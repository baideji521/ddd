// 事件层：控制台日志 / 网络请求 / JS 弹窗缓冲（按 tabId 隔离，上限 500 条）。
import { send, subscribe } from "./client.js";
import { isBlockedType, bumpBlockedCount } from "./blocking.js";
import { watchDownloads } from "./files.js";

const CAP = 500;
const buffers = new Map(); // tabId -> { console:[], network:[] }
const dialogs = new Map(); // tabId -> 当前弹窗
const dialogAuto = new Map(); // tabId -> "accept"|"dismiss"|null（debug 弹窗自动处理）
const intercepts = new Map(); // tabId -> 网络拦截规则（debug）
export function isCaptured(tabId) { return captured.has(tabId); }
export function setDialogAuto(tabId, v) { if (v) dialogAuto.set(tabId, v); else dialogAuto.delete(tabId); }
export function dialogAutoOf(tabId) { return dialogAuto.get(tabId) || null; }
export function setIntercept(tabId, rule) { if (rule) intercepts.set(tabId, rule); else intercepts.delete(tabId); }
export function interceptOf(tabId) { const r = intercepts.get(tabId); return r ? { ...r, body: String(r.body||"").slice(0,80) } : null; }

function buf(tabId) {
  if (!buffers.has(tabId)) {
    buffers.set(tabId, {
      console: [], network: [], bytes: 0, bytesByType: {},
      blockedIds: new Set(), blockedBytes: 0, blockedBytesByType: {},
    });
  }
  return buffers.get(tabId);
}
function push(arr, item) { arr.push(item); if (arr.length > CAP) arr.shift(); }

// 新建一个数据缓冲（所有计数字段都在这里，避免漏初始值）
function freshBuf() {
  return {
    console: [], network: [], bytes: 0, bytesByType: {},
    blockedIds: new Set(), blockedBytes: 0, blockedBytesByType: {},
  };
}

// 在 attach 后调用：启用域并挂 CDP 事件监听（事件由 background 统一 dispatch 进来）
const captured = new Set();
export async function beginCapture(tabId) {
  if (captured.has(tabId)) return;
  captured.add(tabId);
  watchDownloads(tabId);
  if (!buffers.has(tabId)) buffers.set(tabId, freshBuf());
  subscribe(tabId, (method, params) => {
    if (method === "___detached") { captured.delete(tabId); return; }
    const b = buf(tabId);
    if (method === "Runtime.consoleAPICalled") {
      push(b.console, {
        level: params.type, text: (params.args || []).map((a) => a.value ?? a.description ?? a.type).join(" "),
        ts: Date.now(),
      });
    } else if (method === "Runtime.exceptionThrown") {
      const d = params.exceptionDetails || {};
      push(b.console, { level: "exception",
        text: String(d.exception?.description || d.text || "exception").slice(0, 500), ts: Date.now() });
    } else if (method === "Log.entryAdded") {
      push(b.console, { level: params.entry?.level, text: params.entry?.text, ts: Date.now() });
    } else if (method === "Network.requestWillBeSent") {
      // 被 Fetch 拦掉的请求仍会发 requestWillBeSent；这里先标上 networkId，
      // 统计时再判是不是被拦的（两个事件先后顺序不固定）
      push(b.network, {
        kind: "req", url: params.request?.url, method: params.request?.method,
        type: params.type || "Other", networkId: params.requestId || "",
        blocked: b.blockedIds.has(params.requestId), ts: Date.now(),
      });
    } else if (method === "Network.responseReceived") {
      push(b.network, {
        kind: "res", url: params.response?.url, status: params.response?.status,
        type: params.type || "Other", ts: Date.now(),
      });
    } else if (method === "Network.loadingFailed") {
      push(b.network, {
        kind: "fail", error: params.errorText, type: params.type || "Other",
        blocked: params.errorText === "net::ERR_BLOCKED_BY_CLIENT", ts: Date.now(),
      });
    } else if (method === "Network.loadingFinished") {
      // 真实落地的字节数：判断「屏蔽到底省没省流量」的硬指标
      if (b.blockedIds.has(params.requestId)) return;   // 被拦的不算
      const size = Number(params.encodedDataLength) || 0;
      b.bytes += size;
      const t = params.type || "Other";
      b.bytesByType[t] = (b.bytesByType[t] || 0) + size;
    } else if (method === "Page.javascriptDialogOpening") {
      dialogs.set(tabId, params);
    } else if (method === "Page.javascriptDialogClosed") {
      dialogs.delete(tabId);
    } else if (method === "Fetch.requestPaused") {
      // 屏蔽用的 Fetch 拦截：每次 attach 都在这里重新挂，不会因重连丢监听
      const rule = intercepts.get(tabId);
      if (rule && (!rule.urlIncludes || String(params.request?.url || "").includes(rule.urlIncludes))) {
        rule.hits = (rule.hits || 0) + 1; rule.lastUrl = String(params.request?.url || "").slice(0, 200);
        if (rule.action === "fulfill") {
          const body = btoa(unescape(encodeURIComponent(String(rule.body ?? ""))));
          send(tabId, "Fetch.fulfillRequest", { requestId: params.requestId,
            responseCode: rule.status || 200,
            responseHeaders: [{ name: "Content-Type", value: rule.contentType || "text/plain" },
                              { name: "X-ABH-Intercept", value: "1" }],
            body }).catch(() => {});
        } else if (rule.action === "continue") {
          const extra = {};
          if (rule.redirectUrl) extra.url = rule.redirectUrl;
          if (rule.headers) extra.headers = Object.entries(rule.headers).map(([name, value]) => ({ name, value: String(value) }));
          send(tabId, "Fetch.continueRequest", { requestId: params.requestId, ...extra }).catch(() => {});
        } else {
          send(tabId, "Fetch.failRequest", { requestId: params.requestId, errorReason: "BlockedByClient" }).catch(() => {});
        }
        return;
      }
      const blocked = isBlockedType(tabId, params.resourceType);
      if (blocked) {
        bumpBlockedCount(tabId);
        // 预估节省：从请求头 content-length 拿（拿不到就记 0，不虚高）
        const h = params.request?.headers || {};
        const cl = parseInt(h["content-length"] || h["Content-Length"] || "0", 10) || 0;
        if (cl > 0) {
          b.blockedBytes += cl;
          const rt = params.resourceType || "Other";
          b.blockedBytesByType[rt] = (b.blockedBytesByType[rt] || 0) + cl;
        }
        // 记下 networkId，后面的统计就不把它算进去（否则看着像没拦住）
        if (params.networkId) {
          b.blockedIds.add(params.networkId);
          // 防无限增长：超了只留最近的
          if (b.blockedIds.size > 2000) {
            const keep = [...b.blockedIds].slice(-1000);
            b.blockedIds = new Set(keep);
          }
        }
        send(tabId, "Fetch.failRequest", { requestId: params.requestId, errorReason: "BlockedByClient" }).catch(() => {});
      } else {
        send(tabId, "Fetch.continueRequest", { requestId: params.requestId }).catch(() => {});
      }
    }
  });
  // 开域不等回执：enable 回调可能迟迟不回，串行队列会堵住后续命令
  for (const m of ["Runtime.enable", "Log.enable", "Network.enable", "Page.enable"])
    send(tabId, m, {}, { timeoutMs: 3000 }).catch(() => {});
}

export function getLogs(tabId, clear = false) {
  const b = buf(tabId);
  // 按资源类型汇总：被屏蔽的不算进去（否则看着像没拦住）
  const byType = {};
  const blockedByType = {};
  let blocked = 0;
  for (const item of b.network) {
    if (item.kind !== "req") continue;
    const isBlocked = item.blocked || (item.networkId && b.blockedIds.has(item.networkId));
    if (isBlocked) {
      blocked += 1;
      blockedByType[item.type] = (blockedByType[item.type] || 0) + 1;
      continue;
    }
    byType[item.type] = (byType[item.type] || 0) + 1;
  }
  const res = {
    console: b.console.slice(),
    network: b.network.slice(),
    summary: {
      total: b.network.length,
      requests: Object.values(byType).reduce((a, c) => a + c, 0),
      byType, blocked, blockedByType,
      // 真实落地字节（只算成功加载的）：判断屏蔽效果的硬指标
      bytes: b.bytes,
      bytesByType: { ...b.bytesByType },
      // 拦截预估节省（按请求头 content-length）
      // 注意：GET 请求通常没有 content-length，所以这个值很多时是 0；
      // 想要更可靠的对比，用「屏蔽前/后 bytes 差值」（见 compareNote）。
      blockedBytes: b.blockedBytes,
      blockedBytesByType: { ...b.blockedBytesByType },
      // 评估屏蔽效果的建议口径
      compareHint: "看 blocked（拦了多少）和 bytes（实际落地字节）。GET 图片拿不到 content-length，所以 blockedBytes 常为 0，不代表没省。",
    },
  };
  if (clear) {
    b.console.length = 0; b.network.length = 0;
    b.bytes = 0; b.bytesByType = {};
    b.blockedIds.clear();
    b.blockedBytes = 0; b.blockedBytesByType = {};
  }
  return res;
}

export function currentDialog(tabId) { return dialogs.get(tabId) || null; }

export async function handleDialog(tabId, { accept = true, promptText = "" } = {}) {
  // 不依赖登记表：登记可能漏（Page.enable 前弹窗已开），直接发 CDP 试
  const had = dialogs.has(tabId);
  const r = await send(tabId, "Page.handleJavaScriptDialog", {
    accept, promptText: String(promptText || ""),
  });
  dialogs.delete(tabId);
  return r.__cdpError ? { ok: false, error: had ? r.__cdpError : "当前没有弹窗", cdpError: r.__cdpError } : { ok: true, accepted: accept };
}

export async function screenshot(tabId, { fullPage = false } = {}) {
  let params = { format: "png", captureBeyondViewport: Boolean(fullPage) };
  if (fullPage) {
    const m = await send(tabId, "Page.getLayoutMetrics");
    const size = m.cssContentSize || m.contentSize;
    if (size && !m.__cdpError) {
      params.clip = { x: 0, y: 0, width: size.width, height: size.height, scale: 1 };
    }
  }
  const r = await send(tabId, "Page.captureScreenshot", params);
  return r.__cdpError ? { ok: false, error: r.__cdpError } : { ok: true, base64: r.data };
}

/**
 * 截图并落盘（比直接回 base64 稳：不会把 stdio 撑爆或被中间层剥离）。
 * 用 chrome.downloads 写文件，返回文件路径 + 字节数，不返回大 base64。
 */
export async function screenshotToFile(tabId, { fullPage = false, filename = "" } = {}) {
  const shot = await screenshot(tabId, { fullPage });
  if (!shot.ok) return shot;
  if (!shot.base64) return { ok: false, error: "截图拿到空数据" };
  const bytes = atob(shot.base64);
  const len = bytes.length;
  const name = filename || `abh-shot-${Date.now()}.png`;
  // 用 data URL 交给 chrome.downloads 写进下载目录
  const url = `data:image/png;base64,${shot.base64}`;
  let downloadId = null;
  try {
    downloadId = await chrome.downloads.download({ url, filename: name, saveAs: false, conflictAction: "uniquify" });
  } catch (e) {
    return { ok: false, error: `落盘失败：${e?.message || e}`, bytes: len };
  }
  return { ok: true, file: name, bytes: len, downloadId };
}
