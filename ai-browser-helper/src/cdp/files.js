// 文件上传 / 下载处理（Grok 第 5 项高频缺失能力）
import { send, subscribe } from "./client.js";

const downloads = new Map(); // tabId -> 最近的下载记录

/** 给一个 <input type=file> 设置本地文件（真实文件选择器的底层等价）。 */
export async function setFileInputFiles(tabId, { backendNodeId, files = [] } = {}) {
  if (!backendNodeId) return { ok: false, error: "缺 backendNodeId（先 snapshot 找到 file input）" };
  const paths = (Array.isArray(files) ? files : [])
    .map((f) => (typeof f === "string" ? f : f?.path))
    .filter(Boolean)
    .map(String);
  if (!paths.length) return { ok: false, error: "没有提供文件路径" };
  const r = await send(tabId, "DOM.setFileInputFiles", { files: paths, backendNodeId });
  if (r.__cdpError) return { ok: false, error: r.__cdpError };
  return { ok: true, files: paths };
}

// 实测（2026-12-19）：tab 级 chrome.debugger 会话收不到 Browser.downloadWillBegin /
// downloadProgress（Browser 域事件不在 tab 会话里）。改用 chrome.downloads.onCreated/onChanged
// —— 这是 Muse 早就建议的路子，现在验证了必须这么干。
let downloadsWatcherInstalled = false;
export function installDownloadsWatcher() {
  if (downloadsWatcherInstalled) return { ok: true, already: true };
  if (typeof chrome === "undefined" || !chrome.downloads?.onCreated) return { ok: false, error: "no chrome.downloads" };
  downloadsWatcherInstalled = true;
  chrome.downloads.onCreated.addListener((item) => {
    downloads.set(item.id != null ? `dl-${item.id}` : (item.guid || `dl-${Date.now()}`), {
      guid: item.guid || `dl-${item.id}`, downloadId: item.id ?? null,
      url: item.url || item.finalUrl || "", suggestedFilename: item.filename || "",
      state: item.state || "inProgress", total: item.totalBytes ?? null,
      received: item.bytesReceived ?? null, ts: Date.now(),
    });
  });
  chrome.downloads.onChanged?.addListener((delta) => {
    const key = `dl-${delta.id}`;
    const d = downloads.get(key) || downloads.get(delta.guid);
    if (!d) return;
    if (delta.state?.current) d.state = delta.state.current;
    if (delta.filename?.current) d.filePath = delta.filename.current;
    if (delta.totalBytes?.current != null) d.total = delta.totalBytes.current;
    if (delta.bytesReceived?.current != null) d.received = delta.bytesReceived.current;
    d.updatedAt = Date.now();
  });
  return { ok: true };
}

/** 启用下载事件捕获（attach 后调用；记录 downloadId / 路径 / 进度）。 */
export function watchDownloads(tabId) {
  installDownloadsWatcher();   // 幂等：全局只装一次（chrome.downloads 是全局 API）
  subscribe(tabId, (method, params) => {
    // 旧路（tab 会话拿不到 Browser.* 事件，留着无害）；真数据靠上面的 chrome.downloads 监听
    if (method === "Browser.downloadWillBegin") {
      downloads.set(params.guid, {
        guid: params.guid, url: params.url, suggestedFilename: params.suggestedFilename,
        state: "inProgress", ts: Date.now(),
      });
    } else if (method === "Browser.downloadProgress") {
      const d = downloads.get(params.guid);
      if (d) {
        d.state = params.state;
        d.received = params.receivedBytes;
        d.total = params.totalBytes;
        d.filePath = params.filePath || d.filePath;
        d.updatedAt = Date.now();
      }
    }
  });
  return { ok: true };
}

/** 查最近的下载状态。 */
export function getDownloads() {
  return [...downloads.values()].slice(-50);
}

/** 给 AI 看的下载摘要（Grok 评审：默认不暴露完整路径，只给文件名/大小/状态）。
 *  fullPath=true 或该文件在 allowedDirs 内 才给完整路径。 */
export function publicDownloads(list = [], { fullPath = false, allowedDirs = [] } = {}) {
  return (list || []).map((d) => {
    const fp = String(d.filePath || "");
    const base = fp.split(/[\\/]/).pop() || d.suggestedFilename || "";
    const canShowPath = fullPath || (allowedDirs || []).some((dir) => {
      const a = fp.toLowerCase().replace(/\\/g, "/");
      const b = String(dir).toLowerCase().replace(/\\/g, "/").replace(/\/+$/, "");
      return a === b || a.startsWith(b + "/");
    });
    const baseObj = { state: d.state || "", name: base, size: d.total ?? null,
      received: d.received ?? null, at: d.ts || d.updatedAt || 0 };
    return { ...baseObj, ...(canShowPath ? { filePath: fp } : {}) };
  });
}

/** 取消一个下载。 */
export async function cancelDownload(guid) {
  const r = await send(0, "Browser.cancelDownload", { guid }); // Browser 域不依赖 tabId
  return r.__cdpError ? { ok: false, error: r.__cdpError } : { ok: true };
}

// ——— 纯函数（可单测）：把 chrome.downloads 的 DownloadItem / onChanged delta 归一化成我们的形状 ———
export function normalizeDownloadItem(item = {}) {
  const id = item.id != null ? `dl-${item.id}` : (item.guid || `dl-${Date.now()}`);
  return {
    guid: item.guid || id, downloadId: item.id ?? null,
    url: String(item.url || item.finalUrl || "").slice(0, 300),
    suggestedFilename: String(item.filename || "").slice(0, 200),
    state: String(item.state || "inProgress"),
    total: item.totalBytes ?? null, received: item.bytesReceived ?? null,
    ts: Date.now(),
  };
}

/** delta = chrome.downloads.onChanged 的参数；返回要合并进记录里的字段。 */
export function mergeDownloadDelta(rec = {}, delta = {}) {
  const out = { ...rec };
  if (delta.state?.current) out.state = String(delta.state.current);
  if (delta.filename?.current) out.filePath = String(delta.filename.current);
  if (delta.totalBytes?.current != null) out.total = delta.totalBytes.current;
  if (delta.bytesReceived?.current != null) out.received = delta.bytesReceived.current;
  out.updatedAt = Date.now();
  return out;
}
