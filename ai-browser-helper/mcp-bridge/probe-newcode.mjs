// 判断扩展是否跑的新代码：先看工具清单，再直接检查 Submit 按钮的 DOM 属性
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "probe-new", version: "1.0.0" });
await client.connect(transport);
const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

const tools = await client.listTools();
console.log("工具数:", (tools.tools || []).length, "含 reload_extension:", (tools.tools || []).some((t) => t.name === "reload_extension"));

let b = null;
for (let i = 0; i < 40; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("扩展没连上"); await client.close(); process.exit(1); }

const o = J(T(await call("open", { browserId: BID, url: "https://www.w3schools.com/html/html_forms.asp" })));
const tabId = o.tabId;
await wait(4000);

// 用 cdp 看 Submit 按钮的 DOM 属性（contextualRisk 靠这些）
const info = J(T(await call("cdp", {
  browserId: BID, tabId, method: "Runtime.evaluate",
  params: {
    expression: `(() => {
      const bs = [...document.querySelectorAll('button,input[type=submit]')];
      return bs.slice(0, 6).map(b => ({
        tag: b.tagName, type: b.getAttribute('type'), id: b.id,
        cls: String(b.className||'').slice(0,60),
        text: (b.textContent||b.value||'').trim().slice(0,20),
        inForm: !!b.closest('form')
      }));
    })()`,
    returnByValue: true,
  },
})));
console.log("页面上按钮:", JSON.stringify(info?.result?.result?.value || info).slice(0, 600));
await client.close();
process.exit(0);
