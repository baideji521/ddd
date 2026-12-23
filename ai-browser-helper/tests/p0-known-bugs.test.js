import { test } from "node:test";
import assert from "node:assert/strict";
import { providerTab, isProviderUrl } from "../src/recipes/ai-chat.js";
import { EventBus } from "../src/cdp/event-bus.js";

test("ai_chat 只认 provider 站点标签，不退回活动标签", () => {
  const tabs = [
    { id: 1, url: "https://chatgpt.com/c/abc", active: true },
    { id: 2, url: "https://gemini.google.com/app" },
  ];
  assert.equal(providerTab("gemini", tabs).id, 2);
  assert.equal(providerTab("deepseek", tabs), null);
  assert.equal(isProviderUrl("gemini", "https://chatgpt.com/"), false);
  assert.equal(isProviderUrl("deepseek", "https://chat.deepseek.com/"), true);
});

test("下载等全局事件按标签查时不被过滤", () => {
  const bus = new EventBus();
  bus.push({ tabId: null, type: "download_completed", payload: { downloadId: 1 } });
  bus.push({ tabId: 7, type: "tab_created", payload: {} });
  bus.push({ tabId: 8, type: "tab_created", payload: {} });
  const evs = bus.since(0, { tabId: 7 });
  assert.deepEqual(evs.map((e) => e.type), ["download_completed", "tab_created"]);
});
