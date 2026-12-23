// ai_chat：用站点配方在 Gemini/DeepSeek 发消息（可带文件）并取回回答 JSON。
// 底层走 CDP Runtime.evaluate；发送键由配方管理，不由 AI 自由选择（防点错）。
import { send } from "../cdp/client.js";
import gemini from "./gemini.js";
import deepseek from "./deepseek.js";
import { extractJson } from "./extract-json.js";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const recipeFor = (p) => (String(p).toLowerCase() === "deepseek" ? deepseek : gemini);

export const PROVIDER_HOSTS = { gemini: "gemini.google.com", deepseek: "chat.deepseek.com" };
export const PROVIDER_HOME = { gemini: "https://gemini.google.com/app", deepseek: "https://chat.deepseek.com/" };

/** 纯函数：在标签列表里找 provider 对应的标签；找不到返回 null，绝不退回活动标签。 */
export function providerTab(provider, tabs) {
  const host = PROVIDER_HOSTS[String(provider || "gemini").toLowerCase()] || PROVIDER_HOSTS.gemini;
  return (tabs || []).find((t) => {
    try { return new URL(t.url || "").hostname === host; } catch { return false; }
  }) || null;
}

export function isProviderUrl(provider, url) {
  const host = PROVIDER_HOSTS[String(provider || "gemini").toLowerCase()] || PROVIDER_HOSTS.gemini;
  try { return new URL(url || "").hostname === host; } catch { return false; }
}

async function evalJs(tabId, expression) {
  const r = await send(tabId, "Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (r.__cdpError) throw new Error(r.__cdpError);
  if (r.exceptionDetails) throw new Error((r.exceptionDetails.exception?.description || r.exceptionDetails.text || '页面脚本执行异常').slice(0,400));
  return r.result?.value;
}

// 在页面里执行：找输入框、塞文本、塞文件（paste/drop）、点配方的发送键。
async function composeAndSend(tabId, recipe, message, files, pickIndex) {
  const expr = `(() => {
    const editors = ${JSON.stringify(recipe.editors)};
    const sends = ${JSON.stringify(recipe.sends)};
    const skip = ${JSON.stringify(recipe.sendSkip)};
    const message = ${JSON.stringify(message)};
    const files = ${JSON.stringify(files || [])};
    const pickIndex = ${Number.isInteger(pickIndex) ? pickIndex : -1};
    const q = (sels) => { for (const s of sels) { const e = document.querySelector(s); if (e) return e; } return null; };
    const editor = q(editors);
    if (!editor) return { ok:false, error:'找不到输入框（可能没登录或结构变了）' };
    editor.focus();

    // 文件：用带 files 的 DataTransfer 派 paste（Gemini 实测有效），DeepSeek 用 drop
    let attached = 0;
    for (const f of files) {
      const dt = new DataTransfer();
      const bytes = new TextEncoder().encode(f.text || '');
      dt.items.add(new File([bytes], f.name, { type:'text/plain' }));
      if (${JSON.stringify(recipe.attachMode)} === 'paste') {
        editor.dispatchEvent(new ClipboardEvent('paste', { bubbles:true, cancelable:true, clipboardData:dt }));
      } else {
        editor.dispatchEvent(new DragEvent('drop', { bubbles:true, cancelable:true, dataTransfer:dt }));
      }
      attached++;
    }

    // 文本：React/Angular 受控输入框用原生 setter
    if (editor.tagName === 'TEXTAREA') {
      const native = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(editor),'value')?.set
        || Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value')?.set;
      if (native) native.call(editor, message); else editor.value = message;
    } else {
      // Lexical(Gemini): textContent/execCommand不落字, beforeinput insertText才落
      document.execCommand('selectAll',false,null);
      if(!document.execCommand('insertText',false,message) || !editor.textContent.includes(message.slice(0,20))) {
        editor.dispatchEvent(new InputEvent('beforeinput',{bubbles:true,cancelable:true,inputType:'insertText',data:message}));
        if(!editor.textContent.includes(message.slice(0,20))) editor.textContent = message;
      }
    }
    editor.dispatchEvent(new Event('input', { bubbles:true }));

    // 发送键：先认配方选择器；找不到就返回候选按钮列表（含文本/aria/位置），
    // 让上层 AI 自己选（Grok 建议：不直接报「找不到」）
    const skipRe = new RegExp(skip, 'i');
    let btn = null;
    for (const s of sends) { btn = document.querySelector(s); if (btn) break; }
    if(!btn) btn=document.querySelector('button[aria-label*="发送"],button[aria-label*="Send"]');
    if (btn && (skipRe.test(btn.getAttribute('aria-label')||'') || skipRe.test(String(btn.className||'')))) btn = null;
    if (!btn) {
      // 候选打分：文本/aria 匹配 + 输入框附近 + 位置兜底
      const cands = [];
      const seen = new Set();
      const add = (el, score, why) => {
        if (!el || seen.has(el) || cands.length >= 12) return;
        const r = el.getBoundingClientRect();
        if (r.width < 5 || r.height < 5) return;
        const label = (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().slice(0, 30);
        const cls = String(el.className || '').slice(0, 40);
        if (skipRe.test(label) || skipRe.test(cls)) return;
        seen.add(el);
        cands.push({ score, why, tag: el.tagName, label, aria: el.getAttribute('aria-label') || '',
          cls, rect: { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) } });
      };
      // 策略1：文本 / aria 强匹配
      document.querySelectorAll('button, [role="button"], input[type="submit"]').forEach(el => {
        const t = (el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || '').trim();
        if (/发送|提交|send|submit|回复|post/i.test(t)) add(el, 90, 'text/aria');
      });
      // 策略2：输入框所在表单里的按钮
      const form = editor.closest('form');
      if (form) form.querySelectorAll('button, [role="button"]').forEach(el => add(el, 70, 'in-form'));
      // 策略3：输入框往上 3 层范围内的按钮
      let p = editor.parentElement;
      for (let i = 0; i < 3 && p; i += 1) {
        p.querySelectorAll('button, [role="button"]').forEach(el => add(el, 50 - i * 10, 'near-editor'));
        p = p.parentElement;
      }
      // 策略4：位于右下角（很多站点的发送键在那儿，图标无文字）
      document.querySelectorAll('button, [role="button"]').forEach(el => {
        const r = el.getBoundingClientRect();
        if (r.width < 5 || r.height < 5) return;
        if (r.bottom > innerHeight - 140 && r.right > innerWidth - 140) add(el, 30, 'bottom-right');
      });
      cands.sort((a, b) => b.score - a.score);
      // AI 已经把候选里的小票号选好了：点它
      if (pickIndex >= 0 && pickIndex < cands.length) {
        const chosen = cands[pickIndex];
        const all = [...document.querySelectorAll('button, [role="button"]')]
          .filter(el => {
            const r = el.getBoundingClientRect();
            return Math.round(r.x) === chosen.rect.x && Math.round(r.y) === chosen.rect.y;
          });
        if (!all.length) return { ok: false, attached, error: 'pickIndex 对应的按钮已经不见了，请重新调用' };
        all[0].click();
        return { ok: true, attached, usedCandidate: pickIndex, clicked: chosen.tag };
      }
      return { ok: false, attached, needPick: true,
        error: '没找到可用的发送键（配方选择器没命中）。下面是候选按钮，带 pickIndex 重调就能点它。',
        candidates: cands };
    }
    btn.click();
    return { ok:true, attached, clicked: btn.tagName + '.' + String(btn.className||'').slice(0,40) };
  })()`;
  let r = await evalJs(tabId, expr);
  for (let i=0;i<6 && r && !r.ok && r.needPick;i++){ await sleep(150); r = await evalJs(tabId, expr); }
  return r;
}

async function readAnswer(tabId, recipe) {
  const expr = `(() => {
    const sels = ${JSON.stringify(recipe.answers)};
    const marks = ${String(recipe.stopMarks)};
    let node = null;
    for (const s of sels) {
      const all = [...document.querySelectorAll(s)];
      if (all.length) { node = all[all.length-1]; break; }
    }
    const text = node ? (node.innerText || node.textContent || '') : (document.body?.innerText || '');
    const stopped = (document.body?.innerText || '').match(marks)?.length || 0;
    const streaming = [...document.querySelectorAll("button,[role='button']")].some(b =>
      /stop|停止|取消生成/i.test((b.getAttribute('aria-label')||'')+(b.getAttribute('title')||'')) && !b.disabled);
    return { text, stopped, streaming, len: text.length };
  })()`;
  return evalJs(tabId, expr);
}

export async function aiChat(tabId, { provider, message, files, timeoutMs = 600000, pickIndex }) {
  const recipe = recipeFor(provider);
  const composed = await composeAndSend(tabId, recipe, message, files, pickIndex);
  if (!composed.ok) return { ok: false, ...composed };
  const deadline = Date.now() + Math.min(timeoutMs, 600000);
  let last = "";
  let stable = 0;
  let sawStreaming = false;
  while (Date.now() < deadline) {
    await sleep(1500);
    const snap = await readAnswer(tabId, recipe);
    if (snap.streaming) sawStreaming = true;
    const json = extractJson(snap.text);
    if (json) {
      if (snap.text === last && !snap.streaming) {
        return { ok: true, provider: recipe.label, text: snap.text.slice(0, 20000), json };
      }
      last = snap.text;
      stable = Date.now();
    } else {
      // 没 JSON 时文字稳定够久就停：见过停止键用 1.5s，否则 8s
      if (snap.text && snap.text === last && !snap.streaming && (Date.now() - stable) > (sawStreaming ? 1500 : 8000)) {
        return { ok: false, error: "回答里没有可解析的 JSON", text: snap.text.slice(0, 20000) };
      }
      if (snap.text !== last) { last = snap.text; stable = Date.now(); }
    }
  }
  return { ok: false, error: "等待回答超时（10 分钟）" };
}
