// 快照压缩 / diff / 视觉兜底建议（Muse 第 4 项，2026-12-19）
// 纯函数，不碰 CDP：输入是 simplifyAX 产出的节点数组（{ref, role, name, ...}）。
// 设计（来自 Muse）：
//   - interactive 模式：只留可交互元素 + 关键文本（标题/表单标签/提示），空字段省略、名称截短
//   - diff 模式：节点指纹用 frameId+backendNodeId+role+name（不用会变的 ref），
//     输出 added / removed / changed；旧 ref 只报不复点
//   - 视觉兜底：无名称图标按钮 / canvas / svg / img 可点击区 时才建议看截图

// 真正可点的角色（比 simplifyAX 的 INTERACTIVE 更严：不含 heading/text）
const ACTIONABLE = new Set([
  "button", "link", "textbox", "combobox", "checkbox", "radio", "tab", "menuitem",
  "switch", "slider", "searchbox", "option", "treeitem", "spinbutton", "listbox",
]);
// 关键文本角色：标题、提示
const KEY_TEXT = new Set(["heading", "alert", "status", "note", "cell", "columnheader", "rowheader"]);
const MAX_NAME = 60;

export function isActionableRole(role) { return ACTIONABLE.has(String(role || "").toLowerCase()); }

/** 节点指纹：不依赖 ref（ref 每次重编，会变）。 */
export function nodeKey(n) {
  return [
    n.frameId || "", n.backendNodeId ?? "", String(n.role || "").toLowerCase(),
    String(n.name || "").replace(/\s+/g, " ").trim().toLowerCase(),
  ].join("|");
}

/** 压缩成「interactive」视图：只留可交互元素 + 关键文本；空字段省略，name 截短。 */
export function compressInteractive(nodes, { max = 60, keepKeyText = true, limit = 0 } = {}) {
  const out = [];
  for (const n of nodes || []) {
    const role = String(n.role || "").toLowerCase();
    const actionable = ACTIONABLE.has(role);
    const keyText = keepKeyText && KEY_TEXT.has(role) && n.name;
    if (!actionable && !keyText) continue;
    const item = { ref: n.ref, role: n.role };
    if (n.name) item.name = String(n.name).slice(0, max);
    if (n.value) item.value = String(n.value).slice(0, max);
    if (n.disabled) item.disabled = true;
    if (n.checked) item.checked = true;
    if (n.expanded) item.expanded = true;
    if (n.focused) item.focused = true;
    if (n.occluded) item.occluded = true;
    if (n.sessionId) item.inFrame = true;
    if (n.rect) item.rect = n.rect;
    out.push(item);
    if (limit > 0 && out.length >= limit) break;
  }
  return out;
}

/**
 * diff 两份快照。
 * 返回 { added:[ref...], removed:[{ref,name}...], changed:[{ref,what}...], unchanged:count }
 */
export function diffSnapshots(prev, next) {
  const prevList = prev || [];
  const nextList = next || [];
  const prevKeys = new Map(prevList.map((n) => [nodeKey(n), n]));
  const nextKeys = new Map(nextList.map((n) => [nodeKey(n), n]));

  const added = [];
  for (const n of nextList) if (!prevKeys.has(nodeKey(n))) added.push({ ref: n.ref, role: n.role, name: n.name || "" });

  const removed = [];
  for (const n of prevList) if (!nextKeys.has(nodeKey(n))) removed.push({ ref: n.ref, role: n.role, name: n.name || "" });

  const changed = [];
  for (const n of nextList) {
    const old = prevKeys.get(nodeKey(n));
    if (!old) continue;
    const what = [];
    if (Boolean(old.disabled) !== Boolean(n.disabled)) what.push(`disabled: ${Boolean(old.disabled)} -> ${Boolean(n.disabled)}`);
    if (Boolean(old.checked) !== Boolean(n.checked)) what.push(`checked: ${Boolean(old.checked)} -> ${Boolean(n.checked)}`);
    if (Boolean(old.expanded) !== Boolean(n.expanded)) what.push(`expanded: ${Boolean(old.expanded)} -> ${Boolean(n.expanded)}`);
    if (String(old.value || "") !== String(n.value || "")) what.push(`value: "${old.value || ""}" -> "${n.value || ""}"`);
    // ChatGPT 评审 #10：指纹不变不代表交互信息没变 —— 节点「移动」（rect 变了）也要报出来
    if (old.rect && n.rect) {
      const moved = Math.abs((old.rect.left || 0) - (n.rect.left || 0)) > 2
        || Math.abs((old.rect.top || 0) - (n.rect.top || 0)) > 2;
      if (moved) what.push(`moved: (${old.rect.left},${old.rect.top}) -> (${n.rect.left},${n.rect.top})`);
    }
    if (Boolean(old.occluded) !== Boolean(n.occluded)) what.push(`occluded: ${Boolean(old.occluded)} -> ${Boolean(n.occluded)}`);
    if (what.length) changed.push({ ref: n.ref, name: n.name || "", what });
  }
  const unchanged = nextList.length - added.length - changed.length;
  return { added, removed, changed, unchanged: Math.max(0, unchanged) };
}

/**
 * 视觉兜底建议：快照里「没有名字的可交互元素 / canvas / svg / img」才建议看截图。
 * 返回 { suggested:boolean, reason?:string, candidates?:number }
 */
export function suggestVisual(nodes) {
  let anonymous = 0;
  let canvas = 0;
  for (const n of nodes || []) {
    const role = String(n.role || "").toLowerCase();
    if (role === "canvas" || role === "img" || role === "svg" || role === "image") canvas += 1;
    const clickable = ACTIONABLE.has(role) || n.clickable === true;
    if (clickable && !String(n.name || "").trim()) anonymous += 1;
  }
  if (canvas > 0) return { suggested: true, reason: `页面有 ${canvas} 个 canvas/svg/img 区域，快照看不到里面`, candidates: canvas };
  if (anonymous > 0) return { suggested: true, reason: `有 ${anonymous} 个可点元素没有名字（图标按钮），截图里能看见`, candidates: anonymous };
  return { suggested: false };
}

/** 变化是否大到该直接给完整快照而不是 diff（变化超过阈值就看全量）。 */
export function isTooLargeDiff(diff, { addedRatio = 0.5, min = 5 } = {}) {
  if (!diff) return false;
  const total = diff.added.length + diff.removed.length + diff.changed.length;
  return total >= min && total > addedRatio * (total + diff.unchanged);
}
