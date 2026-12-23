// AI 鼠标：在页面上画一个可见的 AI 光标，标出 AI 正在操作哪里。
// 走 CDP Runtime.evaluate 注入（附加了调试的标签就能注入，不需要 host 权限）。
// 光标是 fixed 定位的 shadow DOM 元素，不污染页面样式、不吃鼠标事件。
import { send } from "./client.js";

const HOST_ID = "__abh_ai_cursor_host";

/** 页面内：建立光标（幂等）。必须自包含，会被序列化后在页面里执行。 */
export function pageShowCursor() {
  if (document.getElementById("__abh_ai_cursor_host")) return true;
  const host = document.createElement("div");
  host.id = "__abh_ai_cursor_host";
  host.style.cssText =
    "position:fixed;left:0;top:0;width:0;height:0;z-index:2147483647;pointer-events:none;";
  const shadow = host.attachShadow({ mode: "closed" });
  shadow.innerHTML = `
    <style>
      .ai-cursor { position: fixed; left: 0; top: 0; width: 24px; height: 24px;
        transform: translate(-2px, -2px); transition: transform .14s ease-out;
        filter: drop-shadow(0 2px 5px rgba(0,0,0,.4)); }
      .ai-ring { position: fixed; left: 0; top: 0; width: 36px; height: 36px;
        margin: -18px 0 0 -18px; border: 2px solid #1a73e8; border-radius: 50%; opacity: 0; }
      .ai-ring.ping { animation: ai-ping .55s ease-out; }
      @keyframes ai-ping { 0% { transform: scale(.35); opacity: .95; } 100% { transform: scale(1.7); opacity: 0; } }
      .ai-badge { position: fixed; left: 0; top: 0; padding: 2px 7px; border-radius: 6px;
        background: #1a73e8; color: #fff; font: 600 11px/1.5 system-ui, "Microsoft YaHei", sans-serif;
        white-space: nowrap; letter-spacing: .2px; }
    </style>
    <svg class="ai-cursor" viewBox="0 0 24 24" width="24" height="24">
      <path d="M3 2l7.6 18.2 2.6-7.2 7.2-2.6L3 2z" fill="#1a73e8" stroke="#fff" stroke-width="1.5" stroke-linejoin="round"/>
    </svg>
    <div class="ai-ring"></div>
    <div class="ai-badge">AI</div>`;
  document.documentElement.appendChild(host);
  window.__abhCursor = { x: -200, y: -200, shadow };
  return true;
}

/** 页面内：把光标挪到视口坐标，clicking=true 时闪波纹并把标签改成「AI 点击」。 */
export function pageMoveCursor(x, y, clicking) {
  const st = window.__abhCursor;
  if (!st || !st.shadow) return false;
  const svg = st.shadow.querySelector(".ai-cursor");
  const badge = st.shadow.querySelector(".ai-badge");
  const ring = st.shadow.querySelector(".ai-ring");
  if (svg) svg.style.transform = `translate(${x - 2}px, ${y - 2}px)`;
  if (badge) {
    badge.style.transform = `translate(${x + 18}px, ${y + 16}px)`;
    badge.textContent = clicking ? "AI 点击" : "AI";
    badge.style.background = clicking ? "#e25050" : "#1a73e8";
  }
  if (clicking && ring) {
    ring.style.transform = `translate(${x}px, ${y}px)`;
    ring.classList.remove("ping");
    void ring.offsetWidth;
    ring.classList.add("ping");
  }
  st.x = x; st.y = y;
  return true;
}

/** 页面内：隐藏光标。 */
export function pageHideCursor() {
  const host = document.getElementById("__abh_ai_cursor_host");
  if (host) host.remove();
  window.__abhCursor = null;
  return true;
}

const evalIn = async (tabId, fnSource, args = []) => {
  const r = await send(tabId, "Runtime.evaluate", {
    expression: `(${fnSource})(${args.map((a) => JSON.stringify(a)).join(",")})`,
    returnByValue: true,
  });
  return r.__cdpError ? { ok: false, error: r.__cdpError } : { ok: true, value: r.result?.value };
};

export const SHOW_SRC = pageShowCursor.toString();
export const MOVE_SRC = pageMoveCursor.toString();
export const HIDE_SRC = pageHideCursor.toString();

/** 确认光标已注入（没有就注入）。 */
export async function ensureCursor(tabId) {
  return evalIn(tabId, SHOW_SRC);
}

/** 把光标移到视口坐标；没注入过会先注入。 */
export async function moveCursor(tabId, x, y, clicking = false) {
  await evalIn(tabId, SHOW_SRC);
  return evalIn(tabId, MOVE_SRC, [x, y, Boolean(clicking)]);
}

/** 隐藏光标。 */
export async function hideCursor(tabId) {
  return evalIn(tabId, HIDE_SRC);
}
