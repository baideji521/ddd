// 无密钥 WebSocket 客户端：扩展常驻重试连接本地小桥，AI 开 MCP 拉起小桥后自动连上。
const DEFAULT_PORT = 17601;
const KEY_NAME = "abh";
const KEY_PORT = "abh_port";

export async function loadConfig() {
  const items = await chrome.storage.local.get([KEY_NAME, KEY_PORT]);
  const port = Number(items[KEY_PORT]) || DEFAULT_PORT;
  return { browserName: String(items[KEY_NAME] || ""), port };
}

export async function saveName(name) {
  await chrome.storage.local.set({ [KEY_NAME]: String(name || "").trim() });
}
export async function savePort(port) {
  const value = Number(port);
  if (!Number.isInteger(value) || value < 17601 || value > 17610) return { ok: false };
  await chrome.storage.local.set({ [KEY_PORT]: value });
  return { ok: true, port: value };
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// 由 background 调用：持续尝试连接，连接成功后把 ws 交给 onConnected 回调。
export async function connectLoop(onConnected, onStatus) {
  let failCount = 0;
  let backoff = 800;
  for (;;) {
    try {
      const { port, browserName } = await loadConfig();
      const url = `ws://127.0.0.1:${port}`;
      onStatus?.({ connected: false, port, browserName });
      const ws = new WebSocket(url);
      const ok = await new Promise((resolve) => {
        const timer = setTimeout(() => { try { ws.close(); } catch {} resolve(false); }, 1500);
        ws.onopen = () => { clearTimeout(timer); resolve(true); };
        ws.onerror = () => { clearTimeout(timer); resolve(false); };
      });
      if (ok) {
        // onopen 之后、send 之前连接可能已断：先看状态，不让它招
        if (ws.readyState !== 1) { await sleep(200); continue; }
        try {
          ws.send(JSON.stringify({ type: "hello", browserId: `port-${port}`, browserName, port }));
        } catch { await sleep(200); continue; }
        onStatus?.({ connected: true, port, browserName });
        const wasDown = failCount > 0;
        failCount = 0; backoff = 800;   // 连上了：退避重置
        if (wasDown) console.info("[AI好帮手浏览器] 小桥重连成功");
        await onConnected(ws, { port, browserName });
        onStatus?.({ connected: false, port, browserName });
      }
    } catch {
      // 小桥没起来，正常：按退避等一会儿再试
    }
    // 指数退避：800ms → 1.6s → 3.2s … 上限 30s；连续失败 8 次后就放慢到 30s
    failCount += 1;
    if (failCount === 1) console.debug("[AI好帮手浏览器] 小桥未连上，稍后重试");
    await sleep(backoff);
    backoff = Math.min(backoff * 2, 30000);
  }
}
