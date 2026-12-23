// 文件上传校验（Muse 第 5 项补强 #2，2026-12-19）
// ⚠ 纯 JS，**绝不能 import node:fs / node:path** —— 这个模块会被扩展的 service worker 加载
//    （MV3 没有 Node 内置模块，一旦 import 整个 background 就会加载失败、扩展掉线）。
//    文件系统检查通过注入的 statFn 做：Node 侧（测试）传 fs.statSync；扩展里不传就跳过。
//
// 校验顺序（Muse 定的）：
//   1) pending 存在、类型 file_chooser、未过期、pendingId 一致
//   2) files 非空，数量符合 input 的 multiple 属性
//   3) 路径在 allowedDirs 内（若配置了），且不是敏感路径
//   4) 文件存在、是普通文件、可读、不超过大小上限（需要 statFn；没有就跳过）
//   5) 扩展名符合 input 的 accept
// 任一不通过：不派发、pending 保留、返回 errorCode + nextAction。

export const UPLOAD_ERRORS = {
  no_pending: { retryable: false, nextAction: "没有 file_chooser pending；先让页面弹出文件选择框（snapshot 点那个上传按钮）" },
  pending_expired: { retryable: false, nextAction: "pending 已过期；重新触发文件选择框再 upload" },
  pending_mismatch: { retryable: false, nextAction: "pendingId/taskId 对不上；先 pending 查一下当前 pending" },
  file_not_found: { retryable: true, nextAction: "文件不存在；检查路径后重试" },
  not_a_file: { retryable: true, nextAction: "路径是目录不是文件；换一个文件" },
  not_allowed: { retryable: false, nextAction: "路径不在允许目录里；请用户确认或换文件" },
  too_many: { retryable: true, nextAction: "input 是单文件（没有 multiple），只给一个文件" },
  accept_mismatch: { retryable: true, nextAction: "文件类型不符合 input 的 accept；换符合的文件" },
  too_large: { retryable: true, nextAction: "文件超过大小上限" },
  unreadable: { retryable: true, nextAction: "文件读不了（权限？）；检查后重试" },
};

function fail(code, detail = "") {
  const base = UPLOAD_ERRORS[code] || { retryable: false, nextAction: "检查后重试" };
  return { ok: false, errorCode: code, retryable: base.retryable,
    nextAction: detail ? `${detail}；${base.nextAction}` : base.nextAction, error: detail || code };
}

// 不依赖 node:path 的 basename: 取最后一个 / 或 \ 之后的部分
function baseName(p) {
  const s = String(p || "");
  const i = Math.max(s.lastIndexOf("/"), s.lastIndexOf("\\"));
  return i >= 0 ? s.slice(i + 1) : s;
}
function extName(p) {
  const b = baseName(p);
  const i = b.lastIndexOf(".");
  return i > 0 ? b.slice(i).toLowerCase() : "";
}
function normSlashes(p) { return String(p || "").replace(/\\/g, "/"); }
function trimTrailingSlash(p) { return normSlashes(p).replace(/\/+$/, ""); }

/** accept 属性（如 "image/*,.pdf,application/json"）与文件名是否匹配。 */
export function acceptMatches(accept, filename) {
  const a = String(accept || "").trim();
  if (!a) return true;
  const ext = extName(filename);
  const parts = a.split(",").map((s) => s.trim().toLowerCase()).filter(Boolean);
  let hasExtRule = false;
  let matched = false;
  for (const part of parts) {
    if (part.startsWith(".")) {
      hasExtRule = true;
      if (ext === part) matched = true;
    } else {
      // MIME 或 image/* —— 从文件名猜不到，一律放行
      return true;
    }
  }
  return !hasExtRule ? true : matched;
}

function isSensitivePath(p) {
  // Windows 用 \ 分隔，统一成 / 再判
  const s = normSlashes(String(p || "").toLowerCase());
  return /(^|\/)(\.ssh|\.aws|\.gnupg|id_rsa|id_ed25519|credentials|\.env)(\/|$|\.)/.test(s)
    || /(\.pem|\.key|\.pfx|\.p12)$/.test(s);
}

function underAllowedDir(p, allowedDirs) {
  if (!Array.isArray(allowedDirs) || !allowedDirs.length) return true;
  const abs = trimTrailingSlash(p).toLowerCase();
  return allowedDirs.some((d) => {
    const base = trimTrailingSlash(d).toLowerCase();
    return abs === base || abs.startsWith(base + "/");
  });
}

/**
 * 校验一次 upload 请求。不碰网络、不碰 CDP，也没 Node 内置模块。
 * @param {object} o
 *   pending      当前 pending（必须是 file_chooser）
 *   pendingId    调用方给的 pendingId（可选，给了就要匹配）
 *   files        文件路径数组
 *   accept       input 的 accept 属性
 *   multiple     input 是否有 multiple
 *   allowedDirs  允许的目录（空=不限制）
 *   maxBytes     单个文件大小上限
 *   now          当前时间（过期判断）
 *   statFn       (path) => ({ isFile(), size }) | null；不传就跳过 fs 检查（扩展里就这样）
 */
export function validateUpload(o = {}) {
  const { pending, pendingId = "", files = [], accept = "", multiple = false,
    allowedDirs = [], maxBytes = 50 * 1024 * 1024, now = Date.now(), statFn = null } = o;

  if (!pending || pending.type !== "file_chooser") return fail("no_pending");
  if (pending.status !== "pending") return fail("pending_expired");
  if (Number(pending.expiresAt || 0) && now >= Number(pending.expiresAt)) return fail("pending_expired");
  if (pendingId && pendingId !== pending.id) return fail("pending_mismatch", `当前 pendingId=${pending.id}`);

  const list = (Array.isArray(files) ? files : [files])
    .map((f) => (typeof f === "string" ? f : f?.path))
    .filter(Boolean).map(String);
  if (!list.length) return fail("file_not_found", "没给文件路径");
  if (!multiple && list.length > 1) return fail("too_many", `给了 ${list.length} 个，但 input 不是 multiple`);

  for (const p of list) {
    if (isSensitivePath(p)) return fail("not_allowed", `敏感文件不允许上传：${baseName(p)}`);
    if (!underAllowedDir(p, allowedDirs)) return fail("not_allowed", `路径不在 allowedDirs 内：${baseName(p)}`);
  }

  const meta = [];
  for (const p of list) {
    if (!acceptMatches(accept, p)) return fail("accept_mismatch", `${baseName(p)} 不符合 accept="${accept}"`);
    let size = null;
    if (typeof statFn === "function") {
      let st = null;
      try { st = statFn(p); } catch { return fail("file_not_found", `文件不存在：${baseName(p)}`); }
      if (!st) return fail("file_not_found", `文件不存在：${baseName(p)}`);
      if (typeof st.isFile === "function" && !st.isFile()) return fail("not_a_file", `不是文件：${baseName(p)}`);
      if (typeof st.size === "number" && st.size > maxBytes) {
        return fail("too_large", `${baseName(p)} 有 ${st.size} 字节，超过上限 ${maxBytes}`);
      }
      size = typeof st.size === "number" ? st.size : null;
    }
    meta.push({ path: p, name: baseName(p), size });
  }

  return { ok: true, files: list, meta };
}

/** 只回文件名和大小（不回完整路径）：Muse 说日志/响应不落完整路径。 */
export function publicFileMeta(meta = []) {
  return meta.map((m) => ({ name: m.name || baseName(String(m.path || "")), size: m.size ?? null }));
}

// ——— upload 的结算规则（Muse 14，2026-12-19）———
// 输入：inputOk（DOM.setFileInputFiles 后复核 input.files 是否与请求一致）、
//       hasExpect（是否传了 expect）、expectOk（expect 是否达成）、timedOut（是否等超时）
// 输出：{ status, uploadApplied, errorCode?, retryable?, nextAction? }
//   - inputOk === false → pending 保持 pending（可修正重试），不结算
//   - inputOk && (!hasExpect || expectOk) → resolved
//   - inputOk && hasExpect && !expectOk → applied_unverified（文件已应用但没验证到预期）
export function settleUploadResult({ inputOk = false, hasExpect = false, expectOk = false, timedOut = false } = {}) {
  if (!inputOk) {
    return { status: "pending", uploadApplied: false, errorCode: "unknown_outcome", retryable: false,
      nextAction: "input 里的文件和请求对不上；先 snapshot 看 input 状态再决定，不要重试" };
  }
  if (!hasExpect || expectOk) return { status: "resolved", uploadApplied: true };
  return { status: "applied_unverified", uploadApplied: true, expectPassed: false, timedOut: Boolean(timedOut),
    errorCode: "timeout", retryable: false,
    nextAction: "文件已设置到 input（页面可能已收到），但没等到 expect；先 snapshot 复核，禁止自动重复上传" };
}
