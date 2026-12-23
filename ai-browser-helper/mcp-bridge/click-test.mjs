// 专门验证：点击搜索结果标题链接，是否能真的打开目标页
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "click-verify", version: "1.0.0" });
await client.connect(transport);
const textOf = (r) => (r?.content || []).filter(c => c.type === "text").map(c => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });

const BID = "port-17601";
// 用已有的搜索结果页
const tabs = J(textOf(await call("tabs", { browserId: BID })));
const page = (tabs?.tabs || []).find(t => /baidu\.com\/s\?/.test(t.url || ""));
if (!page) { console.log("没有搜索结果页，先开一个"); process.exit(0); }
console.log("结果页:", page.id, page.title);

await new Promise(r => setTimeout(r, 2000)); // 等加载完
const snap = J(textOf(await call("snapshot", { browserId: BID, tabId: page.id, limit: 250 })));
// 找搜索结果标题（heading 或 长名字 link）
const cands = (snap?.nodes || []).filter(n =>
  (n.role === "heading" || n.role === "link") && (n.name || "").length > 8 && !/百度|登录|设置|更多|文库|知道|贴吧|采购|地图|视频|图片|网盘/.test(n.name)
).slice(0, 6);
console.log("候选:", cands.map(c => `${c.ref}:${c.role}:${c.name.slice(0, 30)}`));

for (const c of cands) {
  const r = J(textOf(await call("click", { browserId: BID, ref: c.ref })));
  console.log(`click ref=${c.ref} => ok=${r?.ok} ${r?.error || ("changed=" + r?.changed)}`);
  if (!r?.ok) continue;
  await new Promise(x => setTimeout(x, 3000));
  const t2 = J(textOf(await call("tabs", { browserId: BID })));
  const nt = (t2?.tabs || []).find(t => !(tabs.tabs || []).some(o => o.id === t.id));
  const moved = (t2?.tabs || []).find(t => t.id === page.id);
  if (nt) { console.log("✅ 打开了新标签:", nt.title?.slice(0, 60), "|", (nt.url || "").slice(0, 80)); break; }
  if (moved && moved.url !== page.url) { console.log("✅ 当前标签跳转:", moved.title?.slice(0, 60), "|", (moved.url || "").slice(0, 80)); break; }
  console.log("   未跳转，继续试下一个");
}
await client.close();
process.exit(0);
