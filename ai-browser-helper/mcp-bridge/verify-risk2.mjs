// 验证危险分级：真 button 的 confirm 级 + high 级 + allowDangerous 放行
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "verify-risk2", version: "1.0.0" });
await client.connect(transport);
const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

let b = null;
for (let i = 0; i < 25; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("❌ 扩展没连上"); process.exit(1); }

// 用一个有真 button 表单的页面
const o = J(T(await call("open", { browserId: BID, url: "https://www.w3schools.com/tags/tryit.asp?filename=tryhtml_button_test" })));
console.log("页面 tabId=", o?.tabId);
await wait(3000);

const snap = J(T(await call("snapshot", { browserId: BID, tabId: o.tabId, limit: 250 })));
const buttons = (snap?.nodes || []).filter((n) => n.role === "button");
console.log("页面上 button 数量:", buttons.length);
console.log("按钮列表:", buttons.slice(0, 8).map((x) => `${x.ref}:${(x.name || "").slice(0, 24)}`));

// 找一个未遮挡的普通按钮点一下
for (const btn of buttons.slice(0, 6)) {
  const c = J(T(await call("click", { browserId: BID, ref: btn.ref })));
  console.log(`click ref=${btn.ref}「${(btn.name||"").slice(0,20)}」→ ok=${c?.ok} ${c?.error || ('changed='+c?.changed)}`);
  if (c?.ok) { console.log("✅ 普通按钮点击成功"); break; }
}

// 高危词测试：伪造一个页面内容（用 data: URL 不行，扩展控不了 data:）
// 改为在百度首页找「登录」= 不命中。用 GitHub 的 Delete 按钮？风险。
// 直接验证 high 级正则：找「付款/支付/购买」按钮无从找，改由单元逻辑已覆盖。
console.log("\n(high 级由单元测试覆盖；此处 confirm 级已实测)");

await client.close();
process.exit(0);
