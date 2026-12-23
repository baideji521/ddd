// 网页 AI 逐字流式输出（终端）
// 复用了 ai-chat 的站点配方选择器，但不等"稳定后一次性返回"，而是高频轮询答案节点，
// 只把「比上次多出来的文字」打印到 stdout —— 终端里就是逐字蹦出来的效果。
//
// 用法（需先停掉 Cherry 的 ai-browser-helper MCP 进程以释放 17601，脚本自己会起一个直连 server）：
//   node mcp-bridge/stream-ai.mjs deepseek "你的问题"
//   node mcp-bridge/stream-ai.mjs gemini   "你的问题"
//   node mcp-bridge/stream-ai.mjs          "你的问题"   # 默认用第一个已登录 AI tab
// 可选第 3 参：超时毫秒（默认 180000）。
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import path from "node:path";
import { fileURLToPath } from "node:url";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: [path.join(HERE, "index.js")],
});
const c = new Client({ name: "stream-ai", version: "1.0.0" });
await c.connect(transport);

const T = (r) => (r?.content || []).filter((x) => x.type === "text").map((x) => x.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return { raw: String(s).slice(0, 200) }; } };
const call = (n, a = {}) => c.callTool({ name: n, arguments: a }).then(T).then(J);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// 站点配方（选择器 + 发送方式），来自 src/recipes/*
const RECIPES = {
  deepseek: {
    label: "DeepSeek",
    match: /chat\.deepseek\.com/,
    editors: ["textarea", "[contenteditable='true']"],
    answers: [".ds-markdown", "[class*='ds-markdown']", "[class*='ds-message']"],
    sends: [".ds-button--primary.ds-button--filled"],
    stopRe: "停止|stop",
  },
  gemini: {
    label: "Gemini",
    match: /gemini\.google\.com/,
    editors: ["rich-textarea div[contenteditable='true']", "div.ql-editor[contenteditable='true']", "[contenteditable='true']"],
    answers: ["message-content.model-response-text", ".model-response-text", ".markdown"],
    sends: ["button[aria-label*='发送']", "button[mattooltip*='发送']", "button[aria-label*='Send']"],
    stopRe: "停止|stop",
  },
  chatgpt: {
    label: "ChatGPT",
    match: /chatgpt\.com/,
    editors: ["#prompt-textarea", "[contenteditable='true']"],
    answers: [".markdown", "[data-message-author-role='assistant'] .markdown"],
    sends: ["button[data-testid='send-button']", "button[aria-label*='Send']"],
    stopMarks: /停止生成|Stop generating/i,
    stopRe: "停止|stop",
  },
  grok: {
    label: "Grok",
    match: /grok\.com/,
    editors: ["textarea", "[contenteditable='true']"],
    answers: ["[class*='message-content']", ".markdown"],
    sends: ["button[aria-label*='Send']", "button[data-testid*='send']"],
    stopRe: "停止|stop",
  },
};

// 等扩展连上，拿 browserId
let bid = null;
for (let i = 0; i < 60; i++) {
  const b = await call("browsers", {});
  if (b?.browsers?.length) { bid = b.browsers[0].browserId; break; }
  await sleep(1000);
}
if (!bid) { console.error("扩展没连上（60s）"); await c.close(); process.exit(1); }

const args = process.argv.slice(2);
const argProvider = (args[0] && RECIPES[args[0].toLowerCase()]) ? args.shift().toLowerCase() : null;
const message = args[0] || "你好，请做个自我介绍。";
const timeoutMs = Number(args[1]) || 180000;

// 选 tab
const tabs = await call("tabs", { browserId: bid });
const list = tabs.tabs || [];
let provider = argProvider;
let tab = null;
if (provider) {
  tab = list.find((x) => RECIPES[provider].match.test(x.url || ""));
} else {
  for (const [k, r] of Object.entries(RECIPES)) {
    tab = list.find((x) => r.match.test(x.url || ""));
    if (tab) { provider = k; break; }
  }
}
if (!tab || !provider) {
  console.error("找不到已登录的 AI 标签页；可用：", Object.keys(RECIPES).join(", "));
  console.error("当前标签：", (list || []).map((x) => x.url).join("\n"));
  await c.close(); process.exit(1);
}
const tabId = tab.id;
const R = RECIPES[provider];
const evalJs = (expression) => call("cdp", { browserId: bid, tabId, method: "Runtime.evaluate", params: { expression, returnByValue: true } })
  .then((r) => String(r?.result?.result?.value ?? r?.result?.value ?? ""));

console.error(`[${R.label}] tab=${tabId} 提问：${message}`);

// —— 发送：原生 setter 塞文本 + input 事件 + 点发送按钮 ——
const sendExpr = `(() => {
  const editors = ${JSON.stringify(R.editors)};
  const sends = ${JSON.stringify(R.sends)};
  const q = (sels) => { for (const s of sels) { const e = document.querySelector(s); if (e) return e; } return null; };
  const editor = q(editors);
  if (!editor) return JSON.stringify({ok:false, error:'找不到输入框'});
  editor.focus();
  const proto = editor.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLElement.prototype;
  const setter = Object.getOwnPropertyDescriptor(proto, editor.tagName === 'TEXTAREA' ? 'value' : 'innerText')?.set;
  if (editor.tagName === 'TEXTAREA' && setter) setter.call(editor, ${JSON.stringify(message)});
  else editor.innerText = ${JSON.stringify(message)};
  editor.dispatchEvent(new Event('input', { bubbles: true }));
  let btn = q(sends);
  if (!btn) return JSON.stringify({ ok:false, error:'找不到发送按钮', editors: editors.join(',') });
  btn.click();
  return JSON.stringify({ ok:true });
})()`;
const sent = J(await evalJs(sendExpr));
if (!sent.ok) { console.error("发送失败:", sent.error); await c.close(); process.exit(1); }
console.error("[已发送，开始流式接收…]");

// —— 流式读：高频轮询答案节点，只打印新增部分 ——
const readExpr = `(() => {
  const sels = ${JSON.stringify(R.answers)};
  let node = null;
  for (const s of sels) {
    const all = [...document.querySelectorAll(s)];
    if (all.length) { node = all[all.length-1]; break; }
  }
  const text = node ? (node.innerText || node.textContent || '') : '';
  const streaming = [...document.querySelectorAll('button,[role=button]')].some(b =>
    /${R.stopRe}/i.test((b.getAttribute('aria-label')||'')+(b.getAttribute('title')||'')+(b.innerText||'')) && !b.disabled);
  return JSON.stringify({ text, streaming, len: text.length });
})()`;

const deadline = Date.now() + timeoutMs;
let printed = 0;          // 已打印到第几个字符
let lastLen = -1;
let stableTicks = 0;
let sawStream = false;
process.stdout.write("\n");
while (Date.now() < deadline) {
  const snap = J(await evalJs(readExpr));
  const text = String(snap.text || "");
  if (snap.streaming) sawStream = true;
  if (text.length > printed) {
    process.stdout.write(text.slice(printed));
    printed = text.length;
  }
  // 终止条件：出现过生成中状态、现在停止键消失、文字长度连续几次不变
  if (text.length === lastLen && !snap.streaming) stableTicks++;
  else stableTicks = 0;
  lastLen = text.length;
  if (stableTicks >= (sawStream ? 5 : 20) && printed > 0) break;
  await sleep(250);
}
process.stdout.write("\n\n[完成]\n");
await c.close();
