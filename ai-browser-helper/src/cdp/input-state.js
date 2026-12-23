// 鼠标按下补偿（Muse 第 5 项补强 #3，2026-12-19）
// 问题：click 派发了 mousePressed 之后，如果 dialog/弹窗把 CDP 挂住（gate 中断），
//       页面可能停留在「鼠标一直按着」的状态 → 后续拖拽/选文本误操作。
// 纯逻辑状态机（无 CDP 依赖，可单测）：
//   - markPressed(tab, {x,y,button})  按下成功 → 记录位置
//   - markReleased(tab)               松开成功 → 清状态
//   - markNeedsRelease(tab)           被中断/结果不明 → 标记「需要补一次 mouseReleased」
//   - needsRelease(tab)               是否还有没补的 release
//   - takeRelease(tab)                取出待补的坐标（补发成功后调用 clearRelease）

const states = new Map(); // tabId -> { pressed, x, y, button, needsRelease, at }

export function getInputState(tabId) { return states.get(tabId) || null; }
export function resetInputState(tabId) { states.delete(tabId); }

export function markPressed(tabId, { x = 0, y = 0, button = "left" } = {}) {
  states.set(tabId, { pressed: true, x: Number(x) || 0, y: Number(y) || 0, button, needsRelease: false, at: Date.now() });
  return states.get(tabId);
}

export function markReleased(tabId) {
  const s = states.get(tabId);
  if (!s) return null;
  s.pressed = false; s.needsRelease = false; s.at = Date.now();
  return s;
}

/** gate 中断 / cdp 超时结果不明：若还按着，就标 needsRelease。 */
export function markNeedsRelease(tabId) {
  const s = states.get(tabId);
  if (!s) return null;
  s.needsRelease = Boolean(s.pressed);
  return s;
}

export function needsRelease(tabId) {
  const s = states.get(tabId);
  return Boolean(s && s.pressed && s.needsRelease);
}

/** 取出待补发的位置（给 background 发 mouseReleased 用）。没有就 null。 */
export function takeRelease(tabId) {
  const s = states.get(tabId);
  if (!s || !s.pressed || !s.needsRelease) return null;
  return { x: s.x, y: s.y, button: s.button || "left" };
}

/** 补发成功：清 pressed 与 needsRelease。 */
export function clearRelease(tabId) {
  const s = states.get(tabId);
  if (!s) return;
  s.pressed = false; s.needsRelease = false; s.at = Date.now();
}

/** 给 background 判定用：有未补的 release 时，写动作要不要拦住？ */
export function blocksWrite(tabId) { return needsRelease(tabId); }
