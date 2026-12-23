// 编号快照：Accessibility.getFullAXTree -> 精简成"编号 + 角色 + 名称 + 状态"。
// 防点错的关键：AI 按编号选元素，不猜 CSS 或坐标；每份快照带 token，点击前校验 token 未过期。
import { send, sessionForFrame, childSessions } from "./client.js";
import { compressInteractive, diffSnapshots, suggestVisual, isTooLargeDiff } from "./snapshot-modes.js";

// 上一份快照（供 diff 用）；按 tabId 存，不落盘
const lastSnapshotByTab = new Map(); // tabId -> {token, generation, nodes}
export function lastSnapshot(tabId) { return lastSnapshotByTab.get(tabId) || null; }

let snapshotSeq = 0;
const snapshots = new Map(); // token -> { tabId, nodes, ts, generation, frames }
const latestByTab = new Map(); // tabId -> token（该标签最新的一份快照）
// generation：页面每导航/换文档一次就 +1。旧 generation 的编号一律作废，
// 这是防点错的硬闸：页面变了还拿旧编号点，必然点错或点到已回收的节点。
const generations = new Map(); // tabId -> { generation, url, mainFrameId }

export function currentGeneration(tabId) {
  return generations.get(tabId)?.generation || 0;
}

export function bumpGeneration(tabId, reason = "", url = "") {
  const prev = generations.get(tabId) || { generation: 0, url: "", mainFrameId: null };
  const next = { ...prev, generation: prev.generation + 1, url: url || prev.url, reason };
  generations.set(tabId, next);
  return next.generation;
}

/** CDP 事件 -> generation 推进。主 frame 导航/同文档路由/换文档都算页面已变。 */
export function handlePageEvent(tabId, method, params = {}) {
  const g = generations.get(tabId) || { generation: 0, url: "", mainFrameId: null };
  if (method === "Page.frameNavigated") {
    const frame = params.frame || {};
    if (!frame.parentId) { // 主 frame
      generations.set(tabId, { generation: g.generation + 1, url: frame.url || "", mainFrameId: frame.id || g.mainFrameId });
      return true;
    }
    return false; // iframe 自己导航不作废主页面编号；iframe 内节点靠 identity 复核
  }
  if (method === "Page.navigatedWithinDocument") {
    // SPA 路由：只认主 frame；主 frame id 未知时宁可作废（fail closed）
    if (!g.mainFrameId || params.frameId === g.mainFrameId) {
      bumpGeneration(tabId, "spa-route", params.url || "");
      return true;
    }
    return false;
  }
  if (method === "DOM.documentUpdated") {
    bumpGeneration(tabId, "document-updated");
    return true;
  }
  return false;
}

/** 纯函数：这份快照现在还能不能用来操作。 */
export function snapshotStaleReason(snap, { generation, latestToken, token } = {}) {
  if (!snap) return "编号快照已过期，请重新 snapshot 后再操作";
  if (typeof generation === "number" && snap.generation !== generation) {
    return `快照已过期（页面已变化，generation ${snap.generation} -> ${generation}），请重新 snapshot 并重新选编号，不要用旧编号重试`;
  }
  if (token && latestToken && token !== latestToken) {
    return "快照已被更新的一份取代，请用最新 snapshot 的编号重新选，不要用旧编号重试";
  }
  return null;
}

/** 纯函数：iframe 偏移链求和（每层是该 iframe 内容区在父视口里的原点）。 */
// 逐层累加 iframe 偏移。**带缩放**（Grok 评审 #4）：
//   每层的 s = 该层 iframe 自身被 transform:scale(s) 缩放的倍数（默认 1）。
//   语义：o[i] 是「第 i 层 iframe 的内容区原点」（在它父文档坐标系里，已是父坐标系单位）；
//   但第 i 层内部的坐标（含更深层的偏移）要乘上第 i 层的 s 才能换算到父坐标系。
//   所以从外到内累加时：x += offset_i；然后 s *= s_i（后面内层的偏移会被这个 s 缩放）。
export function sumFrameOffsets(offsets) {
  let x = 0, y = 0, s = 1;
  for (const o of (offsets || [])) {
    if (!o) continue;
    x += (Number(o.x) || 0) * s;
    y += (Number(o.y) || 0) * s;
    const sc = Number(o.s);
    if (Number.isFinite(sc) && sc > 0) s *= sc;
  }
  return { x, y, s };
}

const INTERACTIVE = new Set([
  "button", "link", "textbox", "combobox", "checkbox", "radio", "tab", "menuitem",
  "switch", "slider", "searchbox", "option", "listitem", "treeitem", "heading",
  "spinbutton", "progressbar", "scrollbar", "separator", "img", "image", "figure", "video", "audio", "canvas", "svg", "iframe", "details", "summary", "label", "menu", "menubar", "toolbar", "tablist", "tabpanel", "tree", "grid", "listbox", "alertdialog", "status", "tooltip", "table",
  "row", "cell", "columnheader", "rowheader", "gridcell", "article", "region",
  "navigation", "banner", "main", "contentinfo", "form", "dialog", "alert",
]);

function clean(s) { return String(s || "").replace(/\s+/g, " ").trim(); }

// AX 节点 name 可能来自 .value / .name；只保留有价值的
function nameOf(node) {
  return clean(node.name?.value ?? node.name);
}

// 只保留：可交互 或 有名字的文本块；过滤隐藏/无意义节点。
// limit 只是“最多收多少”，分页由 takeSnapshot 按 offset/limit 切片完成。
export function simplifyAX(nodes, { limit = 5000 } = {}) {
  const out = [];
  for (const node of nodes) {
    if (node.ignored) continue;
    const role = node.role?.value || node.role || "";
    const name = nameOf(node);
    const isInteractive = INTERACTIVE.has(role);
    if (!isInteractive && !name) continue;
    const backend = node.backendDOMNodeId;
    if (!backend && !isInteractive) continue;
    out.push({
      ref: out.length + 1,
      role,
      name: name.slice(0, 60),
      backendNodeId: backend || null,
      frameId: node.__frameId || null,
      sessionId: node.__sessionId || null,
      frameChain: node.__frameChain || [],
      disabled: Boolean(node.properties?.find?.((p) => p.name === "disabled")?.value?.value),
      focused: Boolean(node.properties?.find?.((p) => p.name === "focused")?.value?.value),
      checked: node.properties?.find?.((p) => p.name === "checked")?.value?.value ?? null,
      selected: node.properties?.find?.((p) => p.name === "selected")?.value?.value ?? null,
      expanded: node.properties?.find?.((p) => p.name === "expanded")?.value?.value ?? null,
      value: String(node.value?.value ?? node.properties?.find?.((p) => p.name === "valuetext")?.value?.value ?? "").slice(0, 80),
    });
    if (out.length >= limit) break;
  }
  return out;
}

const MAX_NODES = 5000;

// 只留「与视口相交」的节点（参考 Grok 建议）：拿 AX 节点几何，跟视口矩形比一下。
// 容许多少溢出 10px，面积小到看不见的直接丢。
// iframe 内容区原点（文档坐标）：DOM.getFrameOwner 找到父文档里的 iframe 元素，
 // 再取其 content box 原点。嵌套 iframe 沿 frameChain 逐层累加。
async function frameDocumentOffset(tabId, node, cache) {
  const chain = node.frameChain || [];
  if (!chain.length) return { x: 0, y: 0 };
  const key = chain.map((f) => f.frameId).join(">");
  if (cache.has(key)) return cache.get(key);
  const offsets = [];
  for (const link of chain) {
    try {
      const owner = await send(tabId, "DOM.getFrameOwner", { frameId: link.frameId },
        { sessionId: link.parentSessionId || null });
      const backend = owner?.backendNodeId;
      if (!backend) { offsets.push({ x: 0, y: 0 }); continue; }
      const box = await send(tabId, "DOM.getBoxModel", { backendNodeId: backend },
        { sessionId: link.parentSessionId || null });
      const c = box?.model?.content;
      offsets.push(c && c.length >= 2 ? { x: c[0], y: c[1] } : { x: 0, y: 0 });
    } catch { offsets.push({ x: 0, y: 0 }); }
  }
  const total = sumFrameOffsets(offsets);
  cache.set(key, total);
  return total;
}

async function filterToViewport(tabId, all) {
  const metrics = await send(tabId, "Page.getLayoutMetrics");
  if (metrics.__cdpError) return { nodes: all, viewport: null };
  const vp = metrics.cssLayoutViewport || metrics.layoutViewport || {};
  const vis = metrics.cssVisualViewport || {};
  const vw = Number(vp.clientWidth) || 0;
  const vh = Number(vp.clientHeight) || 0;
  if (!vw || !vh) return { nodes: all, viewport: null };
  const scrollX = Number(vis.pageX) || 0;
  const scrollY = Number(vis.pageY) || 0;

  const out = [];
  const offsetCache = new Map();
  const BATCH = 20;
  const withBackend = all.filter((n) => n.backendNodeId);
  for (let i = 0; i < withBackend.length; i += BATCH) {
    const batch = withBackend.slice(i, i + BATCH);
    const boxes = await Promise.all(batch.map(async (n) => {
      const [box, off] = await Promise.all([
        send(tabId, "DOM.getBoxModel", { backendNodeId: n.backendNodeId },
          { sessionId: n.sessionId || null }).catch(() => null),
        frameDocumentOffset(tabId, n, offsetCache),
      ]);
      return { box, off };
    }));
    batch.forEach((node, k) => {
      const c = boxes[k]?.box?.model?.content;
      if (!c || c.length < 8) { if (node.dom || (node.frameChain && node.frameChain.length) || node.sessionId) out.push(node); return; }
      const off = boxes[k].off || { x: 0, y: 0 };
      const xs = [c[0] + off.x, c[2] + off.x, c[4] + off.x, c[6] + off.x];
      const ys = [c[1] + off.y, c[3] + off.y, c[5] + off.y, c[7] + off.y];
      const left = Math.min(...xs), right = Math.max(...xs);
      const top = Math.min(...ys), bottom = Math.max(...ys);
      if ((right - left) < 4 || (bottom - top) < 4) return;
      const inView = right > scrollX - 10 && left < scrollX + vw + 10
        && bottom > scrollY - 10 && top < scrollY + vh + 10;
      if (!inView) return;
      out.push({ ...node,
        rect: { left: Math.round(left), top: Math.round(top), right: Math.round(right), bottom: Math.round(bottom) } });
    });
  }
  return { nodes: out, viewport: { vw, vh, scrollX, scrollY } };
}

// 取所有 frame（主文档 + iframe）：Page.getFrameTree 递归拍平
export function flattenFrameTree(tree) {
  const out = [];
  const walk = (n, parentId = null, chain = []) => {
    if (!n || !n.frame) return;
    const frame = { id: n.frame.id, url: n.frame.url || "", name: n.frame.name || "", parentId };
    out.push({ ...frame, chain });
    const link = { frameId: frame.id, parentFrameId: parentId, url: frame.url };
    for (const c of (n.childFrames || [])) walk(c, frame.id, [...chain, link]);
  };
  walk(tree);
  return out;
}

/** 纯函数：按 parentId 链算出每个 frame 的 frameChain（从最外层 iframe 到本 frame，每层带父会话）。 */
export function buildFrameChains(frames, sessionOf) {
  const byId = new Map(frames.map((f) => [f.id, f]));
  const memo = new Map();
  const chainOf = (f) => {
    if (memo.has(f.id)) return memo.get(f.id);
    const parent = f.parentId ? byId.get(f.parentId) : null;
    const list = (parent ? chainOf(parent) : []).concat(
      parent ? [{
        frameId: f.id, parentFrameId: f.parentId, url: f.url,
        parentSessionId: sessionOf.get(f.parentId) || null,
      }] : []
    );
    memo.set(f.id, list);
    return list;
  };
  const out = new Map();
  for (const f of frames) out.set(f.id, chainOf(f));
  return out;
}

// 收集全文档（主 + 子 frame）的 AX 节点；每个节点带上 frameId
export async function collectAllFramesAX(tabId) {
  const ft = await send(tabId, "Page.getFrameTree");
  if (ft.__cdpError || !ft.frameTree) {
    const ax = await send(tabId, "Accessibility.getFullAXTree");
    return { frames: [], nodes: ax.nodes || [] };
  }
  const frames = flattenFrameTree(ft.frameTree);
  const mainFrameId = frames[0]?.id || null;
  if (mainFrameId) {
    const g = generations.get(tabId) || { generation: 0, url: "" };
    generations.set(tabId, { ...g, mainFrameId });
  }
  // 每个 frame 先找它自己的子会话（跨 origin OOPIF），找不到才走主会话 frameId（同进程）
  const sessionOf = new Map(frames.map((f) => [
    f.id, f.id === mainFrameId ? null : sessionForFrame(tabId, f.id, f.url),
  ]));

  // 跨 origin iframe（OOPIF）是独立 target：不在主会话的 Page.getFrameTree 里（同源 iframe 才会在）。
  // 只能从 Target.setAutoAttach 累积的 childSessions 里发现，否则 allFrames 永远看不到 OOPIF 的节点。
  const kids = childSessions(tabId).filter((k) => k.type === "iframe");
  const oopif = [];
  const rootOfSession = new Map(); // sessionId -> 该会话根 frame 的 id
  rootOfSession.set(null, mainFrameId);
  if (kids.length) {
    const perKid = [];
    for (const kid of kids) {
      const kft = await send(tabId, "Page.getFrameTree", {}, { sessionId: kid.sessionId });
      if (!kft || kft.__cdpError || !kft.frameTree) continue;
      const kframes = flattenFrameTree(kft.frameTree);
      if (kframes.length) perKid.push({ kid, kframes });
    }
    for (const { kid, kframes } of perKid) {
      // 找拥有这个 iframe 元素的会话：主会话或另一个 OOPIF 会话
      let parentSession = null;
      let found = false;
      for (const sid of [null, ...perKid.map((p) => p.kid.sessionId)]) {
        if (sid === kid.sessionId) continue;
        const owner = await send(tabId, "DOM.getFrameOwner", { frameId: kframes[0].id }, { sessionId: sid });
        if (owner && !owner.__cdpError && owner.backendNodeId) { parentSession = sid; found = true; break; }
      }
      if (!found) parentSession = null; // 找不到就挂在主 frame 下（坐标可能偏，但不至于丢节点）
      const parentId = parentSession == null ? mainFrameId : (rootOfSession.get(parentSession) || mainFrameId);
      for (let i = 0; i < kframes.length; i += 1) {
        const kf = kframes[i];
        sessionOf.set(kf.id, kid.sessionId);
        oopif.push({ ...kf, parentId: i === 0 ? parentId : kf.parentId, sessionId: kid.sessionId });
      }
      rootOfSession.set(kid.sessionId, kframes[0].id);
    }
  }
  const allFrames = frames.concat(oopif);
  const chains = buildFrameChains(allFrames, sessionOf);
  const perFrame = await Promise.all(allFrames.map(async (f) => {
    const sessionId = sessionOf.get(f.id) || null;
    // frameChain：从最外层 iframe 到本 frame，每层带父会话，坐标换算时逐层加偏移
    const chain = chains.get(f.id) || [];
    try {
      const isRootOfSession = rootOfSession.get(sessionId) === f.id;
      const ax = sessionId
        ? await send(tabId, "Accessibility.getFullAXTree",
            isRootOfSession ? {} : { frameId: f.id }, { sessionId })
        : await send(tabId, "Accessibility.getFullAXTree", { frameId: f.id });
      if (ax.__cdpError || !ax.nodes) return [];
      return ax.nodes.map((n) => ({ ...n, __frameId: f.id, __sessionId: sessionId, __frameChain: chain }));
    } catch { return []; }
  }));
  const nodes = perFrame.flat();
  return { frames: allFrames, nodes };
}


// DOM 补漏（2026-12-22 Ha：所有按钮/图片都要能识别）：AX 树漏掉的
// div 伪按钮、draggable、canvas、svg、无 alt 图片、shadow DOM、同源 iframe 内容，
// 用 DOM.getDocument(pierce) 全量扫一遍补上，带 backendNodeId 可直接 click。
const DOM_TAGS = new Set(["BUTTON","A","INPUT","SELECT","TEXTAREA","IMG","VIDEO","AUDIO",
  "CANVAS","SVG","IFRAME","DETAILS","SUMMARY","LABEL","PICTURE","FIGURE"]);
function domRole(tag, attrs) {
  if (attrs.role) return attrs.role;
  const t = (attrs.type || "").toLowerCase();
  if (tag === "IMG" || tag === "PICTURE") return "image";
  if (tag === "A") return "link";
  if (tag === "BUTTON" || tag === "SUMMARY") return "button";
  if (tag === "SELECT") return "combobox";
  if (tag === "TEXTAREA") return "textbox";
  if (tag === "INPUT") {
    if (t === "checkbox") return "checkbox";
    if (t === "radio") return "radio";
    if (t === "range") return "slider";
    if (t === "number") return "spinbutton";
    if (["button","submit","reset","image","file"].includes(t)) return "button";
    if (t === "search") return "searchbox";
    return "textbox";
  }
  if (attrs.draggable === "true") return "draggable";
  if (attrs["data-abh-scan"] !== undefined) return "button";
  if (attrs.onclick !== undefined) return "button";
  return tag.toLowerCase();
}
function domText(node, depth = 0) {
  if (!node || depth > 4) return "";
  if (node.nodeType === 3) return clean(node.nodeValue).slice(0, 60);
  for (const c of (node.children || [])) { const t = domText(c, depth + 1); if (t) return t; }
  return "";
}
export async function collectDOMExtras(tabId, axBackend) {
  // div 伪按钮：computed cursor:pointer 或 onclick 的元素打标，DOM 扫描时一并收
  try {
    await send(tabId, "Runtime.evaluate", { returnByValue: true, expression: `(() => {
      let n = 0; const seen = new Set();
      const scan = (root) => { for (const el of root.querySelectorAll('*')) {
        if (n >= 300) return;
        try {
          const tag = el.tagName;
          if (!['BUTTON','A','INPUT','SELECT','TEXTAREA','IMG','LABEL','SUMMARY'].includes(tag)
              && !el.getAttribute('role') && el.getAttribute('tabindex') === null) {
            const r = el.getBoundingClientRect();
            if (r.width > 4 && r.height > 4 && (el.onclick || getComputedStyle(el).cursor === 'pointer')) {
              el.setAttribute('data-abh-scan', String(n++));
            }
          }
          if (el.shadowRoot) scan(el.shadowRoot);
        } catch {}
      } };
      scan(document); return n; })()` });
  } catch {}
  const r = await send(tabId, "DOM.getDocument", { depth: -1, pierce: true });
  if (!r || r.__cdpError || !r.root) return [];
  const out = []; const srcMap = {};
  const walk = (node, frameChain) => {
    if (!node || out.length >= 2000) return;
    if (node.nodeType === 1) {
      const tag = String(node.nodeName || "").toUpperCase();
      const attrs = {};
      const a = node.attributes || [];
      for (let i = 0; i + 1 < a.length; i += 2) attrs[a[i]] = a[i + 1];
      const interesting = DOM_TAGS.has(tag) || attrs.role || attrs.onclick !== undefined
        || attrs.tabindex !== undefined || attrs.draggable === "true"
        || attrs.contenteditable !== undefined || attrs["data-abh-scan"] !== undefined;
      if (tag === "IMG" && node.backendNodeId && attrs.src) srcMap[node.backendNodeId] = String(attrs.src).slice(0, 160);
      if (interesting && node.backendNodeId && !axBackend.has(node.backendNodeId)) {
        const name = clean(attrs["aria-label"] || attrs.alt || attrs.title
          || attrs.placeholder || attrs.value || domText(node) || attrs.id || "").slice(0, 60);
        out.push({ ref: 0, role: domRole(tag, attrs), name, tag: tag.toLowerCase(),
          backendNodeId: node.backendNodeId, frameId: null, sessionId: null,
          frameChain, dom: true,
          src: tag === "IMG" ? String(attrs.src || "").slice(0, 160) : undefined,
          disabled: attrs.disabled !== undefined, focused: false,
          checked: attrs.checked !== undefined ? true : null,
          selected: attrs.selected !== undefined ? true : null,
          expanded: null, value: String(attrs.value || "").slice(0, 80) });
      }
      if (node.contentDocument) {
        const chain = node.frameId
          ? [...frameChain, { frameId: node.frameId, parentFrameId: null, url: attrs.src || "", parentSessionId: null }]
          : frameChain;
        walk(node.contentDocument, chain);
      }
    }
    for (const sr of (node.shadowRoots || [])) walk(sr, frameChain);
    if (node.templateContent) walk(node.templateContent, frameChain);
    for (const c of (node.children || [])) walk(c, frameChain);
  };
  walk(r.root, []);
  out.srcMap = srcMap;
  return out;
}

// ===== P1 隐藏元素补捉（2026-12-23；方案 D:\模型\2号\成品\隐藏元素补捉补丁方案.md）=====
// 只读采集通道，默认关。开时扫出 display:none / visibility:hidden / aria-hidden / opacity~0 /
// content-visibility:hidden / hidden属性 / zero-box / offscreen / open shadow 里的标题与控件。
// 铁律：不进主编号表、不参与 ref 重排、不可被 click（h 编号只是命名空间，仅供读）。
const HIDDEN_NOTE = "hidden[] 是隐藏/零尺寸/屏外候选，h 编号不占主 ref，禁止直接 click；" +
  "要读其正文请用 includeHidden:true 拍，必要时 reveal 抬可见后重拍取新主 ref。";
const HIDDEN_LIMIT_DEFAULT = 200;
const HIDDEN_SCAN_CAP = 4000; // 单次扫描元素上限，防超大页面拖慢快照

const HIDDEN_PROBE = `(() => {
  const LIM = __LIM__, CAP = __CAP__;
  const out = []; let scanned = 0, truncated = false;
  const SEL = 'h1,h2,h3,h4,h5,h6,[role=heading],[role=button],[role=link],button,a[href],input,textarea,select,summary,[aria-label],[title],[alt]';
  const whyHidden = (el, cs, r) => {
    if (el.hidden) return 'hidden-attr';
    if (cs.display === 'none') return 'display:none';
    if (cs.visibility === 'hidden' || cs.visibility === 'collapse') return 'visibility:hidden';
    if (parseFloat(cs.opacity) < 0.05) return 'opacity~0';
    if (cs.contentVisibility === 'hidden') return 'content-visibility';
    if (el.closest && el.closest('[aria-hidden="true"]')) return 'aria-hidden';
    if (r.width <= 1 || r.height <= 1) return 'zero-box';
    if (r.width > 0 && r.height > 0 && (r.bottom < 0 || r.top > innerHeight || r.right < 0 || r.left > innerWidth)) return 'offscreen';
    return '';
  };
  const textOf = (el) => {
    let t = '';
    try { t = el.innerText || el.textContent || el.value || ''; } catch (e) { t = ''; }
    t = String(t || '').replace(/\\s+/g, ' ').trim();
    if (!t) t = el.getAttribute('aria-label') || el.getAttribute('title') || el.getAttribute('alt') || '';
    return String(t || '').replace(/\\s+/g, ' ').trim().slice(0, 140);
  };
  const walk = (root, inShadow) => {
    let list;
    try { list = root.querySelectorAll(SEL); } catch (e) { return; }
    for (const el of list) {
      if (scanned++ > CAP) { truncated = true; return; }
      let cs, r, why;
      try { cs = getComputedStyle(el); r = el.getBoundingClientRect(); } catch (e) { continue; }
      why = whyHidden(el, cs, r);
      if (!why) continue;
      const txt = textOf(el);
      if (!txt) continue;
      if (out.length >= LIM) { truncated = true; return; }
      out.push({
        tag: String(el.tagName || '').toLowerCase(),
        role: el.getAttribute('role') || '',
        text: txt,
        why: inShadow ? why + '+shadow' : why,
        shadow: inShadow ? 'open' : '',
        id: String(el.id || '').slice(0, 60),
        rect: [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)]
      });
      if (el.shadowRoot) walk(el.shadowRoot, true);
    }
  };
  try { walk(document, false); } catch (e) { return JSON.stringify({ error: String((e && e.message) || e) }); }
  return JSON.stringify({ items: out, scanned: scanned, truncated: truncated });
})()`;

/** 只读扫隐藏候选。出 {items,count,truncated,scanned}；任何失败返回 null，绝不抛进快照主链路。 */
export async function collectHiddenNodes(tabId, { limit = HIDDEN_LIMIT_DEFAULT } = {}) {
  const expr = HIDDEN_PROBE.replace('__LIM__', String(Math.max(1, limit | 0))).replace('__CAP__', String(HIDDEN_SCAN_CAP));
  try {
    const got = await send(tabId, "Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: false });
    if (!got || got.exceptionDetails) return null;
    const raw = got.result && got.result.value;
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (!parsed || parsed.error || !Array.isArray(parsed.items)) return null;
    parsed.items.forEach((h, i) => { h.ref = 'h' + (i + 1); });
    return { items: parsed.items, count: parsed.items.length, truncated: !!parsed.truncated, scanned: parsed.scanned | 0 };
  } catch {
    return null;
  }
}
// ===== P1 结束 =====


export async function takeSnapshot(tabId, { limit, offset, onlyVisible, allFrames = false, mode = "full", query = "", max = 60, includeHidden = false, hiddenLimit = 0 } = {}) {
  const genBefore = currentGeneration(tabId);
  let axNodes = [];
  let frames = [];
  if (allFrames) {
    const got = await collectAllFramesAX(tabId);
    frames = got.frames;
    axNodes = got.nodes;
  } else {
    const ax = await send(tabId, "Accessibility.getFullAXTree");
    if (ax.__cdpError) return { ok: false, error: ax.__cdpError };
    axNodes = ax.nodes || [];
  }
  if (!axNodes.length) return { ok: false, error: "取不到 AX 节点" };
  // 全量节点（上限 5000）存起来，ref = 序号+1，所以分页时 ref 不变
  let all = simplifyAX(axNodes, { limit: MAX_NODES });
  try {
    const axBackend = new Set(all.map((n) => n.backendNodeId).filter(Boolean));
    const extras = await collectDOMExtras(tabId, axBackend);
    if (extras.srcMap) for (const n of all) if (!n.src && extras.srcMap[n.backendNodeId]) n.src = extras.srcMap[n.backendNodeId];
    if (extras.length) all = all.concat(extras).slice(0, MAX_NODES).map((n, i) => ({ ...n, ref: i + 1 }));
  } catch { /* DOM 补漏失败不挡快照 */ }
  let viewport = null;
  // onlyVisible=true（默认）：只要视口内可见的元素（AI 只看眼前，不被截断误导）
  if (onlyVisible !== false) {
    try {
      const f = await filterToViewport(tabId, all);
      all = f.nodes;
      viewport = f.viewport;
      // 重新编 ref（过滤后序号变了），保持一致
      all = all.map((n, i) => ({ ...n, ref: i + 1 }));
    } catch { /* 拿不到几何就用全量 */ }
  }
  // 取快照期间页面导航了：这份编号出生即过期，宁可报错让 AI 重取，不发出去点错
  if (currentGeneration(tabId) !== genBefore) {
    return { ok: false, stale: true, generation: currentGeneration(tabId),
      error: "取快照期间页面已变化（generation 已推进），请重新 snapshot" };
  }
  // P1：仅显式 includeHidden:true 才多跑一次只读 evaluate；取不到就静默，绝不挡快照
  const hidden = includeHidden === true
    ? await collectHiddenNodes(tabId, { limit: hiddenLimit || HIDDEN_LIMIT_DEFAULT })
    : null;
  const token = `s${++snapshotSeq}`;
  snapshots.set(token, { tabId, nodes: all, ts: Date.now(), generation: genBefore, frames });
  latestByTab.set(tabId, token);
  // 只留最近 20 份快照，防止 token 无限增长
  if (snapshots.size > 20) {
    const oldest = [...snapshots.keys()].slice(0, snapshots.size - 20);
    oldest.forEach((k) => snapshots.delete(k));
  }
  // —— Muse 第 4 项：按 mode 出不同视图 ——
  // full（默认，老行为）：整份节点 + 分页
  // interactive：只留可交互 + 关键文本（体积小，AI 日常用）
  // diff：与上一次相比的 added/removed/changed；变化太大或 generation 不匹配 → 回退 interactive
  // visual：附 visualSuggested + 提示（真正截图由 MCP screenshot 做）
  const prev = lastSnapshotByTab.get(tabId);
  lastSnapshotByTab.set(tabId, { token, generation: genBefore, nodes: all, ts: Date.now() });
  const base = { generation: genBefore, viewport, onlyVisible: onlyVisible !== false, token, tabId,
    frames: allFrames ? frames.map((f) => ({ id: f.id, url: f.url.slice(0, 120), name: f.name })) : undefined,
    mode,
    ...(hidden ? { hidden: hidden.items, hiddenCount: hidden.count, hiddenTruncated: hidden.truncated, hiddenNote: HIDDEN_NOTE } : {}) };
  if (mode === "interactive") {
    let list = compressInteractive(all, { max, limit: limit > 0 ? limit : 0 });
    if (query) {
      const q = String(query).toLowerCase();
      list = list.filter((n) => (String(n.name || "") + " " + String(n.role || "") + " " + String(n.value || "")).toLowerCase().includes(q));
    }
    return { ok: true, ...base, nodes: list, total: list.length, count: list.length,
      note: "interactive 模式：只列可交互元素与关键文本（省 token）；要全部节点用 mode=full" };
  }
  if (mode === "diff") {
    const useDiff = prev && prev.generation === genBefore;
    if (!useDiff) {
      const list = compressInteractive(all, { max });
      return { ok: true, ...base, mode: "interactive", nodes: list, count: list.length, total: list.length,
        diffFallback: prev ? "generation 已变（页面导航过），没有可比的上一次快照；给的是当前 interactive 快照"
          : "这是这个标签的第一份快照，没有可比的；给的是 interactive 快照" };
    }
    const d = diffSnapshots(prev.nodes, all);
    if (isTooLargeDiff(d)) {
      const list = compressInteractive(all, { max });
      return { ok: true, ...base, mode: "interactive", nodes: list, count: list.length, total: list.length,
        diffFallback: "变化太大（超过阈值），直接给当前 interactive 快照" };
    }
    // 新 ref 可点：added/changed 里给 next.ref；removed 只给旧 ref 和名字（不要去点）
    return { ok: true, ...base, mode: "diff", diff: d,
      added: d.added, removed: d.removed, changed: d.changed, unchanged: d.unchanged,
      note: "diff：added/changed 的 ref 是这次快照的新编号，可直接点；removed 的是旧编号，不要点" };
  }
  if (mode === "visual") {
    const v = suggestVisual(all);
    return { ok: true, ...base, mode: "visual", visualSuggested: v.suggested, ...(v.reason ? { visualReason: v.reason } : {}),
      page: pageOf(token, { limit, offset }),
      note: "要真截图请调 MCP 的 screenshot 工具（toFile=true 落盘）；点击仍按 snapshot 的 ref" };
  }
  const page = pageOf(token, { limit, offset });
  const visual = suggestVisual(all);
  return { ...page, generation: genBefore, viewport, onlyVisible: onlyVisible !== false,
    ...(visual.suggested ? { visualSuggested: true, visualReason: visual.reason } : {}),
    ...(hidden ? { hidden: hidden.items, hiddenCount: hidden.count, hiddenTruncated: hidden.truncated, hiddenNote: HIDDEN_NOTE } : {}),
    frames: allFrames ? frames.map((f) => ({ id: f.id, url: f.url.slice(0, 120), name: f.name })) : undefined };
}

/** 把已存快照切一页返回（ref 保持不变，多页可以拼成一整张树）。 */
export function pageOf(token, { limit = 150, offset = 0 } = {}) {
  const s = snapshots.get(token);
  if (!s) return { ok: false, error: "快照不存在或已过期" };
  const total = s.nodes.length;
  const size = Number(limit) > 0 ? Math.min(Number(limit), 500) : 150;
  const start = Math.max(0, Math.min(Number(offset) || 0, total));
  const nodes = s.nodes.slice(start, start + size);
  const next = start + nodes.length;
  return {
    ok: true, token, tabId: s.tabId, generation: s.generation,
    stale: snapshotStaleReason(s, { generation: currentGeneration(s.tabId) }) !== null,
    nodes,
    count: nodes.length, offset: start, total,
    nextOffset: next < total ? next : null,
    truncated: next < total,
  };
}

// 没传 token 就用该标签最新的一份快照（AI 不需要手动带 token）
export function getSnapshot(tabId, token) {
  const key = token || latestByTab.get(tabId);
  if (!key) return null;
  const s = snapshots.get(key);
  if (!s || s.tabId !== tabId) return null;
  return s;
}

export function nodeAt(tabId, token, ref) {
  const s = getSnapshot(tabId, token);
  if (!s) {
    return {
      error: token
        ? "编号快照已过期，请重新 snapshot 后再操作"
        : "还没有该标签的编号快照，请先调用 snapshot",
      stale: Boolean(token),
    };
  }
  const stale = snapshotStaleReason(s, {
    generation: currentGeneration(tabId),
    latestToken: latestByTab.get(tabId),
    token: token || latestByTab.get(tabId),
  });
  if (stale) return { error: stale, stale: true, generation: s.generation };
  const node = s.nodes.find((n) => n.ref === ref);
  if (!node) return { error: `编号 ${ref} 不在快照里（本快照共 ${s.nodes.length} 项）` };
  return { node, token: token || latestByTab.get(tabId), generation: s.generation, frames: s.frames || [] };
}

export function clearSnapshots(tabId) {
  for (const [k, v] of snapshots) if (v.tabId === tabId) snapshots.delete(k);
  latestByTab.delete(tabId);
  generations.delete(tabId);
  lastSnapshotByTab.delete(tabId);
}

// 仅供单测注入状态（生产代码不要用）
export const __test = { snapshots, latestByTab, collectHiddenNodes, generations };
