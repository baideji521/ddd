// 全量验证：这轮 6 项改动 + 之前的改进
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const transport = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const client = new Client({ name: "verify-all", version: "1.0.0" });
await client.connect(transport);
const T = (r) => (r?.content || []).filter((c) => c.type === "text").map((c) => c.text).join("\n");
const J = (s) => { try { return JSON.parse(s); } catch { return null; } };
const call = (n, a) => client.callTool({ name: n, arguments: a });
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const BID = "port-17601";
const results = [];
const note = (name, ok, detail) => { results.push(ok); console.log(`${ok ? "✅" : "❌"} ${name} — ${detail}`); };

// 工具清单
const tools = await client.listTools();
const names = (tools.tools || []).map((t) => t.name).sort();
note("工具清单", names.length >= 18, `${names.length} 个: ${names.join(", ")}`);

// 等扩展
let b = null;
for (let i = 0; i < 30; i++) {
  b = J(T(await call("browsers", {})));
  if (b?.browsers?.length) break;
  await wait(1000);
}
if (!b?.browsers?.length) { console.log("❌ 扩展没连上"); await client.close(); process.exit(1); }
note("扩展在线", true, b.browsers[0].name);

// 开一个测试页
const o = J(T(await call("open", { browserId: BID, url: "https://image.baidu.com" })));
const tabId = o.tabId;
await wait(2500);

// ===== 1. 真实字节统计（有图 vs 无图）=====
await call("snapshot", { browserId: BID, tabId, onlyVisible: false });
await call("console_network", { browserId: BID, clear: true });
await call("goto", { browserId: BID, tabId, url: "https://image.baidu.com" });
await wait(4000);
let cn = J(T(await call("console_network", { browserId: BID })));
const withImg = cn?.summary || {};
note("1a) 有图模式字节统计", (withImg.bytes || 0) > 0,
  `bytes=${withImg.bytes} requests=${withImg.requests} Image=${withImg.byType?.Image || 0}`);
const withImgBytes = withImg.bytes || 0, withImgImage = withImg.byType?.Image || 0;

// ===== 2. 双层屏蔽：url 模式（默认，低开销）=====
let blk = J(T(await call("block", { browserId: BID, tabId, categories: ["images", "media", "fonts"] })));
note("2a) block url 模式", Boolean(blk?.ok) && blk?.mode === "url", `mode=${blk?.mode} urls=${(blk?.urls || []).slice(0, 4).join(",")}`);
note("2b) url 模式不启用 Fetch", !blk?.types, blk?.types ? "仍在用 Fetch" : "未启用 Fetch（开销低）✓");

await call("console_network", { browserId: BID, clear: true });
await call("goto", { browserId: BID, tabId, url: "https://image.baidu.com" });
await wait(4000);
cn = J(T(await call("console_network", { browserId: BID })));
const noImg = cn?.summary || {};
note("2c) 无图模式字节数", true,
  `bytes=${noImg.bytes} requests=${noImg.requests} Image=${noImg.byType?.Image || 0}`);
const saveRatio = withImgBytes > 0 ? Math.round((1 - (noImg.bytes || 0) / withImgBytes) * 100) : 0;
note("2d) 屏蔽后字节变少", (noImg.bytes || 0) < withImgBytes,
  `${withImgBytes} → ${noImg.bytes} 字节（省了 ${saveRatio}%）`);
note("2e) 屏蔽后 Image 请求变少", (noImg.byType?.Image || 0) < withImgImage,
  `Image ${withImgImage} → ${noImg.byType?.Image || 0}`);

// ===== 3. 快照 onlyVisible =====
const s1 = J(T(await call("snapshot", { browserId: BID, tabId, onlyVisible: true })));
const s2 = J(T(await call("snapshot", { browserId: BID, tabId, onlyVisible: false })));
note("3a) onlyVisible 生效", (s1?.total || 0) < (s2?.total || 0),
  `可见 ${s1?.total} 个 < 全量 ${s2?.total} 个`);
note("3b) 快照带 viewport", Boolean(s1?.viewport), JSON.stringify(s1?.viewport || null));

// ===== 4. 截图落盘 =====
const shot = J(T(await call("screenshot", { browserId: BID, tabId, toFile: true })));
note("4) 截图落盘", Boolean(shot?.ok && shot?.file),
  shot?.ok ? `文件 ${shot.file}，${shot.bytes} 字节` : JSON.stringify(shot).slice(0, 150));

// ===== 5. 恢复屏蔽 =====
const rsv = J(T(await call("block", { browserId: BID, tabId, categories: [] })));
note("5) 恢复全部资源", Boolean(rsv?.ok), JSON.stringify(rsv).slice(0, 100));

// ===== 6. 通用 cdp =====
const cdpRes = J(T(await call("cdp", { browserId: BID, tabId, method: "Page.getLayoutMetrics" })));
note("6) 通用 cdp", Boolean(cdpRes?.ok), `ok=${cdpRes?.ok}`);

console.log(`\n=== 汇总：通过 ${results.filter(Boolean).length}/${results.length} ===`);
await client.close();
process.exit(0);
