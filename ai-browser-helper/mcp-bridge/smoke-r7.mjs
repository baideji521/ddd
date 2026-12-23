// 第 7 轮冒烟：自动重载 + 新命令可用性 + 读页面
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const t = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const c = new Client({ name: "smoke-r7", version: "1.0.0" });
await c.connect(t);
const T = (r) => (r?.content || []).filter((x) => x.type === "text").map((x) => x.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => c.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

let b = null;
for (let i = 0; i < 90; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("❌ 扩展没连上"); process.exit(1); }
console.log("扩展在线");

const tools = await c.listTools();
const names = (tools.tools || []).map((x) => x.name);
console.log("工具数:", names.length);
for (const n of ["set_file", "downloads", "cancel_download", "lock_heartbeat", "force_unlock", "evaluate_config", "reconnect_debugger", "page_text", "reload_extension"]) {
  console.log(`  ${names.includes(n) ? "✅" : "❌"} ${n}`);
}

// 自动重载，让扩展加载新代码
const rl = J(T(await call("reload_extension", { browserId: BID })));
console.log("\nreload_extension:", rl?.ok ? "ok" : JSON.stringify(rl));
for (let i = 0; i < 40; i++) { await wait(1000); const bb = J(T(await call("browsers", {}))); if (bb?.browsers?.length) { console.log(`重载后 ${i + 1}s 连上`); break; } }

// 验证新命令
for (const [n, a] of [
  ["evaluate_config", {}],
  ["downloads", {}],
  ["reconnect_debugger", {}],
  ["lock_status", {}],
]) {
  const r = J(T(await call(n, { browserId: BID, ...a })));
  console.log(`${n}:`, JSON.stringify(r).slice(0, 180));
}

// 验证 goto + page_text
const o = J(T(await call("open", { browserId: BID, url: "https://www.baidu.com" })));
await wait(2500);
const pt = J(T(await call("page_text", { browserId: BID, tabId: o.tabId, maxLength: 500 })));
console.log("\npage_text:", pt?.ok ? `${pt.length} 字` : JSON.stringify(pt).slice(0, 100));

await c.close();
process.exit(0);
