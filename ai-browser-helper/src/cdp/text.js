// 一次拿页面全文（解决「读长回复要翻十几页快照」的低效问题）。
// 直接 Runtime.evaluate 取 innerText，一次返回，可选分段。
import { send } from "./client.js";

export async function pageText(tabId, { maxLength = 20000, selector = "" } = {}) {
  const sel = JSON.stringify(String(selector || ""));
  const r = await send(tabId, "Runtime.evaluate", {
    expression: `(() => {
      const root = ${sel || "null"} ? document.querySelector(${sel}) : document.body;
      if (!root) return { ok: false, error: "找不到元素" };
      const text = (root.innerText || root.textContent || "").replace(/\\n{3,}/g, "\\n\\n").trim();
      return { ok: true, length: text.length, text };
    })()`,
    returnByValue: true,
  });
  if (r.__cdpError) return { ok: false, error: r.__cdpError };
  const v = r.result?.value;
  if (!v?.ok) return v || { ok: false, error: "取不到页面文本" };
  const full = String(v.text || "");
  const cap = Number(maxLength) > 0 ? Number(maxLength) : 20000;
  return {
    ok: true, length: full.length, returned: Math.min(full.length, cap),
    truncated: full.length > cap, text: full.slice(0, cap),
  };
}
