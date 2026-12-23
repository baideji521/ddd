// 清掉之前留在 339740728 上的锁（那是上一个进程的 client id，已退出）
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "cleanup-lock", version: "1.0.0" });
await client.connect(transport);
const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";

let b = null;
for (let i = 0; i < 60; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("扩展没连上"); await client.close(); process.exit(1); }

const st = J(T(await call("lock_status", { browserId: BID })));
console.log("当前锁:", JSON.stringify(st?.locks));
const my = st?.myClientId;
console.log("我的 clientId:", my);

// 试着释放那个 tab 的锁（不是我的 → 会拒绝，说明有保护）
for (const l of (st?.locks || [])) {
  const r = J(T(await call("release_lock", { browserId: BID, tabId: l.tabId })));
  console.log(`release_lock tab=${l.tabId}:`, JSON.stringify(r).slice(0, 150));
}

await client.close();
process.exit(0);
