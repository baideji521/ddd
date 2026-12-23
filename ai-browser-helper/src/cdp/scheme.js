// 外部协议 / 危险 scheme 判定（Muse 第 5 项补强 #4，2026-12-19）
// 纯逻辑，无 CDP 依赖、无 node: 内置模块（扩展 service worker 会加载它）。
//
// 三档（Muse 定的）：
//   放行：http / https / about:blank / blob:
//   拒绝（不建 pending）：javascript / vbscript / file / chrome / chrome-untrusted /
//                         devtools / view-source / filesystem / data:text/html
//   建 external_protocol pending：tel / mailto / sms / geo 及一切自定义应用 scheme / 未知 scheme

export const ALLOW_SCHEMES = ["http", "https", "about", "blob"];

// 明确拒绝的 scheme（不提示、不建 pending，直接拒）
export const REJECT_SCHEMES = [
  "javascript", "vbscript", "file", "chrome", "chrome-untrusted",
  "devtools", "view-source", "filesystem",
];

// 已知"外部应用"协议（建 pending 等用户批准）
export const EXTERNAL_SCHEMES = ["tel", "mailto", "sms", "geo"];

/** 取 URL 的 scheme：去空白/控制字符、转小写（防 `JaVa\nScript:` 这类绕过）。 */
export function schemeOf(url) {
  const s = String(url || "").replace(/[\u0000-\u001f\u007f\s]+/g, "").toLowerCase();
  const m = s.match(/^([a-z][a-z0-9+.-]*):/);
  return m ? m[1] : "";
}

/** data:text/html 是危险的内联页面（可执行脚本）→ 拒绝；其它 data: 也按危险处理。 */
function isDangerousData(url) {
  const s = String(url || "").replace(/[\u0000-\u001f\u007f\s]+/g, "").toLowerCase();
  return s.startsWith("data:");
}

/**
 * 判定一个 URL（或元素 href / form action）能不能直接操作。
 * 返回 { verdict: "allow"|"reject"|"confirm", scheme, reason? }
 */
export function classifyUrl(url) {
  const raw = String(url || "").trim();
  if (!raw || raw.startsWith("#")) return { verdict: "allow", scheme: "" };  // 锚点/空
  if (isDangerousData(raw)) {
    return { verdict: "reject", scheme: "data", reason: "data: URL（内联页面/脚本）不允许直接打开" };
  }
  const scheme = schemeOf(raw);
  if (!scheme) return { verdict: "allow", scheme: "" };   // 相对 URL
  if (ALLOW_SCHEMES.includes(scheme)) return { verdict: "allow", scheme };
  if (REJECT_SCHEMES.includes(scheme)) {
    return { verdict: "reject", scheme, reason: `${scheme}: 协议不允许` };
  }
  return { verdict: "confirm", scheme, reason: `${scheme}: 外部协议，需要用户批准` };
}

/** 脱敏摘要（sessions.json 里只存这个，绝不存完整 URL）。 */
export function externalSummary(url, { action = "click", tabId = null, frameId = "", ref = null, generation = 0 } = {}) {
  const raw = String(url || "");
  const scheme = schemeOf(raw) || "unknown";
  let host = "";
  try {
    // 有些自定义 scheme 也能被 URL 解析
    const u = new URL(raw);
    host = String(u.host || "").slice(0, 80);
  } catch {}
  // urlHash：只留一个短哈希，用于「是不是同一个目标」的弱比对（不存原文）
  let h = 0;
  for (let i = 0; i < raw.length; i += 1) { h = ((h << 5) - h + raw.charCodeAt(i)) | 0; }
  return { scheme, host, action, tabId, frameId: String(frameId || "").slice(0, 40),
    ref: ref ?? null, generation: Number(generation) || 0, urlHash: (h >>> 0).toString(36) };
}

/** 一次性批准记录：60 秒有效，绑定 pendingId/taskId/tabId/scheme。 */
export const APPROVAL_TTL_MS = 60000;

export function makeApproval({ pendingId, taskId = "", tabId = null, scheme = "" } = {}, now = Date.now()) {
  return {
    pendingId: String(pendingId || ""), taskId: String(taskId || ""),
    tabId: tabId ?? null, scheme: String(scheme || ""),
    createdAt: now, expiresAt: now + APPROVAL_TTL_MS, used: false,
  };
}

/** 校验并消费一次批准：必须匹配 + 未过期 + 没用过。 */
export function consumeApproval(approval, { pendingId, taskId = "", tabId = null, scheme = "" } = {}, now = Date.now()) {
  if (!approval) return { ok: false, reason: "no_approval" };
  if (approval.used) return { ok: false, reason: "already_used" };
  if (Number(approval.expiresAt || 0) <= now) return { ok: false, reason: "expired" };
  if (approval.pendingId !== String(pendingId || "")) return { ok: false, reason: "pending_mismatch" };
  if (approval.taskId && taskId && approval.taskId !== taskId) return { ok: false, reason: "task_mismatch" };
  if (approval.tabId != null && tabId != null && approval.tabId !== tabId) return { ok: false, reason: "tab_mismatch" };
  if (approval.scheme && scheme && approval.scheme !== scheme) return { ok: false, reason: "scheme_mismatch" };
  return { ok: true };
}
