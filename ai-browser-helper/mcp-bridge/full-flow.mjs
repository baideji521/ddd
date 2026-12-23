// 完整流程验证：打开百度 → 搜索「天气」→ 点开第一条结果 → 截图 → 控制台/网络
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import fs from "node:fs";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "full-flow", version: "1.0.0" });
await client.connect(transport);

const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

// 0. 等扩展连上小桥（最多 30 秒）
let b = null;
for (let i = 0; i < 30; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) {
  console.log("❌ 扩展没有连上小桥（等30秒仍为空）；请检查扩展是否已加载/刷新");
  await client.close();
  process.exit(1);
}
console.log("0) 扩展在线:", JSON.stringify(b.browsers));

// 1. 打开百度
let r = J(T(await call("open", { browserId: BID, url: "https://www.baidu.com" })));
if (!r?.ok) { console.log("❌ open 失败:", JSON.stringify(r)); await client.close(); process.exit(1); }
const tabId = r.tabId;
console.log("1) 打开百度，tabId =", tabId);
await wait(2500);

// 2. 搜「天气」
r = J(T(await call("snapshot", { browserId: BID, tabId })));
if (!r?.ok) { console.log("❌ snapshot 失败:", JSON.stringify(r)); await client.close(); process.exit(1); }
const tb = (r.nodes || []).find((n) => n.role === "textbox");
if (!tb) { console.log("❌ 没找到输入框"); await client.close(); process.exit(1); }
console.log("2) 输入框 ref =", tb?.ref);
let j = J(T(await call("type", { browserId: BID, ref: tb.ref, text: "天气" })));
console.log("   输入:", JSON.stringify(j?.typed || j?.error));
await wait(600);
j = J(T(await call("press", { browserId: BID, key: "Enter" })));
console.log("3) 回车:", j?.pressed || j?.error);
await wait(4000);

let tabs = J(T(await call("tabs", { browserId: BID })));
let page = (tabs.tabs || []).find((t) => t.id === tabId);
console.log("4) 结果页:", page?.title, "|", (page?.url || "").slice(0, 70));

// 3. 点开第一条搜索结果
const snap = J(T(await call("snapshot", { browserId: BID, tabId, limit: 300 })));
const links = (snap?.nodes || [])
  .filter((n) => n.role === "link" && (n.name || "").length > 6)
  .filter((n) => !/百度|登录|设置|更多|热搜|换一换|新闻|贴吧|地图|视频|图片|网盘|文库|知道|采购|学术|翻译|反馈|投诉/.test(n.name));
console.log("5) 候选链接:", links.slice(0, 5).map((l) => `${l.ref}:${l.name.slice(0, 25)}`));

let opened = null;
for (const l of links.slice(0, 8)) {
  const c = J(T(await call("click", { browserId: BID, ref: l.ref })));
  console.log(`   click ref=${l.ref} → ok=${c?.ok} ${c?.error || ("changed=" + c?.changed)}`);
  if (!c?.ok) continue;
  await wait(3500);
  const t2 = J(T(await call("tabs", { browserId: BID })));
  const nt = (t2.tabs || []).find((t) => !(tabs.tabs || []).some((o) => o.id === t.id));
  const mv = (t2.tabs || []).find((t) => t.id === tabId);
  if (nt) { opened = { kind: "新标签", t: nt }; break; }
  if (mv && mv.url !== page.url) { opened = { kind: "当前标签跳转", t: mv }; break; }
  console.log("   未跳转，试下一个");
}
if (opened) {
  console.log(`6) ✅ ${opened.kind}: ${opened.t.title?.slice(0, 60)} | ${(opened.t.url || "").slice(0, 70)}`);
} else {
  console.log("6) ❌ 点击搜索结果后没有跳转");
}

// 4. 截图
const target = opened?.t?.id || tabId;
const shot = await call("screenshot", { browserId: BID, tabId: target });
const img = (shot?.content || []).find((c) => c.type === "image");
if (img?.data) {
  const buf = Buffer.from(img.data, "base64");
  fs.writeFileSync("D:\\ai-browser-helper\\tests\\screenshot-fullflow.png", buf);
  console.log("7) ✅ 截图 PNG", buf.length, "字节 → tests/screenshot-fullflow.png");
} else {
  console.log("7) ❌ 截图失败:", T(shot).slice(0, 150));
}

// 5. 控制台 / 网络
const cn = J(T(await call("console_network", { browserId: BID })));
console.log("8) console_network: console =", cn?.console?.length, " network =", cn?.network?.length);

await client.close();
process.exit(0);
