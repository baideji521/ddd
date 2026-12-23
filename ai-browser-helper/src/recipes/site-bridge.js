// site-bridge：通用「网页 AI 桥接」配方（ChatGPT/DeepSeek/Grok/Gemini…）。
// 与 ai_chat 的区别：不是一次性问答，而是给外部中转（web_relay）提供
// 页面就绪等待、可靠发送、锚点切分回复抓取的原语——把踩过的坑固化进扩展。
// 全部走 Runtime.evaluate（后台 tab 也可用），返回 {ok, ...}。
import { send } from "../cdp/client.js";

async function ev(tabId, expression) {
  const r = await send(tabId, "Runtime.evaluate", { expression, returnByValue: true });
  if (r.__cdpError) return { ok: false, error: r.__cdpError };
  if (r.exceptionDetails) return { ok: false, error: r.exceptionDetails.text || "页面脚本执行异常" };
  return { ok: true, value: r.result?.value };
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// 站点默认选择器集（2026-12-19 真机实测）
export const SITE_DEFAULTS = {
  chatgpt: {
    editorList: ["#prompt-textarea", "div.ProseMirror[contenteditable='true']", "[contenteditable='true']"],
    respSel: "[data-dil-response]",
    proseSel: ".markdown-prose-text",
    sendExact: "button[data-testid='send-button']:not([disabled])",
    noise: ["重新加载回复", "Regenerate response", "朗读", "Read aloud", "分享", "Share"],
  },
  deepseek: {
    editorList: ["textarea[placeholder]", "textarea", "[contenteditable='true']"],
    // body-slice 模式：proseSel 以 @@ 开头 = 从 body 文本按哨兵切分（SPA 无稳定类名）
    respSel: "@@已思考（用时||正在思考||内容由 AI 生成",
    proseSel: "@@已思考（用时||正在思考||内容由 AI 生成",
    sendExact: ".ds-button--primary.ds-button--filled[role='button']",
    noise: ["复制", "引用", "重新生成", "分享", "朗读"],
  },
};

/**
 * wait_ready：等输入框出现（SPA 重渲染期间会暂时消失，必须等）。
 */
export async function waitReady(tabId, { selectors, timeoutMs = 20000 } = {}) {
  const sels = JSON.stringify(Array.isArray(selectors) && selectors.length ? selectors : SITE_DEFAULTS.chatgpt.editorList);
  const deadline = Date.now() + Math.min(Number(timeoutMs) || 20000, 30000);
  for (;;) {
    const r = await ev(tabId, `(() => { const s=${sels}; for(const x of s){ if(document.querySelector(x)) return true; } return false; })()`);
    if (r.ok && r.value === true) return { ok: true, ready: true };
    if (!r.ok) return r;
    if (Date.now() > deadline) return { ok: false, errorCode: "not_ready", error: "超时未出现输入框（可能未登录或结构变化）" };
    await sleep(400);
  }
}

/**
 * send_prompt：塞文本（原生 setter，支持大文本）→ 点发送键 → 确认（输入框清空为铁证）。
 * opts: { text, editorList, sendExact, genericSend }
 */
export async function sendPrompt(tabId, { text, editorList, sendExact, genericSend = false } = {}) {
  const msg = String(text || "");
  if (!msg) return { ok: false, error: "空消息" };
  const sels = JSON.stringify(Array.isArray(editorList) && editorList.length ? editorList : SITE_DEFAULTS.chatgpt.editorList);
  // 1) 找编辑器并塞文本
  const ins = await ev(tabId, `(() => {
    const sels=${sels}; let editor=null;
    for(const s of sels){ editor=document.querySelector(s); if(editor) break; }
    if(!editor) return JSON.stringify({ok:false, reason:'找不到输入框'});
    editor.focus();
    const t=${JSON.stringify(msg)};
    if(editor.tagName==='TEXTAREA'){
      const proto=HTMLTextAreaElement.prototype;
      const setter=Object.getOwnPropertyDescriptor(proto,'value')?.set;
      if(setter) setter.call(editor,t); else editor.value=t;
    } else { editor.innerHTML=''; editor.textContent=t; }
    editor.dispatchEvent(new Event('input',{bubbles:true}));
    return JSON.stringify({ok:true,len:t.length});
  })()`);
  if (!ins.ok) return ins;
  let st; try { st = JSON.parse(ins.value); } catch { st = { ok: false, reason: "注入结果解析失败" }; }
  if (!st.ok) return { ok: false, errorCode: "no_editor", error: st.reason };
  // 2) 点发送：精确选择器优先（DIV[role=button] 也算），再 generic/Enter
  const exact = sendExact || SITE_DEFAULTS.chatgpt.sendExact;
  let clicked = null;
  const cs = await ev(tabId, `(() => {
    const b=document.querySelector(${JSON.stringify(exact)});
    if(!b) return JSON.stringify({ok:false,reason:'no-exact'});
    if(String(b.className||'').includes('disabled')) return JSON.stringify({ok:false,reason:'disabled'});
    b.click(); return JSON.stringify({ok:true});
  })()`);
  if (cs.ok) { try { clicked = JSON.parse(cs.value); } catch { clicked = null; } }
  if (!clicked?.ok && genericSend) {
    // 通用：表单内最后一个可用 button / aria-label 含发送
    const gs = await ev(tabId, `(() => {
      let b=document.querySelector('button[data-testid="send-button"]:not([disabled])');
      if(!b){ const fb=[...document.querySelectorAll('form button:not([disabled]), [role="button"]:not([disabled])')].filter(x=>x.querySelector('svg')); if(fb.length) b=fb[fb.length-1]; }
      if(!b) return JSON.stringify({ok:false,reason:'no-generic'});
      b.click(); return JSON.stringify({ok:true});
    })()`);
    if (gs.ok) { try { clicked = JSON.parse(gs.value); } catch { clicked = null; } }
  }
  // 3) 确认：输入框清空（15s）
  const deadline = Date.now() + 15000;
  for (;;) {
    const ck = await ev(tabId, `(() => {
      const sels=${sels}; let e=null;
      for(const s of sels){ e=document.querySelector(s); if(e) break; }
      if(!e) return true;
      const v=(e.value!==undefined?e.value:e.innerText)||'';
      return v.trim()==='';
    })()`);
    if (ck.ok && ck.value === true) return { ok: true, accepted: true, via: clicked?.ok ? "button" : "enter-fallback" };
    if (Date.now() > deadline) return { ok: false, errorCode: "not_accepted", error: "发送未确认：输入框未清空" };
    await sleep(300);
  }
}

/**
 * read_answer：抓最后一条回复。
 * - 普通模式：respSel 容器 + proseSel 正文拼接；
 * - @@ 模式（body-slice）：anchor 切掉用户消息块，取锚点后文本，再用哨兵 lastIndexOf 截掉尾部标记；
 * - noise 剔除尾部按钮杂质。
 */
export async function readAnswer(tabId, { respSel, proseSel, anchor, noise } = {}) {
  const rs = JSON.stringify(respSel || SITE_DEFAULTS.chatgpt.respSel);
  const ps = JSON.stringify(proseSel || SITE_DEFAULTS.chatgpt.proseSel);
  const an = JSON.stringify(String(anchor || ""));
  const nz = JSON.stringify(Array.isArray(noise) ? noise : SITE_DEFAULTS.chatgpt.noise);
  const r = await ev(tabId, `(() => {
    const respSel=${rs}, proseSel=${ps}, ANCHOR=${an}, NOISE=${nz};
    const bt=document.body.innerText||'';
    let bodyTail='';
    if(ANCHOR){ const ai=bt.lastIndexOf(ANCHOR); if(ai>=0) bodyTail=bt.slice(ai+ANCHOR.length); }
    if(proseSel.startsWith('@@')){
      const parts=proseSel.slice(2).split('||');
      let text=(bodyTail||bt).trim();
      for(const p of parts){ const i=text.lastIndexOf(p); if(i>0){ text=text.slice(0,i).trim(); break } }
      const streaming=/正在思考|生成中/.test(bodyTail||bt);
      return JSON.stringify({text,streaming,len:text.length,source:'body-slice'});
    }
    const all=[...document.querySelectorAll(respSel)];
    const nodes=[...document.querySelectorAll(proseSel)];
    let last=null; for(let i=nodes.length-1;i>=0;i--){ const s=(nodes[i].innerText||'').trim(); if(s){last=nodes[i];break} }
    const resp=all.length?all[all.length-1]:null;
    let text='', source='none';
    if(resp||last){
      if(respSel===proseSel&&last){ text=(last.innerText||'').trim(); source='direct'; }
      else if(resp){
        const proses=resp.querySelectorAll(proseSel);
        if(proses.length){ text=[...proses].map(p=>p.innerText||'').join('\\n').trim(); source='container'; }
        else { text=(resp.innerText||'').trim(); source='container-inner'; }
      }
    }
    if(!text){
      const g=document.querySelectorAll(proseSel);
      if(g.length){ text=(g[g.length-1].innerText||'').trim(); source='global-fallback'; }
    }
    for(const n of NOISE){ const i=text.lastIndexOf(n); if(i>=0&&i>text.length-n.length-30) text=text.slice(0,i).trim(); }
    const streaming=[...document.querySelectorAll('button,[role=button]')].some(b=>{
      const s=(b.getAttribute('aria-label')||'')+' '+(b.getAttribute('data-testid')||'')+' '+(b.innerText||'');
      return /停止|stop|取消/i.test(s)&&!b.disabled;
    });
    return JSON.stringify({text,streaming,len:text.length,source,respCount:all.length});
  })()`);
  if (!r.ok) return r;
  try { return { ok: true, ...(JSON.parse(r.value) || {}) }; }
  catch { return { ok: false, error: "抓取结果解析失败" }; }
}

/**
 * chat_state：消息计数 + 是否生成中（用于基线与确认）。
 */
export async function chatState(tabId, { respSel } = {}) {
  const rs = JSON.stringify(respSel || SITE_DEFAULTS.chatgpt.respSel);
  const r = await ev(tabId, `(() => {
    const sel=${rs};
    const assistants=sel.startsWith('@@')?((document.body.innerText||'').match(/正在思考|已思考/g)||[]).length:document.querySelectorAll(sel).length;
    const stop=[...document.querySelectorAll('button,[role=button]')].some(b=>{
      const s=(b.getAttribute('aria-label')||'')+' '+(b.getAttribute('data-testid')||'')+' '+(b.innerText||'');
      return /停止|stop|取消/i.test(s)&&!b.disabled;
    });
    return JSON.stringify({assistants,generating:stop});
  })()`);
  if (!r.ok) return r;
  try { return { ok: true, ...(JSON.parse(r.value) || {}) }; }
  catch { return { ok: false, error: "状态解析失败" }; }
}
