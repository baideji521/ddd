// debug.js — 调试功能全集（2026-12-22 Ha：必须搞）
// screenshot/dialog/console/network/evaluate/cookie导入导出/storage/downloads/
// hover/拖拽/右键/双击/模拟手机·定位·时区。全部走 CDP + chrome.downloads，不改 manifest 权限。
import { send, isAttached, attach } from "./client.js";
import { beginCapture, getLogs, handleDialog, currentDialog, screenshotToFile,
         setDialogAuto, dialogAutoOf, setIntercept, interceptOf, isCaptured } from "./events.js";
import { nodeAt } from "./snapshot.js";

const sleep = ms => new Promise(r => setTimeout(r, ms));
async function ensureCapture(tabId) {
  if (!isAttached(tabId)) { const ok = await attach(tabId); if (!ok) return false; }
  if (!isCaptured(tabId)) await beginCapture(tabId).catch(() => {});
  return true;
}
async function evalJs(tabId, expression, { awaitPromise = true } = {}) {
  const r = await send(tabId, "Runtime.evaluate", {
    expression, returnByValue: true, awaitPromise, timeout: 10000,
  });
  if (r.__cdpError) return { ok: false, error: r.__cdpError };
  if (r.exceptionDetails) {
    const e = r.exceptionDetails;
    return { ok: false, error: String(e.exception?.description || e.text || "JS exception").slice(0, 500),
             line: e.lineNumber, column: e.columnNumber };
  }
  let v = r.result?.value;
  if (v === undefined && r.result?.type !== "undefined") v = r.result?.description ?? null;
  const s = (() => { try { return JSON.stringify(v); } catch { return String(v); } })();
  if (s && s.length > 20000) return { ok: true, value: s.slice(0, 20000), truncated: true, valueType: r.result?.type };
  return { ok: true, value: v === undefined ? null : v, valueType: r.result?.type };
}
async function pointOf(tabId, p) {
  if (typeof p.x === "number" && typeof p.y === "number") return { x: p.x, y: p.y, via: "xy" };
  if (p.selector) {
    const r = await evalJs(tabId, `(()=>{const e=document.querySelector(${JSON.stringify(p.selector)});
      if(!e)return null; e.scrollIntoView({block:'center'}); const b=e.getBoundingClientRect();
      return {x:b.left+b.width/2,y:b.top+b.height/2,w:b.width,h:b.height,text:(e.innerText||e.value||'').slice(0,80)};})()`);
    if (!r.ok || !r.value) return { error: "selector 没找到: " + p.selector };
    return { ...r.value, via: "selector" };
  }
  if (p.ref != null) {
    const f = nodeAt(tabId, p.token, p.ref);
    if (f.error) return { error: f.error, stale: !!f.stale };
    const rect = f.node.rect;
    if (!rect) return { error: "ref 无坐标，改用 selector 或 x/y" };
    return { x: (rect.left + rect.right) / 2, y: (rect.top + rect.bottom) / 2,
             via: "ref", role: f.node.role, name: f.node.name };
  }
  return { error: "需要 selector / ref / x+y" };
}
async function mouse(tabId, type, x, y, extra = {}) {
  const r = await send(tabId, "Input.dispatchMouseEvent", { type, x, y, ...extra });
  if (r.__cdpError) throw new Error(r.__cdpError);
}
const b64 = s => btoa(unescape(encodeURIComponent(String(s ?? ""))));

export async function debugOp(tabId, p = {}) {
  const op = String(p.op || "");
  try {
    switch (op) {
      case "js2": { await ensureCapture(tabId); return await evalJs(tabId, String(p.code || "1+1")); }
      case "ping2": return { ok: true, keys: Object.keys(p), op, code: p.code || null, expression: p.expression || null };
      case "screenshot": {
        await ensureCapture(tabId);
        if (p.selector) {
          const pt = await pointOf(tabId, p);
          if (pt.error) return { ok: false, error: pt.error };
          const m = await send(tabId, "Page.getLayoutMetrics");
          const vv = m.cssVisualViewport || {};
          const clip = { x: pt.x - pt.w / 2 + (vv.pageX || 0), y: pt.y - pt.h / 2 + (vv.pageY || 0),
                         width: pt.w, height: pt.h, scale: 1 };
          const r = await send(tabId, "Page.captureScreenshot",
            { format: "png", clip, captureBeyondViewport: true });
          if (r.__cdpError) return { ok: false, error: r.__cdpError };
          const name = p.filename || `abh-elem-${Date.now()}.png`;
          const id = await chrome.downloads.download({ url: `data:image/png;base64,${r.data}`,
            filename: name, saveAs: false, conflictAction: "uniquify" });
          return { ok: true, file: name, bytes: atob(r.data).length, downloadId: id, clip };
        }
        return await screenshotToFile(tabId, { fullPage: !!p.fullPage, filename: p.filename || "" });
      }
      case "dialog": {
        await ensureCapture(tabId);
        if (p.auto !== undefined) { setDialogAuto(tabId, p.auto); return { ok: true, auto: dialogAutoOf(tabId) }; }
        if (p.action === "current") return { ok: true, dialog: currentDialog(tabId), auto: dialogAutoOf(tabId) };
        const r = await handleDialog(tabId, { accept: p.accept !== false, promptText: p.promptText || "" });
        return { ...r, auto: dialogAutoOf(tabId) };
      }
      case "console": {
        await ensureCapture(tabId);
        const logs = getLogs(tabId, !!p.clear);
        let con = logs.console;
        if (p.level) con = con.filter(c => String(c.level) === p.level);
        if (p.includes) con = con.filter(c => String(c.text || "").includes(p.includes));
        return { ok: true, console: con.slice(-(p.limit || 100)), total: logs.console.length };
      }
      case "network": {
        await ensureCapture(tabId);
        const logs = getLogs(tabId, !!p.clear);
        let net = logs.network;
        if (p.includes) net = net.filter(n => String(n.url || "").includes(p.includes));
        if (p.kind) net = net.filter(n => n.kind === p.kind);
        return { ok: true, network: net.slice(-(p.limit || 100)), summary: logs.summary,
                 intercept: interceptOf(tabId) };
      }
      case "network_intercept": {
        await ensureCapture(tabId);
        if (p.off) { setIntercept(tabId, null); await send(tabId, "Fetch.disable").catch(() => {}); }
        else {
          setIntercept(tabId, { urlIncludes: p.urlIncludes || "", action: p.action || "fail",
            status: p.status || 200, body: p.body ?? "", contentType: p.contentType || "text/plain",
            headers: p.headers || null, redirectUrl: p.redirectUrl || "", hits: 0, lastUrl: "" });
          const fr = await send(tabId, "Fetch.enable", { patterns: [{ urlPattern: "*", requestStage: "Request" }] });
          if (fr.__cdpError) return { ok: false, error: "Fetch.enable: " + fr.__cdpError };
        }
        return { ok: true, intercept: interceptOf(tabId) };
      }
      case "evaljs": case "evaluate": {
        try { const _tab = await chrome.tabs.get(tabId).catch(() => null);
          if (_tab?.url && /^https?:/.test(_tab.url)) { const _o = new URL(_tab.url).origin;
          if (chrome.contentSettings?.clipboard) await chrome.contentSettings.clipboard.set(
            { primaryPattern: _o + "/*", setting: "allow" }).catch(() => null);
          await send(tabId, "Browser.grantPermissions",
            { origin: _o, permissions: ["clipboardReadWrite", "clipboardSanitizedWrite"] }).catch(() => null); }
        } catch (e) {} // Ha定:剪贴板允许自动授予,不等手动点允许/屏蔽
        const cap = await Promise.race([ensureCapture(tabId).then(() => "captured"),
          sleep(4000).then(() => "capture-timeout")]);
        if (cap === "capture-timeout") return { ok: false, error: "ensureCapture stuck", step: cap };
        if (!(p.code || p.expression)) return { ok: false, error: "evaluate 需要 expression" };
        const t0 = Date.now();
        const r = await Promise.race([evalJs(tabId, String(p.code || p.expression), { awaitPromise: p.awaitPromise !== false }),
          sleep(5000).then(() => ({ ok: false, error: "evalJs 5s no return" }))]);
        return { ...r, evalMs: Date.now() - t0 };
      }
      case "cookies_export": {
        await ensureCapture(tabId);
        let cookies;
        if (p.all) {
          const r = await send(tabId, "Storage.getCookies");
          if (r.__cdpError) return { ok: false, error: r.__cdpError };
          cookies = r.cookies || [];
        } else {
          const tab = await chrome.tabs.get(tabId).catch(() => null);
          const urls = p.urls || (tab?.url ? [tab.url] : []);
          const r = await send(tabId, "Network.getCookies", { urls });
          if (r.__cdpError) return { ok: false, error: r.__cdpError };
          cookies = r.cookies || [];
        }
        if (p.domain) cookies = cookies.filter(c => c.domain.includes(p.domain));
        const clean = cookies.map(c => ({ name: c.name, value: c.value, domain: c.domain,
          path: c.path, expires: c.expires, httpOnly: c.httpOnly, secure: c.secure,
          sameSite: c.sameSite, session: c.session }));
        const out = { ok: true, count: clean.length, cookies: clean };
        if (p.format === "netscape") {
          out.netscape = clean.map(c => [c.domain, c.domain.startsWith(".") ? "TRUE" : "FALSE",
            c.path, c.secure ? "TRUE" : "FALSE", Math.floor(c.expires > 0 ? c.expires : 0),
            c.name, c.value].join("\t")).join("\n");
        }
        return out;
      }
      case "cookies_import": {
        await ensureCapture(tabId);
        let list = p.cookies || [];
        if (p.netscape) {
          list = String(p.netscape).split(/\r?\n/).filter(l => l && !l.startsWith("#"))
            .map(l => { const f = l.split("\t");
              return { domain: f[0], path: f[2] || "/", secure: f[3] === "TRUE",
                       expires: Number(f[4]) || -1, name: f[5], value: f.slice(6).join("\t") }; })
            .filter(c => c.name);
        }
        if (!list.length) return { ok: false, error: "cookies_import 需要 cookies 数组或 netscape 文本" };
        const tab = await chrome.tabs.get(tabId).catch(() => null);
        const norm = list.map(c => {
          const domain = c.domain || (tab?.url ? new URL(tab.url).hostname : "");
          const o = { name: c.name, value: String(c.value ?? ""), domain,
            path: c.path || "/", secure: !!c.secure, httpOnly: !!c.httpOnly };
          if (c.expires && c.expires > 0) o.expires = c.expires;
          if (c.sameSite) o.sameSite = c.sameSite;
          if (c.url) o.url = c.url;
          return o;
        });
        const r = await send(tabId, "Network.setCookies", { cookies: norm });
        if (r.__cdpError) return { ok: false, error: r.__cdpError };
        return { ok: true, imported: norm.length, names: norm.map(c => c.name) };
      }
      case "cookies_delete": {
        await ensureCapture(tabId);
        if (p.all) {
          const r = await send(tabId, "Network.clearBrowserCookies");
          return r.__cdpError ? { ok: false, error: r.__cdpError } : { ok: true, cleared: "all" };
        }
        const tab = await chrome.tabs.get(tabId).catch(() => null);
        const r = await send(tabId, "Network.deleteCookies",
          { name: p.name, domain: p.domain || undefined, url: p.url || tab?.url });
        return r.__cdpError ? { ok: false, error: r.__cdpError } : { ok: true, deleted: p.name };
      }
      case "storage": {
        await ensureCapture(tabId);
        const area = p.area === "session" ? "sessionStorage" : "localStorage";
        const act = p.action || "get";
        const expr = act === "set"
          ? `${area}.setItem(${JSON.stringify(p.key)},${JSON.stringify(String(p.value ?? ""))});${area}.getItem(${JSON.stringify(p.key)})`
          : act === "remove" ? `${area}.removeItem(${JSON.stringify(p.key)});${area}.length`
          : act === "clear" ? `${area}.clear();${area}.length`
          : p.key ? `${area}.getItem(${JSON.stringify(p.key)})`
          : `Object.fromEntries(Object.entries(${area}))`;
        const r = await evalJs(tabId, expr);
        if (!r.ok) return r;
        const q = await evalJs(tabId,
          `navigator.storage?.estimate?navigator.storage.estimate().then(e=>({usage:e.usage,quota:e.quota})):null`);
        return { ok: true, area, action: act, value: r.value, estimate: q.value ?? null };
      }
      case "downloads": {
        const act = p.action || "list";
        if (act === "list") {
          const items = await chrome.downloads.search({ limit: p.limit || 20, orderBy: ["-startTime"] });
          return { ok: true, downloads: items.map(d => ({ id: d.id, filename: d.filename,
            state: d.state, bytesReceived: d.bytesReceived, totalBytes: d.totalBytes,
            url: String(d.url || "").slice(0, 160), error: d.error || null })) };
        }
        if (act === "download") {
          const id = await chrome.downloads.download({ url: p.url, filename: p.filename || undefined,
            saveAs: false, conflictAction: "uniquify" });
          return { ok: true, downloadId: id };
        }
        const fn = { cancel: "cancel", pause: "pause", resume: "resume", erase: "erase" }[act];
        if (!fn) return { ok: false, error: "downloads action 不认识: " + act };
        if (act === "erase") await chrome.downloads.erase({ id: p.id });
        else await chrome.downloads[fn](p.id);
        return { ok: true, action: act, id: p.id };
      }
      case "hover": case "rightclick": case "dblclick": {
        await ensureCapture(tabId);
        const pt = await pointOf(tabId, p);
        if (pt.error) return { ok: false, error: pt.error, stale: pt.stale };
        await mouse(tabId, "mouseMoved", pt.x, pt.y);
        if (op !== "hover") {
          const button = op === "rightclick" ? "right" : "left";
          const count = op === "dblclick" ? 2 : 1;
          for (let i = 1; i <= count; i++) {
            await mouse(tabId, "mousePressed", pt.x, pt.y, { button, clickCount: i });
            await mouse(tabId, "mouseReleased", pt.x, pt.y, { button, clickCount: i });
          }
        }
        await sleep(p.waitMs ?? 300);
        return { ok: true, op, point: pt };
      }
      case "drag": {
        await ensureCapture(tabId);
        const from = await pointOf(tabId, p.from || p);
        const to = await pointOf(tabId, p.to || {});
        if (from.error || to.error) return { ok: false, error: from.error || to.error };
        await mouse(tabId, "mouseMoved", from.x, from.y);
        await mouse(tabId, "mousePressed", from.x, from.y, { button: "left", clickCount: 1 });
        const steps = p.steps || 12;
        for (let i = 1; i <= steps; i++) {
          await mouse(tabId, "mouseMoved",
            from.x + (to.x - from.x) * i / steps, from.y + (to.y - from.y) * i / steps,
            { button: "left", buttons: 1 });
          await sleep(30);
        }
        await mouse(tabId, "mouseReleased", to.x, to.y, { button: "left", clickCount: 1 });
        await sleep(p.waitMs ?? 300);
        return { ok: true, op, from, to };
      }
      case "emulate": {
        await ensureCapture(tabId);
        const applied = [];
        if (p.off) {
          await send(tabId, "Emulation.clearDeviceMetricsOverride");
          await send(tabId, "Emulation.setUserAgentOverride", { userAgent: "" });
          await send(tabId, "Emulation.clearGeolocationOverride");
          await send(tabId, "Emulation.setTimezoneOverride", { timezoneId: "" }).catch(() => {});
          await send(tabId, "Emulation.setTouchEmulationEnabled", { enabled: false });
          await send(tabId, "Network.emulateNetworkConditions",
            { offline: false, latency: 0, downloadThroughput: -1, uploadThroughput: -1 });
          return { ok: true, off: true };
        }
        if (p.width || p.mobile) {
          const r = await send(tabId, "Emulation.setDeviceMetricsOverride", {
            width: p.width || 390, height: p.height || 844,
            deviceScaleFactor: p.deviceScaleFactor || 3, mobile: p.mobile !== false });
          if (r.__cdpError) return { ok: false, error: r.__cdpError };
          applied.push("deviceMetrics");
        }
        if (p.userAgent) {
          await send(tabId, "Emulation.setUserAgentOverride", { userAgent: p.userAgent });
          applied.push("userAgent");
        }
        if (p.latitude != null) {
          const tab = await chrome.tabs.get(tabId).catch(() => null);
          if (tab?.url) await send(tabId, "Browser.grantPermissions",
            { origin: new URL(tab.url).origin, permissions: ["geolocation"] }).catch(() => null);
          await send(tabId, "Emulation.setGeolocationOverride",
            { latitude: p.latitude, longitude: p.longitude, accuracy: p.accuracy || 100 });
          applied.push("geolocation");
        }
        if (p.timezone) {
          const r = await send(tabId, "Emulation.setTimezoneOverride", { timezoneId: p.timezone });
          if (r.__cdpError) return { ok: false, error: r.__cdpError };
          applied.push("timezone");
        }
        if (p.touch !== undefined) {
          await send(tabId, "Emulation.setTouchEmulationEnabled",
            { enabled: !!p.touch, maxTouchPoints: p.maxTouchPoints || 5 });
          applied.push("touch");
        }
        if (p.network) {
          await send(tabId, "Network.emulateNetworkConditions", {
            offline: !!p.network.offline, latency: p.network.latency || 0,
            downloadThroughput: p.network.downloadThroughput ?? -1,
            uploadThroughput: p.network.uploadThroughput ?? -1 });
          applied.push("networkConditions");
        }
        if (p.cpuRate) {
          await send(tabId, "Emulation.setCPUThrottlingRate", { rate: p.cpuRate });
          applied.push("cpuThrottle");
        }
        const probe = await evalJs(tabId,
          `({w:innerWidth,h:innerHeight,ua:navigator.userAgent,tz:Intl.DateTimeFormat().resolvedOptions().timeZone,touch:navigator.maxTouchPoints})`);
        return { ok: true, applied, probe: probe.value ?? null };
      }
      case "cdp": {
        await ensureCapture(tabId);
        const r = await send(tabId, String(p.method || ""), p.params || {});
        return r.__cdpError ? { ok: false, error: r.__cdpError } : { ok: true, method: p.method, result: r };
      }
      default:
        return { ok: false, error: "debug op 不认识: " + op,
          ops: ["screenshot","dialog","console","network","network_intercept","evaluate",
                "cookies_export","cookies_import","cookies_delete","storage","downloads",
                "hover","drag","rightclick","dblclick","emulate","cdp"] };
    }
  } catch (e) {
    return { ok: false, error: String(e?.message || e).slice(0, 400) };
  }
}
export { b64 as _b64 };
