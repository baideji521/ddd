// 文档可见性判定（对标 OpenCLI #2520/#2664 + 本机实测，2026-12-19）
//
// 结论（实测修正）：
//   - Chrome 窗口「不在前台」（foreground 是别的应用）时，所有 tab 的 document.visibilityState 都是 hidden；
//     但**没有最小化**的窗口里点击/按键仍然能落地（本机实测：hidden 下 click 成功下载了 t6-test (21).txt）。
//   - 真正会静默丢输入的是「窗口最小化 / 被完全遮挡 / 同窗口里的后台 tab」这些情形（GitHub OpenCLI #2520）。
//   - 但 visibilityState 区分不了它们：这几种都是 hidden。
//   → 所以**不能拿 visibilityState 当硬闸**（会误拦「窗口只是不在前台」的正常情况）。
//   → 做法：放行；只有在「hidden 且动作没生效（changed:false / 超时）」时，在返回里附一句提示，
//     告诉 AI 可能是窗口被最小化/被遮挡（Chrome 会丢输入），让用户把窗口还原/切回该 tab 再试。
//
// 纯函数，无 CDP 依赖（可单测）。

/**
 * 页面 hidden 时给的动作提示（不是拦截）。
 * @param {string} visibilityState  document.visibilityState
 * @returns {{ hidden:boolean, note?:string }}
 */
export function hiddenHint(visibilityState) {
  const s = String(visibilityState || "").toLowerCase();
  if (s === "visible") return { hidden: false };
  if (s === "hidden" || s === "prerender") {
    return {
      hidden: true,
      note: "页面当时是 hidden（Chrome 窗口不在前台 / 最小化 / 被遮挡 / 后台 tab）。"
        + "输入可能被 Chrome 丢掉 —— 如果这次动作没生效，把窗口还原并切回这个标签页再试（不是 token 过期）。",
    };
  }
  return { hidden: false };
}

/** 兼容旧名：不再拦截，只是「要不要提示」。 */
export function checkInputVisibility(visibilityState, { skip = false } = {}) {
  if (skip) return { ok: true };
  return { ok: true, ...hiddenHint(visibilityState) };
}
