// 资源屏蔽 —— 双层设计（采 ChatGPT + Grok 建议）：
//   日常图片屏蔽走 Network.setBlockedURLs（按扩展名匹配，开销低，不暂停请求）
//   需要按 resourceType 精确判断时才走 Fetch domain（开销高，会暂停每个请求）
// Fetch 的 requestPaused 监听统一放在 events.js 的 beginCapture 里（每次 attach 重新挂）。
import { send } from "./client.js";

// 分类 -> CDP resourceType（Fetch 精确模式用）+ URL 扩展名通配（setBlockedURLs 用）
export const CATEGORIES = {
  images:  { types: ["Image"],            urls: ["*.png", "*.jpg", "*.jpeg", "*.gif", "*.webp", "*.svg", "*.bmp", "*.ico", "*.avif"] },
  media:   { types: ["Media"],            urls: ["*.mp4", "*.webm", "*.mp3", "*.ogg", "*.m4a", "*.avi"] },
  fonts:   { types: ["Font"],             urls: ["*.woff", "*.woff2", "*.ttf", "*.otf", "*.eot"] },
  styles:  { types: ["Stylesheet"],       urls: ["*.css"] },
  scripts: { types: ["Script"],           urls: ["*.js"] },
  xhr:     { types: ["XHR", "Fetch"],     urls: [] },
  other:   { types: ["Other"],            urls: [] },
};

const state = new Map();   // tabId -> Set<category>
const types = new Map();   // tabId -> Set<CDP resourceType>
const counts = new Map();  // tabId -> 被拦次数
const modes = new Map();   // tabId -> "url" | "fetch"

export function isBlockedType(tabId, resourceType) {
  const t = types.get(tabId);
  return Boolean(t && resourceType && t.has(resourceType));
}
export function bumpBlockedCount(tabId) {
  counts.set(tabId, (counts.get(tabId) || 0) + 1);
}
export function blockedCount(tabId) { return counts.get(tabId) || 0; }
export function resetBlockedCount(tabId) { counts.set(tabId, 0); }
export function blockedOf(tabId) { return [...(state.get(tabId) || [])]; }
export function modeOf(tabId) { return modes.get(tabId) || null; }

/**
 * 设置要屏蔽的资源类别；空数组 = 全部恢复。
 * mode: "url"（默认，开销低）| "fetch"（按 resourceType 精确，开销高）
 */
export async function setBlocked(tabId, categories = [], mode = "url") {
  const names = (Array.isArray(categories) ? categories : [])
    .map((c) => String(c).toLowerCase())
    .filter((c) => CATEGORIES[c]);

  if (names.length) state.set(tabId, new Set(names));
  else state.delete(tabId);

  const typeList = [...new Set(names.flatMap((c) => CATEGORIES[c].types))];
  const urlList = [...new Set(names.flatMap((c) => CATEGORIES[c].urls))];
  if (typeList.length) types.set(tabId, new Set(typeList));
  else types.delete(tabId);

  // 先清掉两种模式残留（切模式时很重要）
  await send(tabId, "Network.setBlockedURLs", { urls: [] }).catch(() => {});
  await send(tabId, "Fetch.disable").catch(() => {});

  if (!typeList.length) {
    modes.delete(tabId);
    return { ok: true, blocked: [], mode: null, blockedCount: blockedCount(tabId) };
  }

  // 只有按类型才能拦的（xhr / other）没有 URL 规则，自动退回 Fetch
  const useFetch = mode === "fetch" || urlList.length === 0;

  if (!useFetch) {
    modes.set(tabId, "url");
    const r = await send(tabId, "Network.setBlockedURLs", { urls: urlList });
    if (r.__cdpError) return { ok: false, error: r.__cdpError };
    return { ok: true, blocked: names, mode: "url", urls: urlList, blockedCount: blockedCount(tabId) };
  }

  modes.set(tabId, "fetch");
  const r = await send(tabId, "Fetch.enable", {
    patterns: typeList.map((t) => ({ urlPattern: "*", resourceType: t, requestStage: "Request" })),
  });
  if (r.__cdpError) return { ok: false, error: r.__cdpError };
  return { ok: true, blocked: names, mode: "fetch", types: typeList, blockedCount: blockedCount(tabId) };
}

/** attach/导航后重新应用（CDP 会话重连后设置会丢）。 */
export async function reapplyBlocking(tabId) {
  const cur = state.get(tabId);
  if (!cur || !cur.size) return;
  await setBlocked(tabId, [...cur], modes.get(tabId) || "url");
}

export function clearBlockingState(tabId) {
  state.delete(tabId);
  types.delete(tabId);
  counts.delete(tabId);
  modes.delete(tabId);
}
