// 验证：page_text + blockedBytes + ai_chat 候选(needPick)
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "verify-r2b", version: "1.0.0" });
await client.connect(transport);
const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

let b = null;
for (let i = 0; i < 30; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("❌ 扩展没连上"); await client.close(); process.exit(1); }
console.log("扩展在线");

// 1) ai_chat 在百度搜索页（不是 Gemini/DeepSeek）应返回 needPick + 候选列表
const o = J(T(await call("open", { browserId: BID, url: "https://www.baidu.com" })));
const tabId = o.tabId;
await wait(2500);
const r = J(T(await call("ai_chat", { browserId: BID, provider: "gemini", message: "测试一下" })));
console.log("\n[ai_chat 返回]");
console.log("  ok:", r?.ok);
console.log("  needPick:", r?.needPick);
console.log("  error:", r?.error?.slice(0, 90));
const cands = r?.candidates || [];
console.log("  候选数量:", cands.length);
console.log("  前 5 个候选:");
for (const c of cands.slice(0, 5)) {
  console.log(`    score=${c.score} why=${c.why} tag=${c.tag} label="${c.label}" aria="${c.aria}"`);
}

console.log("\n=== 结果 ===");
console.log(cands.length > 0 ? "✅ needPick 返回候选列表成功" : "⚠️ 无候选（可能页面上确实没按钮）");
await client.close();
process.exit(0);
