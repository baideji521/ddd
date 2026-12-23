// 动作层：按快照编号操作元素，并在操作前后做校验/复核（防点错）。
import { send } from "./client.js";
import { nodeAt, sumFrameOffsets } from "./snapshot.js";
import { markPressed, markReleased, markNeedsRelease } from "./input-state.js";

// 危险按钮分级（参考 Taiizor/browser-mcp 的 high-risk confirmation）
// 高危：不可逆的花钱/删除类；需确认：发送/提交类（可能对外发内容）
const HIGH_RISK = /付款|支付|购买|下单|提交订单|确认订单|立即购买|立即下单|转账|充值|提现|删除账号|注销|退订|解绑|pay|purchase|delete account|checkout|place order|buy now/i;
const CONFIRM = /发送|提交|发布|转发|删除|移除|清空|重置|退出|发帖|send|submit|publish|delete|remove|clear|reset|logout/i;
const DANGEROUS = CONFIRM; // 兼容旧名
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// —— 上下文特征（Grok/ChatGPT 建议：光靠词表不够，还得看按钮旁边的语境）——
const AMOUNT_RE = /[¥￥$]\s?\d|\d+(\.\d+)?\s?元|订单号|订单金额|应付|合计|共\s?\d+\s?件/;
const DANGER_CLASS_RE = /pay|buy|submit|confirm|danger|delete|checkout|order/i;
const SAFE_HINT_RE = /取消|返回|关闭|上一步|cancel|back|close|search|搜索/i;
const SENSITIVE_HOST_RE = /(pay|bank|alipay|tenpay|wallet|checkout|order)/i;

/**
 * 补充分级：词表没命中时，用上下文再判一次。
 * 返回 { level, reasons } 或 null（不危险）。
 */
export function contextualRisk({ name = "", id = "", className = "", inForm = false,
  formText = "", host = "", type = "" } = {}) {
  const label = `${name} ${id} ${className}`;
  const reasons = [];

  // 明确的安全词（取消/关闭这类）直接放行，不误伤
  if (SAFE_HINT_RE.test(String(name || ""))) return null;

  // 1. 高危词表
  if (HIGH_RISK.test(String(name || ""))) reasons.push("词表:高危");
  // 2. 需确认词表
  if (CONFIRM.test(String(name || ""))) reasons.push("词表:需确认");
  // 3. class/id 带 pay/buy/submit/danger 这类语义
  if (DANGER_CLASS_RE.test(label)) reasons.push("类名:危险");
  // 4. 表单提交按钮（type=submit 或在 form 里）
  if (type === "submit") reasons.push("表单提交按钮");
  // 5. 上下文里出现金额 / 订单号
  if (AMOUNT_RE.test(String(formText || ""))) reasons.push("上下文:金额/订单");
  // 6. 高危域名 + 后 4 项任一
  if (SENSITIVE_HOST_RE.test(String(host || "")) && reasons.length) reasons.push("敏感域名");

  if (!reasons.length) return null;

  // 分级：金额/订单/高危词/敏感域名+任一 → high；其余 → confirm
  const isHigh = reasons.some((r) => r === "词表:高危" || r === "上下文:金额/订单" || r === "敏感域名");
  return { level: isHigh ? "high" : "confirm", reasons };
}

// 用 backendNodeId 取元素在「视口」里的中心坐标（Input.dispatchMouseEvent 要的是视口坐标，
// 不是文档坐标；页滚过之后 getBoxModel 的文档坐标会错位，所以先 scrollIntoView 再拿 rect）。
// iframe 元素坐标换算：元素在自己 frame 里的视口坐标 + 每层 iframe 内容区
// 在父视口里的原点，逐层累加到主视口。Input.dispatchMouseEvent 只认主视口坐标，
// 不加偏移就会点到 iframe 左上角附近的错位置（cookie 弹窗/支付框最常见）。
async function frameViewportOffsets(tabId, node) {
  const offsets = [];
  for (const link of (node.frameChain || [])) {
    const parentSession = link.parentSessionId || null;
    try {
      const owner = await send(tabId, "DOM.getFrameOwner", { frameId: link.frameId },
        { sessionId: parentSession });
      const backend = owner?.backendNodeId;
      if (!backend) return null;
      const r = await send(tabId, "DOM.resolveNode", { backendNodeId: backend },
        { sessionId: parentSession });
      const objId = r.object?.objectId;
      if (!objId) return null;
      const rectR = await send(tabId, "Runtime.callFunctionOn", {
        objectId: objId,
        functionDeclaration: `function(){
          try { this.scrollIntoView({ block: 'center', inline: 'center' }); } catch {}
          const b = this.getBoundingClientRect();
          // 缩放：iframe 自身或祖先被 transform: scale() 时，内容坐标要乘这个比例（Grok #4）
          let s = 1;
          try {
            const cs = getComputedStyle(this);
            const m = cs.transform && cs.transform !== 'none' ? new DOMMatrixReadOnly(cs.transform) : null;
            if (m) s = Math.sqrt(Math.abs(m.a * m.d - m.b * m.c)) || 1;
            // clientWidth 是缩放前的 CSS 像素；getBoundingClientRect().width 是缩放后
            if (this.clientWidth > 0 && b.width > 0) s = (b.width / this.clientWidth) || s;
          } catch {}
          return { x: b.left + (this.clientLeft || 0), y: b.top + (this.clientTop || 0),
                   w: b.width, h: b.height, s: Number.isFinite(s) && s > 0 ? s : 1 };
        }`,
        returnByValue: true,
      }, { sessionId: parentSession });
      const v = rectR.result?.value;
      if (!v || !(v.w > 1) || !(v.h > 1)) return null;
      offsets.push({ x: Number(v.x) || 0, y: Number(v.y) || 0, s: Number(v.s) || 1 });
    } catch { return null; }
  }
  return offsets;
}

// 主文档遮挡复核（iframe 场景）：最终落点上最顶层若不是 iframe 本身/其容器，
// 说明有浮层盖在 iframe 上面，点了会点到浮层。
async function mainOccluded(tabId, x, y) {
  try {
    const r = await send(tabId, "Runtime.evaluate", {
      expression: `(() => { const t = document.elementFromPoint(${x}, ${y});
        if (!t) return true;
        return !(t.tagName === 'IFRAME' || t.querySelector?.('iframe')); })()`,
      returnByValue: true,
    });
    return Boolean(r.result?.value);
  } catch { return false; }
}

// 用 backendNodeId 取元素在「主视口」里的中心坐标。
// 元素可能在跨 origin iframe 里：resolve/callFunctionOn 必须走它自己的 sessionId，
// 坐标再加 iframe 偏移链；同进程 iframe 走主会话，偏移链同样适用。
// Grok 评审 #4：点前 hit-test —— 用「元素自己 frame 的视口坐标」做 elementFromPoint，
// 看那个点是命中目标自己 / 它的子元素，还是别的元素（遮挡或坐标算偏）。
// 注意：只在该 frame 的坐标里判（不需要外层偏移，偏移只影响主文档的 Input 注入）。
async function hitTestInFrame(tabId, node, relX, relY) {
  try {
    const sessionId = node.sessionId || null;
    // 用目标元素自己的对象引用来比（比 tagName 稳）
    const r = await send(tabId, "DOM.resolveNode", { backendNodeId: node.backendNodeId }, { sessionId });
    const objId = r?.object?.objectId;
    if (!objId) return { ok: true, skipped: true };
    const chk = await send(tabId, "Runtime.callFunctionOn", {
      objectId: objId,
      functionDeclaration: `function(x, y) {
        const top = document.elementFromPoint(x, y);
        if (!top) return { hit: false, why: "no_element_at_point" };
        if (top === this || this.contains(top) || top.contains(this)) return { hit: true };
        return { hit: false, why: "top_is_other",
          other: (top.tagName || "") + (top.id ? "#" + top.id : "") };
      }`,
      arguments: [{ value: relX }, { value: relY }],
      returnByValue: true,
    }, { sessionId });
    if (chk.__cdpError) return { ok: true, skipped: true };
    const v = chk.result?.value || {};
    if (v.hit) return { ok: true };
    return { ok: false, why: v.why, reason: v.why === "no_element_at_point" ? "点位下没有元素（坐标超视口）" : `点位下是 ${v.other || "别的元素"}` };
  } catch { return { ok: true, skipped: true }; }
}

async function resolveElement(tabId, node) {
  const backendNodeId = node.backendNodeId;
  const sessionId = node.sessionId || null;
  const r = await send(tabId, "DOM.resolveNode", { backendNodeId }, { sessionId });
  if (r.__cdpError) return { error: r.__cdpError };
  const objId = r.object?.objectId;
  if (!objId) return { error: "元素已不在页面上（快照可能已过期，请重新 snapshot）", stale: true };

  const rectR = await send(tabId, "Runtime.callFunctionOn", {
    objectId: objId,
    functionDeclaration: `function(){
      // 无障碍树里的 StaticText 常是文本片段/无尺寸节点（仙宫云「开机」就是 div 伪装按钮）。
      // 解析出来的对象若不是真实元素、或没有尺寸，就逐层找最小的有尺寸父元素来算坐标，
      // 最多上溯 3 层，避免点到整页容器中心。身份复核仍用文本，防止点错。
      let el = this;
      let fallback = false;
      if (el && el.nodeType === 3) { el = el.parentElement; fallback = true; }
      while (el && typeof el.getBoundingClientRect !== 'function') { el = el.parentElement; fallback = true; }
      if (!el) return { x:0, y:0, w:0, h:0, visible:false, occluded:true, identity:'', textNodeFallback:true };
      try { el.scrollIntoView({ block: 'center', inline: 'center' }); } catch {}
      let b = el.getBoundingClientRect();
      let hops = 0;
      while ((b.width <= 1 || b.height <= 1) && el.parentElement && hops < 3) {
        el = el.parentElement; b = el.getBoundingClientRect(); fallback = true; hops++;
      }
      const style = getComputedStyle(el);
      const visible = b.width > 1 && b.height > 1 && style.visibility !== 'hidden'
        && style.display !== 'none' && style.opacity !== '0';
      const cx = b.left + b.width / 2;
      const cy = b.top + b.height / 2;
      let occluded = false;
      try {
        const top = document.elementFromPoint(cx, cy);
        if (top && top !== el && !el.contains(top) && !top.contains(el)) occluded = true;
      } catch {}
      const form = el.closest ? el.closest('form') : null;
      const formText = form ? (form.innerText || '').slice(0, 500) : '';
      const labelText = el.labels ? Array.from(el.labels).map(l => l.innerText || '').join(' ') : '';
      const identity = [el.getAttribute?.('aria-label'), labelText, el.innerText, el.value,
        el.getAttribute?.('name'), el.getAttribute?.('placeholder'), el.title, el.id, el.alt, el.getAttribute?.('src')]
        .filter(Boolean).join(' ').replace(/\s+/g, ' ').trim().slice(0, 200);
      return { x: cx, y: cy, w: b.width, h: b.height, visible, occluded, identity,
               vw: innerWidth, vh: innerHeight, textNodeFallback: fallback,
               id: el.id || '', className: String(el.className || '').slice(0, 120),
               type: el.getAttribute ? (el.getAttribute('type') || '') : '',
               inForm: Boolean(form), formText, host: location.hostname || '' };
    }`,
    returnByValue: true,
  }, { sessionId });
  if (rectR.__cdpError) return { error: rectR.__cdpError };
  const box = rectR.result?.value || {};
  let x = Number(box.x || 0);
  let y = Number(box.y || 0);
  const inFrame = Boolean(node.frameChain?.length);
  if (inFrame) {
    const offsets = await frameViewportOffsets(tabId, node);
    if (!offsets) return { error: "iframe 坐标换算失败（frame 可能已导航/移除），不点；请重新 snapshot", stale: true };
    const total = sumFrameOffsets(offsets);
    // 元素在自己 frame 里的坐标（box.x/y）也要乘上「外层累计缩放」再平移
    const k = Number.isFinite(total.s) && total.s > 0 ? total.s : 1;
    x = x * k + total.x; y = y * k + total.y;
  }
  // identity 复核：节点被页面回收改作他用（虚拟列表常见）时，名字会对不上
  const want = String(node.name || "").replace(/\s+/g, " ").trim();
  const got = String(box.identity || "").trim();
  const isInput=/^(textbox|searchbox|combobox|spinbutton|radio|checkbox|switch|slider)$/i.test(node.role||"");
  const wantL=want.toLowerCase(), gotL=got.toLowerCase();
  if (!isInput && want && got && !gotL.includes(wantL) && !wantL.includes(gotL.slice(0, 60))) {
    return { error: `编号 ${node.ref} 对应元素已变化（快照是「${want}」，现在是「${got.slice(0, 40)}」），不点；请重新 snapshot`,
      stale: true, refChanged: true };
  }
  let occluded = Boolean(box.occluded);
  if (!occluded && inFrame) occluded = await mainOccluded(tabId, x, y);
  const visible = Boolean(box.visible);
  // Grok #4：点前 hit-test（在元素自己 frame 的坐标系里）——算出的点必须真的落到这个元素上
  let hit = { ok: true };
  let domFallback = false;
  if (!occluded && visible) {
    hit = await hitTestInFrame(tabId, node, Number(box.x) || 0, Number(box.y) || 0);
    if (!hit.ok && hit.why === "no_element_at_point") {
      // 窗口最小化/后台时视口坐标失效（比特CDP不靠坐标）。身份已复核，
      // 改走DOM click/focus兜底，不再直接失败。
      domFallback = true;
    } else if (!hit.ok) {
      return { error: `点位命中校验失败：${hit.reason}（不点；可能坐标算偏或被遮挡，请重新 snapshot）`,
        stale: true, hitTestFailed: true };
    }
  }
  return { objId, x, y, visible, occluded, box, sessionId, domFallback };
}

// 页面文本/URL 指纹，点后复核有没有变化
export async function fingerprint(tabId) {
  const r = await send(tabId, "Runtime.evaluate", {
    expression: "JSON.stringify({u:location.href,ti:document.title||'',t:document.body?.innerText?.slice(0,4000)||'',c:Array.from(document.querySelectorAll('input:checked')).map(e=>e.name+'='+e.value).join(',')})",
    returnByValue: true,
  });
  if (r.__cdpError) return "";
  return String(r.result?.value || "");
}

const out = (obj) => ({ ok: true, ...obj });

// 非幂等操作超时后结果不确定（可能已经生效），如实报给上层，绝不假装成功/重试。
function uncertainError(r, action) {
  if (!r || !r.uncertain) return null;
  return { ok: false, uncertain: true,
    error: `${action}超时，可能已经执行也可能没有；不要重试，先 snapshot 看现场再决定。` };
}

// —— 动作即复核（Muse 第 1 项，2026-12-19）——
// 动作前后各拍一次指纹（URL/标题/正文），返回给模型的不仅是 changed，
// 而是“变了什么”与“是否达预期”（expect）。这样 AI 点完不用再单独拍快照就能判成败。
export function summarizeChange(before, after) {
  let b = null; let a = null;
  try { b = JSON.parse(before); } catch {}
  try { a = JSON.parse(after); } catch {}
  if (!b || !a) return { changed: before !== after, urlChanged: false, titleChanged: false,
    textChanged: false, before: null, after: null };
  const textChanged = String(b.t || "") !== String(a.t || "");
  return {
    changed: before !== after,
    urlChanged: String(b.u || "") !== String(a.u || ""),
    titleChanged: String(b.ti || "") !== String(a.ti || ""),
    textChanged,
    url: { before: String(b.u || ""), after: String(a.u || "") },
    title: { before: String(b.ti || ""), after: String(a.ti || "") },
    text: {
      beforeLen: String(b.t || "").length, afterLen: String(a.t || "").length,
      added: String(a.t || "").length > String(b.t || "").length ? String(a.t || "").slice(0, 300) : "",
    },
  };
}

/** 判断动作后是否达预期。expect:{text,url,title,selector} 任意字段；不传 expect 返回 null。
 *   presentSelectors: 动作后已经查过、确实存在的选择器列表（由调用方做 DOM 查询后传入）。 */
export function checkExpect(expect, after, presentSelectors) {
  if (!expect || typeof expect !== "object") return null;
  let a = null;
  try { a = JSON.parse(after); } catch {}
  if (!a) return { ok: false, reasons: ["取不到动作后的页面内容"] };
  const reasons = [];
  if (expect.text && !String(a.t || "").includes(String(expect.text))) reasons.push(`页面上没有文字「${expect.text}」`);
  if (expect.url && !String(a.u || "").includes(String(expect.url))) reasons.push(`URL 不含「${expect.url}」`);
  if (expect.title && !String(a.ti || "").includes(String(expect.title))) reasons.push(`标题不含「${expect.title}」`);
  if (expect.selector) {
    const list = Array.isArray(presentSelectors) ? presentSelectors
      : String(a.sel || "").split("\u0001");
    if (!list.includes(String(expect.selector))) reasons.push(`找不到选择器「${expect.selector}」`);
  }
  return { ok: reasons.length === 0, reasons };
}

/**
 * 动作后等待（Muse 第 3 项）：在 waitMs 内轮询页面，直到 expect 达成或页面稳定。
 * 达成 expect → 立即返回（快）；超时 → 返回最后一次的 change/expect 与 waitedFor。
 * 不传 expect 时：最多等到页面有变化（一次即可），否则等满短超时。
 */
export async function pollAfterAction(tabId, { before, expect, waitMs = 5000, check = null }) {
  const started = Date.now();
  const deadline = started + Math.max(0, Number(waitMs) || 0);
  const hasExpect = expect && Object.keys(expect).length > 0;
  let after = await fingerprint(tabId);
  let change = summarizeChange(before, after);
  let present = [];
  let expectResult = checkExpect(expect, after, present);
  let timedOut = false;
  let waitedFor = [];
  const done = () => {
    if (hasExpect) return Boolean(expectResult && expectResult.ok);
    return change.changed;
  };
  // 无 expect 时：先等 600ms（老行为）；有变化就停，否则在 waitMs 内轮询
  if (!hasExpect) {
    // Gemini优化: 事件驱动短窗 50ms, 未变再到150ms兜底, 不死等600
    if (change.changed) return { after, change, expectResult, elapsedMs: Date.now() - started };
    await sleep(50);
    after = await fingerprint(tabId); change = summarizeChange(before, after);
    if (!change.changed) { await sleep(100); after = await fingerprint(tabId); change = summarizeChange(before, after); }
    return { after, change, expectResult, elapsedMs: Date.now() - started };
  }
  while (!done() && Date.now() < deadline) {
    waitedFor.push(hasExpect ? "expect" : "change");
    await sleep(150);
    after = await fingerprint(tabId);
    change = summarizeChange(before, after);
    present = check ? (await check()) || [] : present;
    expectResult = checkExpect(expect, after, present);
  }
  if (hasExpect && !(expectResult && expectResult.ok) && Date.now() >= deadline) timedOut = true;
  return { after, change, expectResult,
    ...(hasExpect ? { timedOut, elapsedMs: Date.now() - started, waitedFor: [...new Set(waitedFor)] } : {}) };
}

// —— 统一错误模型（Muse 第 3 项）——
// 所有失败给结构化 code + retryable + nextAction，AI 只按 nextAction 行动。
const ERROR_TABLE = {
  stale:        { retryable: false, nextAction: "重新 snapshot 拿新编号，再用新编号操作；不要用旧 ref 重试" },
  covered:      { retryable: true,  nextAction: "元素被遮挡；先确认浮层/弹窗，必要时关闭或滚动后重试" },
  disabled:     { retryable: false, nextAction: "元素是禁用状态；先等页面就绪或先完成前置步骤" },
  not_visible:  { retryable: true,  nextAction: "元素不可见；先滚动到可见（或展开折叠区）后再试" },
  not_found:    { retryable: false, nextAction: "元素已不在页面上；重新 snapshot" },
  dialog:       { retryable: false, nextAction: "有弹窗；先处理弹窗（dialog 工具）再继续" },
  login_required: { retryable: false, nextAction: "需要登录；请用户登录后再说" },
  timeout:      { retryable: true,  nextAction: "超时未达预期；先 snapshot 看现场，再决定是否重试" },
  cdp_error:    { retryable: false, nextAction: "CDP 命令失败；先看现场（snapshot），必要时 reconnect_debugger" },
  unknown_outcome: { retryable: false, nextAction: "结果不确定（可能已生效）；不要重试，先 snapshot 看现场" },
  input_state_uncertain: { retryable: false, nextAction: "鼠标/键盘状态不确定（按下没确认松开）；先 snapshot 看现场，必要时 reload 页面" },
};
export function actionError(code, detail = {}) {
  const base = ERROR_TABLE[code] || { retryable: false, nextAction: "先 snapshot 看现场" };
  const msg = typeof detail === "string" ? detail : (detail.message || "");
  return { ok: false, error: msg || code,
    errorCode: code, retryable: base.retryable, nextAction: base.nextAction,
    detail: typeof detail === "string" ? {} : detail };
}

export async function click(tabId, { ref, token, allowDangerous = false, onPoint = null, expect = null, waitMs = 5000 }) {
  const found = nodeAt(tabId, token, ref);
  if (found.error) return { ...actionError(found.stale ? "stale" : "not_found", found.error), stale: Boolean(found.stale) };
  const node = found.node;
  if (node.disabled) return actionError("disabled", `编号 ${ref}（${node.role}）是禁用状态`);
  if (!node.backendNodeId) return actionError("not_found", "该元素没有可定位节点，请重新 snapshot");

  // 先拿到元素（含上下文：id/class/type/表单文本/host），危险判定要用
  const el = await resolveElement(tabId, node);
  if (el.error) return { ...actionError(el.stale ? "stale" : "not_found", el.error), stale: Boolean(el.stale), refChanged: Boolean(el.refChanged) };
  if (!el.visible) return actionError("not_visible", `编号 ${ref} 不可见`);
  if (el.occluded) return actionError("covered", `编号 ${ref} 被其他元素遮挡，不点（防止点到浮层/广告）`);

  // 分级确认：只对可交互元素判（StaticText 写着“发送”的正文不拦），
  // 词表 + 上下文特征（金额/订单/表单提交/类名/域名）一起判
  const label = String(node.name || "");
  const actionable = /^(button|link|menuitem|tab|checkbox|radio|switch|option)$/i.test(node.role || "");
  if (actionable && !allowDangerous) {
    const ctx = contextualRisk({
      name: label, id: el.box?.id || "", className: el.box?.className || "",
      type: el.box?.type || "", inForm: Boolean(el.box?.inForm),
      formText: el.box?.formText || "", host: el.box?.host || "",
    });
    if (ctx) {
      return {
        ok: false, needsConfirm: true, level: ctx.level, reasons: ctx.reasons,
        error: ctx.level === "high"
          ? `编号 ${ref} 是「${label}」（高危、不可逆；判定：${ctx.reasons.join("、")}）。确认要点击就带 allowDangerous=true 重试。`
          : `编号 ${ref} 是「${label}」（可能对外发出内容；判定：${ctx.reasons.join("、")}）。确认要点击就带 allowDangerous=true 重试。`,
        hint: { ref, role: node.role, name: label },
      };
    }
  }

  const before = await fingerprint(tabId);
  if (el.domFallback) {
    const r = await send(tabId, "Runtime.callFunctionOn", {
      objectId: el.objId,
      functionDeclaration: `function(){ let e=this; if(e.nodeType===3)e=e.parentElement;
        const t=e.closest?.('button,a,input,select,textarea,label,[role=button],[role=radio],[role=checkbox],[onclick]')||e;
        t.focus?.(); t.click(); return true; }`,
      returnByValue: true,
    }, { sessionId: el.sessionId });
    if (r.__cdpError) return actionError("cdp_error", { message: `DOM点击失败（CDP）：${r.__cdpError}` });
    const waited = await pollAfterAction(tabId, { before, expect, waitMs });
    return out({ clicked: { ref, role: node.role, name: node.name }, via: "dom-fallback",
      changed: waited.change.changed, change: waited.change,
      ...(waited.expectResult ? { expect: waited.expectResult, expectMet: waited.expectResult.ok } : {}),
      note: waited.change.changed ? "页面已变化（DOM兜底点击）" : "DOM兜底点击后页面无变化；先重新 snapshot" });
  }
  // 先把 AI 光标挪到目标点上（告诉 background 坐标），再真的点
  if (typeof onPoint === "function") await onPoint(el.x, el.y, true);
  await send(tabId, "Input.dispatchMouseEvent", {
    type: "mouseMoved", x: el.x, y: el.y,
  });
  const down = await send(tabId, "Input.dispatchMouseEvent", {
    type: "mousePressed", x: el.x, y: el.y, button: "left", clickCount: 1,
  });
  if (down && down.__cdpError) {
    // 按下可能已经发出去但没收到回执：标 needsRelease，等补发（Muse 3）
    markPressed(tabId, { x: el.x, y: el.y });
    markNeedsRelease(tabId);
    return { ...actionError("cdp_error", { message: `点击失败（CDP）：${down.__cdpError}`, cdpError: down.__cdpError }), cdpError: down.__cdpError };
  }
  markPressed(tabId, { x: el.x, y: el.y });
  const up = await send(tabId, "Input.dispatchMouseEvent", {
    type: "mouseReleased", x: el.x, y: el.y, button: "left", clickCount: 1,
  });
  if (up && up.__cdpError) {
    markNeedsRelease(tabId);
    return { ...actionError("cdp_error", { message: `点击事件发送失败（CDP）：${up.__cdpError}` }), cdpError: up.__cdpError };
  }
  markReleased(tabId);
  const unc = uncertainError(up, "点击");
  if (unc) { markNeedsRelease(tabId); return unc; }
  // Muse 第 3 项：动作后等待——在 waitMs 内轮询，直到 expect 达成或页面稳定。
  // 不再固定 sleep 600ms；expect 达成就提前返回，超时把已等条件和最后状态返回。
  const waited = await pollAfterAction(tabId, {
    before, expect, waitMs,
    check: async () => {
      if (!expect || !expect.selector) return null;
      try {
        const q = await send(tabId, "Runtime.evaluate", {
          expression: `Boolean(document.querySelector(${JSON.stringify(String(expect.selector))}))`,
          returnByValue: true,
        });
        return q.result?.value ? [String(expect.selector)] : [];
      } catch { return []; }
    },
  });
  const after = waited.after;
  const change = waited.change;
  const expectResult = waited.expectResult;
  return out({
    clicked: { ref, role: node.role, name: node.name },
    changed: change.changed,
    change,
    ...(expectResult ? { expect: expectResult } : {}),
    ...(waited.timedOut !== undefined ? { wait: { timedOut: waited.timedOut, elapsedMs: waited.elapsedMs, waitedFor: waited.waitedFor } } : {}),
    ...(expectResult && !expectResult.ok ? {
      expectMet: false,
      nextAction: expectResult.reasons.join("；") + "；先 snapshot 看现场，再决定下一步（不要连点）",
      retryable: true,
    } : {}),
    ...(expectResult && expectResult.ok ? { expectMet: true } : {}),
    note: change.changed ? "页面已变化" : "点击后页面无变化，可能没生效；不要连点，先重新 snapshot",
  });
}

export async function typeText(tabId, { ref, token, text, clear = false, onPoint = null }) {
  const found = nodeAt(tabId, token, ref);
  if (found.error) return { ...actionError(found.stale ? "stale" : "not_found", found.error), stale: Boolean(found.stale) };
  const node = found.node;
  if (!node.backendNodeId) return actionError("not_found", "该元素没有可定位节点，请重新 snapshot");
  const el = await resolveElement(tabId, node);
  if (el.error) return { ...actionError(el.stale ? "stale" : "not_found", el.error), stale: Boolean(el.stale), refChanged: Boolean(el.refChanged) };
  if (!el.visible) return actionError("not_visible", `编号 ${ref} 不可见`);
  if (el.occluded) return actionError("covered", `编号 ${ref} 被其他元素遮挡，不输入`);

  if (!el.domFallback) {
    if (typeof onPoint === "function") await onPoint(el.x, el.y, true);
    const down = await send(tabId, "Input.dispatchMouseEvent", {
      type: "mousePressed", x: el.x, y: el.y, button: "left", clickCount: 1,
    });
    markPressed(tabId, { x: el.x, y: el.y });
    if (down && down.__cdpError) { markNeedsRelease(tabId); return actionError("cdp_error", { message: `输入前点击失败（CDP）：${down.__cdpError}` }); }
    const up = await send(tabId, "Input.dispatchMouseEvent", {
      type: "mouseReleased", x: el.x, y: el.y, button: "left", clickCount: 1,
    });
    if (up && up.__cdpError) { markNeedsRelease(tabId); return actionError("cdp_error", { message: `输入前点击失败（CDP）：${up.__cdpError}` }); }
    markReleased(tabId);
  }
  // 实测（2026-12-19，Grok/ChatGPT 并行）：Input 点击在窗口不在前台时可能没真聚焦到输入框，
  // 导致 Input.insertText 塞进 contenteditable 但 activeElement 还是按钮 → 随后 Enter 不提交。
  // 用 CDP DOM.focus 显式聚焦（走渲染器协议，不依赖 OS 前台焦点），失败不挡（老页面可能不支持）。
  try { await send(tabId, "DOM.focus", { backendNodeId: node.backendNodeId }, { sessionId: node.sessionId || null }); } catch {}
  if (clear) {
    const kd = await send(tabId, "Input.dispatchKeyEvent", {
      type: "keyDown", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2,
    });
    if (kd && kd.__cdpError) return actionError("cdp_error", { message: `全选按键失败（CDP）：${kd.__cdpError}` });
    await send(tabId, "Input.dispatchKeyEvent", { type: "keyUp", key: "a", code: "KeyA", windowsVirtualKeyCode: 65, modifiers: 2 });
  }
  const ins = await send(tabId, "Input.insertText", { text: String(text ?? "") });
  if (ins && ins.__cdpError) return actionError("cdp_error", { message: `输入失败（CDP）：${ins.__cdpError}` });
  return out({ typed: { ref, role: node.role, length: String(text ?? "").length },
    ...(el.domFallback ? { via: "dom-fallback" } : {}) });
}

export async function pressKey(tabId, { key }) {
  // 用 Runtime 派发键盘事件覆盖常见单键；组合键交给 CDP keyEvent 的修饰位
  const parts = String(key || "").split("+");
  const main = parts.pop();
  const map = { Control: 2, Alt: 1, Shift: 8, Meta: 4 };
  let modifiers = 0;
  for (const m of parts) modifiers |= map[m] || 0;
  const keyDef = {
    Enter: { key: "Enter", code: "Enter", vk: 13 },
    Tab: { key: "Tab", code: "Tab", vk: 9 },
    Escape: { key: "Escape", code: "Escape", vk: 27 },
  }[main] || { key: main.slice(0, 1), code: "Key" + main.toUpperCase(), vk: main.toUpperCase().charCodeAt(0) || 0 };
  const kd = await send(tabId, "Input.dispatchKeyEvent", { type: "keyDown", key: keyDef.key, code: keyDef.code, windowsVirtualKeyCode: keyDef.vk, modifiers });
  if (kd && kd.__cdpError) return actionError("cdp_error", { message: `按键失败（CDP）：${kd.__cdpError}` });
  const ku = await send(tabId, "Input.dispatchKeyEvent", { type: "keyUp", key: keyDef.key, code: keyDef.code, windowsVirtualKeyCode: keyDef.vk, modifiers });
  if (ku && ku.__cdpError) return actionError("cdp_error", { message: `按键失败（CDP）：${ku.__cdpError}` });
  return out({ pressed: key });
}

export async function scroll(tabId, { deltaY = 0, deltaX = 0 }) {
  const r = await send(tabId, "Input.dispatchMouseEvent", { type: "mouseWheel", x: 400, y: 300, deltaX, deltaY });
  if (r && r.__cdpError) return actionError("cdp_error", { message: `滚动失败（CDP）：${r.__cdpError}` });
  return out({ scrolled: { deltaX, deltaY } });
}

export async function selectOption(tabId, { ref, token, value }) {
  const found = nodeAt(tabId, token, ref);
  if (found.error) return { ...actionError(found.stale ? "stale" : "not_found", found.error), stale: Boolean(found.stale) };
  if (!found.node.backendNodeId) return actionError("not_found", "该元素没有可定位节点");
  const sessionId = found.node.sessionId || null;
  const r = await send(tabId, "DOM.resolveNode", { backendNodeId: found.node.backendNodeId }, { sessionId });
  const objId = r.object?.objectId;
  if (!objId) return actionError("not_found", "元素不存在");
  const res = await send(tabId, "Runtime.callFunctionOn", {
    objectId: objId,
    functionDeclaration: `function(v){ if(this.tagName!=='SELECT') return false; this.value=v; this.dispatchEvent(new Event('change',{bubbles:true})); return true; }`,
    arguments: [{ value: String(value) }],
    returnByValue: true,
  }, { sessionId });
  return res.result?.value ? out({ selected: value }) : actionError("not_found", "编号对应的不是 select 元素");
}
