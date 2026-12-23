// evaluate 安全开关：默认关；开了以后还受域名白名单 + 危险 API 黑名单约束。
// Grok 建议：enabled / allowedOrigins / blockedAPIs / 结果截断。
import { send } from "./client.js";

const BLOCKED_API = /(?:\b(?:fetch|XMLHttpRequest|WebSocket|eval|Function|import|indexedDB|localStorage|sessionStorage|document\.cookie)\b|(?:\bimport\s*\())/i;
const MAX_RESULT = 50000;

function cfg() {
  // 扩展没有 process.env，用一个可注入的全局覆盖（MCP server 侧通过命令参数传 origin，
  // 开关本身在服务端用 ABH_ENABLE_EVALUATE 控制注册）。
  const e = globalThis.__abhEvalEnv || {};
  return {
    enabled: e.enabled === true || e.enabled === "1",
    allowed: String(e.allowedOrigins || "")
      .split(",").map((x) => x.trim().toLowerCase()).filter(Boolean),
  };
}

/** 查当前 evaluate 配置（给 popup / 工具显示）。 */
export function evaluateConfig() {
  const c = cfg();
  return { enabled: c.enabled, allowedOrigins: c.allowed, allowAll: c.allowed.includes("*") };
}

/** 校验某个 origin 是否被允许。 */
export function originAllowed(origin) {
  const c = cfg();
  if (!c.enabled) return false;
  if (c.allowed.includes("*")) return true;
  if (!c.allowed.length) return false;   // 空白名单 = 不允许任何域名
  const h = String(origin || "").toLowerCase();
  return c.allowed.some((x) => h === x || h.endsWith("." + x.replace(/^\./, "")));
}

/** 危险 API 黑名单检查。 */
export function expressionAllowed(expr) {
  const s = String(expr || "");
  return !BLOCKED_API.test(s);
}

/**
 * 在页面执行 JS（带白名单 + 黑名单 + 结果截断）。
 * 底层用 Runtime.evaluate；用 contextId 可限定 frame（可选）。
 */
export async function evaluate(tabId, { expression, origin = "", contextId } = {}) {
  const conf = cfg();
  if (!conf.enabled) return { ok: false, error: "evaluate 已关闭（设 ABH_ENABLE_EVALUATE=1 开启）" };
  if (!originAllowed(origin)) {
    return { ok: false, error: `域名不在 evaluate 白名单：${origin || "(空)"}（白名单 ${conf.allowed.join(",") || "空"}）` };
  }
  if (!expressionAllowed(expression)) {
    return { ok: false, error: "表达式用到了被禁止的 API（fetch/XHR/eval/localStorage/cookie 等）" };
  }
  const params = { expression: String(expression), returnByValue: true, awaitPromise: false };
  if (contextId != null) params.contextId = contextId;
  const r = await send(tabId, "Runtime.evaluate", params);
  if (r.__cdpError) return { ok: false, error: r.__cdpError };
  if (r.exceptionDetails) {
    return { ok: false, error: r.exceptionDetails.text || "页面脚本抛异常" };
  }
  let value = r.result?.value;
  // 结果截断：防止大对象撑爆 MCP 通道
  let text = typeof value === "string" ? value : JSON.stringify(value ?? null);
  let truncated = false;
  if (text && text.length > MAX_RESULT) { text = text.slice(0, MAX_RESULT); truncated = true; }
  return { ok: true, value, text: text ?? "", truncated, length: text?.length || 0 };
}
