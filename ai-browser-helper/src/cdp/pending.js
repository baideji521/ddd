// 阻塞事件的 pending 闭环（Muse 第 5 项补强，2026-12-19）
// 纯逻辑：dialog / file_chooser / external_protocol 卡住时建 pending，
// 记录状态与超时策略，避免「只发事件、页面却挂死没人管」。
//
// pending 形状：
//   { id, type, taskId, browserId, tabId, sessionId, status, createdAt, expiresAt,
//     context, eventSeq }
// status: pending | resolved | expired | cancelled | interrupted

export const PENDING_TYPES = ["dialog", "file_chooser", "external_protocol"];
export const PENDING_STATUSES = ["pending", "resolved", "expired", "cancelled", "interrupted"];
export const DEFAULT_TIMEOUT_MS = 120000; // dialog / file_chooser 120s；external_protocol 600s

/** 超时后该怎么办：alert 自动 accept，confirm/prompt 自动 dismiss（Muse 定的安全默认）。 */
export function timeoutDefaultFor({ type = "", dialogType = "", context = {} } = {}) {
  if (type === "dialog") {
    const t = String(dialogType || context.dialogType || "").toLowerCase();
    if (t === "alert") return { action: "accept", note: "alert 超时默认接受" };
    return { action: "dismiss", note: "confirm/prompt 超时默认取消（不擅自确认）" };
  }
  if (type === "file_chooser") return { action: "cancel", note: "文件选择超时默认取消并关闭拦截" };
  if (type === "external_protocol") return { action: "cancel", note: "外部协议超时默认不唤起" };
  return { action: "cancel", note: "未知类型超时默认取消" };
}

/** 建一个 pending；expiresAt 由 now + timeoutMs（按类型给默认）。 */
export function makePending({ id = "", type = "", taskId = "", browserId = "", tabId = null,
  sessionId = null, context = {}, eventSeq = 0, now = Date.now(), timeoutMs = null } = {}) {
  const ttl = timeoutMs != null ? timeoutMs
    : (type === "external_protocol" ? 10 * 60 * 1000 : DEFAULT_TIMEOUT_MS);
  return {
    id: id || `P-${now.toString(36)}-${Math.random().toString(36).slice(2, 6)}`,
    type, taskId, browserId, tabId, sessionId,
    status: "pending", createdAt: now, expiresAt: now + ttl,
    context, eventSeq,
  };
}

/** 是否已过期。 */
export function isExpired(p, now = Date.now()) {
  return Boolean(p) && p.status === "pending" && Number(p.expiresAt || 0) <= now;
}

/** 结算：resolved / expired / cancelled。返回新对象（不改原对象）。 */
export function settlePending(p, { status = "resolved", answer = "", now = Date.now() } = {}) {
  if (!p) return null;
  if (!PENDING_STATUSES.includes(status)) return p;
  return { ...p, status, resolvedAt: now, ...(answer !== "" ? { answer: String(answer).slice(0, 300) } : {}) };
}

/**
 * pending 未清时，后续「修改类」动作是否该被挡住（Muse：返回 user_action_required+pendingId，不挂死）。
 * 只读动作（snapshot/screenshot/page_text/tabs/events 等）不挡，AI 还得看现场。
 */
export function blocksAction(pending, action = "", readOnly = []) {
  if (!pending || pending.status !== "pending") return false;
  return !readOnly.includes(action);
}

/** 恢复前的复探判据：把「复探结果」翻成是否可恢复。 */
export function canResumeByProbe(pending, probe = {}) {
  if (!pending) return { ok: false, reason: "没有 pending" };
  if (pending.type === "dialog") {
    if (probe.dialogStillOpen) return { ok: false, reason: "弹窗还在，没处理完" };
    return { ok: true, reason: "弹窗已消失" };
  }
  if (pending.type === "file_chooser") {
    if (!probe.ok) return { ok: false, reason: "页面探测失败" };
    // 站点可能在 setFileInputFiles 后立刻清空 input 并转成预览卡片（DeepSeek/ChatGPT 等）。
    // 这时 inputHasFiles=false 但文件已生效；调用方传 siteClearedInput=true（附页面证据）即可恢复。
    if (probe.inputHasFiles === false && !probe.siteClearedInput) return { ok: false, reason: "文件 input 还没有文件" };
    if (probe.siteClearedInput) return { ok: true, reason: "站点已清空 input 并生成文件预览（已确认上传）" };
    return { ok: true, reason: "文件选择已生效" };
  }
  if (pending.type === "external_protocol") {
    // 桌面应用是否真打开无法验证 —— Muse：记为 user_confirmed，不谎称已验证
    return { ok: Boolean(probe.userConfirmed), reason: probe.userConfirmed ? "用户确认已处理" : "等用户确认" };
  }
  return { ok: false, reason: "未知 pending 类型" };
}
