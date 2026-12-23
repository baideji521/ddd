const $ = (id) => document.getElementById(id);
const nameEl = $("browserName");
const portEl = $("port");
const portHint = $("portHint");
const statusText = $("statusText");
const dot = $("dot");
const tabInfo = $("tabInfo");
const pauseBtn = $("pause");
const lastAction = $("lastAction");
const browserList = $("browserList");
const tzEnabledEl = $("tzLangEnabled");
const tzSelectEl = $("tzSelect");
const tzHintEl = $("tzLangHint");
const tzBadgeEl = $("tzLangBadge");

const ask = (message) => new Promise((resolve) => {
  chrome.runtime.sendMessage(message, (r) => resolve(r ?? null));
});

function paint(s) {
  if (!s) {
    statusText.textContent = "后台没响应";
    dot.className = "dot bad";
    return;
  }
  dot.className = "dot " + (s.connected ? "ok" : s.conflict ? "bad" : "");
  statusText.textContent = s.connected
    ? (s.paused ? "已连接 · 已暂停" : "已连接 · AI 正在操控")
    : (s.conflict ? "端口撞了，换个端口" : "等你开 MCP，自动连");
  if (document.activeElement !== nameEl) nameEl.value = s.browserName || "";
  if (document.activeElement !== portEl) portEl.value = s.port || 17601;
  portHint.className = "hint" + (s.conflict ? " error" : "");
  portHint.textContent = s.conflict
    ? `端口 ${s.port} 被占用，换 17601–17610 里的其他端口。`
    : "默认 17601；多个浏览器各占一个端口。";
  const tz = s.tzLang || { enabled: true, timezone: "America/Los_Angeles", language: "en-US" };
  tzEnabledEl.checked = tz.enabled !== false;
  tzSelectEl.value = tz.timezone || "America/Los_Angeles";
  tzSelectEl.disabled = !tzEnabledEl.checked;
  tzBadgeEl.textContent = tzEnabledEl.checked ? "US 已开启" : "已关闭";
  tzBadgeEl.style.color = tzEnabledEl.checked ? "var(--ok)" : "var(--bad)";
  tzHintEl.textContent = tzEnabledEl.checked ? ("已开启：" + tzSelectEl.value + " · en-US，刷新页面生效。") : "已关闭：不强制时区语言，刷新页面生效。";
  tabInfo.textContent = s.tabTitle || "暂无";
  pauseBtn.disabled = !s.tabId;
  pauseBtn.textContent = s.paused ? "恢复操控" : "暂停操控";
  if (s.lastAction) lastAction.textContent = s.lastAction;

  const list = Array.isArray(s.browsers) ? s.browsers : [];
  if (!list.length) {
    browserList.innerHTML = '<div class="browser-empty">还没有浏览器连上小桥</div>';
  } else {
    browserList.replaceChildren(...list.map((b) => {
      const row = document.createElement("div");
      row.className = "browser-item";
      const n = document.createElement("span");
      n.textContent = b.name || "未命名";
      const p = document.createElement("span");
      p.className = "port";
      p.textContent = b.port;
      row.append(n, p);
      return row;
    }));
  }
}

async function refresh() { paint(await ask({ type: "status" })); }

nameEl.addEventListener("change", async () => {
  await ask({ type: "setName", name: nameEl.value.trim() });
  await refresh();
});
portEl.addEventListener("change", async () => {
  await ask({ type: "setPort", port: Number(portEl.value) });
  await refresh();
});
pauseBtn.addEventListener("click", async () => {
  await ask({ type: "togglePause" });
  await refresh();
});

refresh();
setInterval(refresh, 1500);

async function saveTzLang() {
  const cfg = { enabled: tzEnabledEl.checked, timezone: tzSelectEl.value, language: "en-US" };
  tzSelectEl.disabled = !cfg.enabled;
  tzBadgeEl.textContent = cfg.enabled ? "US 已开启" : "已关闭";
  tzHintEl.textContent = cfg.enabled ? ("已开启：" + cfg.timezone + " · en-US，刷新页面生效。") : "已关闭：不强制时区语言，刷新页面生效。";
  await ask({ type: "setTzLang", tzLang: cfg });
  await refresh();
}
tzEnabledEl.addEventListener("change", saveTzLang);
tzSelectEl.addEventListener("change", saveTzLang);
