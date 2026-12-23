// 精确诊断：Submit 按钮点击返回什么（看是否真的走上下文判定）
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "probe-submit", version: "1.0.0" });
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
if (!b?.browsers?.length) { console.log("扩展没连上"); await client.close(); process.exit(1); }
console.log("扩展在线");

const o = J(T(await call("open", { browserId: BID, url: "https://www.w3schools.com/html/html_forms.asp" })));
const tabId = o.tabId;
await wait(3500);

const snap = J(T(await call("snapshot", { browserId: BID, tabId, onlyVisible: false, limit: 400 })));
const btn = (snap?.nodes || []).find((n) => n.role === "button" && /submit/i.test(n.name || ""));
console.log("Submit 按钮:", btn ? JSON.stringify({ ref: btn.ref, role: btn.role, name: btn.name }) : "未找到");
if (!btn) { await client.close(); process.exit(0); }

// 用 cdp 查它的 DOM 属性（type/id/class/是否在 form 里）
const info = J(T(await call("cdp", {
  browserId: BID, tabId, method: "Runtime.evaluate",
  params: {
    expression: `(() => {
      const b = [...document.querySelectorAll('button,input[type=submit]')].find(x => /submit/i.test(x.textContent||x.value||''));
      if (!b) return null;
      const f = b.closest('form');
      return { tag: b.tagName, type: b.getAttribute('type'), id: b.id, cls: String(b.className||'').slice(0,80),
               inForm: !!f, formText: f ? (f.innerText||'').slice(0,120) : '', host: location.hostname };
    })()`,
    returnByValue: true,
  },
})));
console.log("按钮 DOM 信息:", JSON.stringify(info?.result?.result?.value || info).slice(0, 400));

const c = J(T(await call("click", { browserId: BID, ref: btn.ref })));
console.log("\nclick 返回:", JSON.stringify(c).slice(0, 400));

await client.close();
process.exit(0);
