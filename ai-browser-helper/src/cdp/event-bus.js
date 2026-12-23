// 事件总线（Muse 第 5 项，2026-12-19）：把页面/浏览器里值得 AI 知道的事变成有序事件。
// 纯逻辑，无 CDP 依赖：ring buffer 200 条、按 taskId/tabId 隔离、URL 查询参数脱敏。
//
// 事件形状：{ seq, tabId, type, at, payload }
// type 取值（Muse 定的）：
//   dialog / download_started / download_completed / file_chooser /
//   console_error / network_error / login_required / captcha / payment_required /
//   navigation / tab_created

export const MAX_EVENTS = 200;

// 脱敏：URL 里的 query/hash 一律去掉（可能带 token / 邮箱 / 卡号），只留 origin+path。
export function redactUrl(u) {
  const s = String(u || "");
  if (!s) return "";
  try {
    const x = new URL(s);
    return `${x.origin}${x.pathname}`;
  } catch {
    return s.split(/[?#]/)[0].slice(0, 300);
  }
}

// 敏感字段名（payload 里出现就整个抹掉）
const SENSITIVE_KEY = /^(password|passwd|pwd|token|auth|authorization|cookie|secret|card|cvv|cvc|otp|code)$/i;

/** 深度脱敏 payload：字符串走 redactUrl（仅当像 URL），敏感键直接删。 */
export function redactPayload(obj, depth = 0) {
  if (obj == null || depth > 4) return obj;
  if (typeof obj === "string") return /^https?:\/\//i.test(obj) ? redactUrl(obj) : obj.slice(0, 500);
  if (typeof obj !== "object") return obj;
  if (Array.isArray(obj)) return obj.slice(0, 20).map((v) => redactPayload(v, depth + 1));
  const out = {};
  for (const [k, v] of Object.entries(obj)) {
    if (SENSITIVE_KEY.test(k)) continue;
    out[k] = redactPayload(v, depth + 1);
  }
  return out;
}

export class EventBus {
  constructor({ max = MAX_EVENTS } = {}) {
    this.max = max;
    this.seq = 0;
    this.events = [];
    this.gaps = []; // 被挤掉的 seq 区间（Muse：溢出要明说历史不完整）
  }

  /**
   * 追加一条事件，返回带 seq 的事件。
   * ctx: { browserId, tabId, openerTabId, taskId, epoch } —— Muse：事件要带全上下文，才能归属。
   */
  push({ tabId = null, type = "", payload = {}, at = Date.now(), browserId = "", openerTabId = null, taskId = "", epoch = 0 } = {}) {
    this.seq += 1;
    const ev = {
      seq: this.seq, tabId, type: String(type), at, payload: redactPayload(payload),
      browserId: browserId || "", taskId: taskId || "",
      ...(openerTabId != null ? { openerTabId } : {}),
      epoch: Number(epoch) || 0,
    };
    this.events.push(ev);
    if (this.events.length > this.max) {
      const dropped = this.events.splice(0, this.events.length - this.max);
      const from = dropped[0]?.seq, to = dropped[dropped.length - 1]?.seq;
      if (from != null) {
        // 和上一段缺口连续就并成一段（别让 gaps 变成一条条碎的）
        const last = this.gaps[this.gaps.length - 1];
        if (last && last[1] + 1 === from) last[1] = to;
        else this.gaps.push([from, to]);
        if (this.gaps.length > 20) this.gaps.splice(0, this.gaps.length - 20);
      }
    }
    return ev;
  }

  /** 队列里从 sinceSeq 之后的事件（默认全部）。 */
  since(sinceSeq = 0, { tabId = null, includeGlobal = true } = {}) {
    // tabId 为 null 的是全局事件（下载等 chrome.downloads 来源），
    // 按标签查时也要带上，否则下载事件永远被默认过滤掉。
    return this.events.filter((e) => e.seq > sinceSeq
      && (tabId == null || e.tabId === tabId || (includeGlobal && e.tabId == null)));
  }

  /** 哪些 seq 区间已经从队列里被挤掉（AI 若从这些 seq 续读，就知道丢了）。 */
  gapFor(sinceSeq = 0) {
    return this.gaps.filter(([, to]) => to > sinceSeq).map(([from, to]) => ({ from, to }));
  }

  /**
   * 找第一条匹配事件。
   * types: 类型白名单（空=任意）；predicate: { urlIncludes, filenameIncludes, textIncludes }
   */
  find({ sinceSeq = 0, tabId = null, types = [], predicate = {} } = {}) {
    const typeSet = new Set((types || []).filter(Boolean));
    for (const e of this.since(sinceSeq, { tabId })) {
      if (typeSet.size && !typeSet.has(e.type)) continue;
      const p = e.payload || {};
      if (predicate.urlIncludes && !String(p.url || "").toLowerCase().includes(String(predicate.urlIncludes).toLowerCase())) continue;
      if (predicate.filenameIncludes && !String(p.filename || "").toLowerCase().includes(String(predicate.filenameIncludes).toLowerCase())) continue;
      if (predicate.textIncludes && !String(p.text || "").toLowerCase().includes(String(predicate.textIncludes).toLowerCase())) continue;
      return e;
    }
    return null;
  }

  clear() { this.events = []; }
}

/** 无状态便捷函数：在给定事件数组里找匹配项（给 background 的 wait_event 轮询用）。 */
export function findEvent(events = [], { sinceSeq = 0, types = [], predicate = {} } = {}) {
  const bus = new EventBus();
  bus.events = events.slice();
  return bus.find({ sinceSeq, types, predicate });
}

// —— 登录/验证码/支付 检测（Muse 第 5 项第 4 点）——
// 只看快照节点（interactive 视图就够）：密码框 → 登录；验证码 iframe/文案 → 验证码；卡号字段 → 支付。
const CAPTCHA_RE = /recaptcha|hcaptcha|turnstile|验证码|captcha|人机验证|请完成验证|滑动验证|拖动滑块/i;
const LOGIN_RE = /登录|登陆|sign in|log in|密码|password/i;
const PAY_RE = /卡号|信用卡|有效期|cvv|cvc|安全码|支付|付款|checkout|pay now|确认支付/i;

/**
 * 根据快照节点判断是不是卡在「需要用户亲自处理」的关口。
 * 返回 { type, prompt } 或 null。
 */
export function detectUserGate(nodes = [], ctx = {}) {
  const list = Array.isArray(nodes) ? nodes : [];
  const url = String(ctx.url || "");
  const title = String(ctx.title || "");
  const text = String(ctx.text || "").slice(0, 4000);
  const signals = [];

  // —— 多信号判定（ChatGPT 评审：不能只看一个 password 输入框或「登录」字样）——
  const passwordFields = list.filter((n) => {
    const r = String(n.role || "").toLowerCase();
    const t = `${n.name || ""} ${n.id || ""} ${n.autocomplete || ""} ${n.type || ""}`;
    return (r === "textbox" || r === "textfield" || r === "input") && /password|密码|passwd/i.test(t);
  });
  const loginButtons = list.filter((n) => /^(button|link)$/i.test(n.role || "")
    && /^(登录|登陆|sign ?in|log ?in)$/i.test(String(n.name || "").trim()));
  const isLoginUrl = /(login|signin|sign-in|auth|passport|accounts?\/)/i.test(url);
  const loginText = /登录|登陆|sign in|log in/i.test(title + " " + text);

  const captchaHit = list.find((n) => CAPTCHA_RE.test(`${n.name || ""} ${n.url || ""} ${n.role || ""}`));
  const payFields = list.filter((n) => /cc-number|cc-exp|cc-csc|credit ?card/i.test(`${n.name || ""} ${n.id || ""} ${n.autocomplete || ""}`));
  const payButtons = list.filter((n) => /^(button|link)$/i.test(n.role || "")
    && /确认支付|立即支付|去付款|pay now|checkout|place order/i.test(String(n.name || "")));

  // 1) 验证码：有明确的 captcha 文案/iframe 就够了（本身信号强）
  if (captchaHit) {
    return { type: "captcha", prompt: "页面要求人机验证（验证码/滑块）。请用户在真实 Chrome 里亲自完成，好了再告诉我。",
      evidence: [{ kind: "captcha", name: String(captchaHit.name || "").slice(0, 80) }] };
  }
  // 2) 支付：卡号字段 或（支付按钮 + 金额/订单类文案）——必须 2 个信号
  if (payFields.length || (payButtons.length && /[¥￥$]\s?\d|\d+(\.\d+)?\s?元|订单|金额|应付|合计/.test(text))) {
    return { type: "payment_required",
      prompt: "页面要求填写银行卡/支付信息。请用户在真实 Chrome 里亲自完成支付，不要把卡号/验证码发到聊天里。",
      evidence: [
        ...payFields.slice(0, 2).map((n) => ({ kind: "card_field", name: String(n.name || "").slice(0, 60) })),
        ...payButtons.slice(0, 2).map((n) => ({ kind: "pay_button", name: String(n.name || "").slice(0, 60) })),
      ] };
  }
  // 3) 登录：必须至少 2 个信号（password 输入框 + 登录按钮 / 登录 URL / 登录文案）
  const loginSignals = [];
  if (passwordFields.length) loginSignals.push({ kind: "password_field", name: String(passwordFields[0].name || "").slice(0, 60) });
  if (loginButtons.length) loginSignals.push({ kind: "login_button", name: String(loginButtons[0].name || "").slice(0, 60) });
  if (isLoginUrl) loginSignals.push({ kind: "login_url", value: url.slice(0, 120) });
  if (loginText) loginSignals.push({ kind: "login_text" });
  if (passwordFields.length >= 2 || (passwordFields.length >= 1 && loginSignals.length >= 2)) {
    return { type: "login_required",
      prompt: "页面是登录页（有密码框，且有登录按钮/登录 URL/登录文案等多重信号）。请用户在真实 Chrome 里亲自登录，好了再告诉我。",
      evidence: loginSignals.slice(0, 4) };
  }
  // 4) 只有单个信号（只有 password 框、或只有"登录"字样）→ 不认定（ChatGPT：避免误判）
  return null;
}
