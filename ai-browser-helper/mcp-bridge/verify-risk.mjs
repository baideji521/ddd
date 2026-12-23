// 专门验证：危险按钮分级确认 + 普通点击仍然正常
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "verify-risk", version: "1.0.0" });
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

// 打开一个带「提交/发送」按钮的页面：百度搜索页有「百度一下」不会命中危险词
// 改用 GitHub 登录页（有 Sign in = 不含危险词）… 换成必应搜索页的搜索按钮？
// 最稳：打开百度首页，搜「表单提交测试」页面太随机。
// 改用 baidu 首页：按钮名「百度一下」不命中。
// 所以用 GitHub 的搜索框 + 回车不需要点危险按钮。
// 改用 w3school 的按钮演示页（有 Submit 按钮）
const o = J(T(await call("open", { browserId: BID, url: "https://www.w3schools.com/html/tryit.asp?filename=tryhtml_form_submit" })));
console.log("打开表单演示页 tabId=", o?.tabId);
await wait(3000);

let snap = J(T(await call("snapshot", { browserId: BID, tabId: o.tabId, limit: 200 })));
let risky = (snap?.nodes || []).find((n) => /提交|发送|submit|send/i.test(n.name || ""));
if (!risky) {
  // 换百度首页 — 搜一下「HTML 表单提交」再找
  console.log("演示页没找到表单按钮，改去百度首页试");
  const o2 = J(T(await call("open", { browserId: BID, url: "https://www.baidu.com" })));
  await wait(2500);
  snap = J(T(await call("snapshot", { browserId: BID, tabId: o2.tabId, limit: 200 })));
  risky = (snap?.nodes || []).find((n) => /发送|提交|submit|send/i.test(n.name || ""));
}
console.log("找到危险按钮:", risky ? `${risky.ref}「${risky.name}」` : "无");

if (risky) {
  const c1 = J(T(await call("click", { browserId: BID, ref: risky.ref })));
  console.log("不带 allowDangerous →", JSON.stringify(c1).slice(0, 260));
  if (c1?.needsConfirm) {
    console.log("✅ 分级确认生效：level =", c1.level);
  } else {
    console.log("❌ 没拦住");
  }
} else {
  console.log("⚠️ 没找到可测的危险按钮");
}

// 普通元素点击仍然要能成功
const snap2 = J(T(await call("snapshot", { browserId: BID, tabId: o?.tabId, limit: 200 })));
const normal = (snap2?.nodes || []).find((n) => n.role === "link" && (n.name || "").length > 5 && !/发送|提交/.test(n.name || ""));
console.log("普通链接候选:", normal ? `${normal.ref}「${normal.name.slice(0,30)}」` : "无");
if (normal) {
  const c2 = J(T(await call("click", { browserId: BID, ref: normal.ref })));
  console.log("普通点击 →", JSON.stringify(c2).slice(0, 200));
  console.log(c2?.ok ? "✅ 普通点击正常" : `❌ 普通点击失败: ${c2?.error}`);
}

await client.close();
process.exit(0);
