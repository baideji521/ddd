// offscreen document 保活（对标 chrome-bridge 的 20s 心跳 + nekoro 的 content_scripts 心跳，2026-12-19）
// 为什么：MV3 的 service worker 空闲 30s 就被 Chrome 杀掉；alarms 最小周期 30s（Chrome 120+）且不够快。
// 这个 offscreen 页活在隐藏文档里（DOM+定时器不会被回收），每 15 秒给 SW 发一条消息把它「戳醒」，
// SW 醒着 → WebSocket 连接就不会断、debugger 会话也不会失效。
const INTERVAL_MS = 15000;

function tick() {
  try {
    chrome.runtime.sendMessage({ type: "abh-keepalive" }, () => { void chrome.runtime.lastError; });
  } catch {}
}

setInterval(tick, INTERVAL_MS);
tick();
console.log("[abh keepalive] offscreen 已启动，每", INTERVAL_MS, "ms 戳一次 SW");
