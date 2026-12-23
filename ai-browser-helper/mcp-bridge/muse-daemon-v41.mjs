import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import fs from "fs";
import http from "http";
const INBOX = "D:\\ai-browser-helper\\mcp-bridge\\muse-cmd.json";
const OUT = "D:\\ai-browser-helper\\mcp-bridge\\muse-out.json";
const PORT = 17699;
const t = new StdioClientTransport({ command: "C:\\Program Files\\nodejs\\node.exe", args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"] });
const c = new Client({ name: "muse-daemon", version: "4.0.0" });
await c.connect(t);
const T = (r) => (r?.content || []).filter(x => x.type === "text").map(x => x.text).join("\n");
const INTERACTIVE = new Set(["button","link","textbox","searchbox","combobox","checkbox","radio","menuitem","tab","option","switch","slider"]);
function compact(tool, raw, args = {}) {
  let j; try { j = JSON.parse(raw); } catch { return raw.slice(0, 4000); }
  if (tool === "tabs" && Array.isArray(j.tabs))
    return { current: j.current, tabs: j.tabs.map(x => ({ id: x.id, title: String(x.title||"").slice(0,60), url: String(x.url||"").slice(0,120) })) };
  if (tool === "snapshot" && Array.isArray(j.nodes)) {
    const nodes = j.nodes.filter(n => n.name && (INTERACTIVE.has(n.role) || n.role === "StaticText" || n.role === "heading"));
    const limit = Math.min(Math.max(Number(args.limit) || 80, 1), 1000);
    const picked = [...nodes.filter(n => INTERACTIVE.has(n.role)), ...nodes.filter(n => !INTERACTIVE.has(n.role))].slice(0, limit);
    const out = { tabId: j.tabId, total: j.nodes.length, shown: picked.length,
      nodes: picked.map(n => ({ ref: n.ref, role: n.role, name: String(n.name).slice(0, args.text ? 500 : 80), interactive: INTERACTIVE.has(n.role), rect: n.rect ? [n.rect.left, n.rect.top, n.rect.right, n.rect.bottom] : null })) };
    if (args.text) {
      const seen = new Set(), parts = [];
      for (const n of j.nodes) {
        const s = String(n.name || "").trim();
        if (!s || INTERACTIVE.has(n.role) || seen.has(s)) continue;
        seen.add(s); parts.push(s);
      }
      out.text = parts.join("\n").slice(-12000);
    }
    return out;
  }
  if (j && typeof j === "object") { const s = JSON.stringify(j); return s.length > 4000 ? s.slice(0,4000) : j; }
  return j;
}
async function runOne(cmd) {
  const t0 = Date.now();
  try {
    const args = { ...(cmd.args || {}) };
    if (cmd.tool === "goto" && args.newTab === undefined && args.tabId === undefined) args.newTab = true;
    let raw = T(await c.callTool({ name: cmd.tool, arguments: args }));
    if ((cmd.tool === "type" || cmd.tool === "click") && /stale|已变化/.test(raw)) {
      const snap = JSON.parse(T(await c.callTool({ name: "snapshot", arguments: {} })));
      const box = (snap.nodes || []).find(n => n.role === "textbox" || n.role === "searchbox");
      if (box) raw = T(await c.callTool({ name: cmd.tool, arguments: { ...args, ref: box.ref } }));
    }
    let ok = true, err = null;
    try { const j = JSON.parse(raw); if (j && j.ok === false) { ok = false; err = j.error || "failed"; } } catch {}
    const out = { id: cmd.id, tool: cmd.tool, ok, ms: Date.now() - t0, data: compact(cmd.tool, raw, args) };
    if (!ok) out.hint = /没有可操控|扩展/.test(String(err)) ? "扩展没连上：等几秒重试，或让Ha看扩展是否启用" : /找不到|没找到/.test(String(err)) ? "元素没找到：先snapshot看ref，再用ref操作" : "先snapshot确认页面状态再重试";
    if (["click","type","press","goto","scroll","select"].includes(cmd.tool)) {
      try { const tj = JSON.parse(T(await c.callTool({ name: "tabs", arguments: {} })));
        const cur = (tj.tabs || []).find(x => x.id === tj.current);
        if (cur) { out.url = String(cur.url||"").slice(0,160); out.title = String(cur.title||"").slice(0,80); } } catch {}
    }
    return out;
  } catch (e) { return { id: cmd.id, tool: cmd.tool, ok: false, ms: Date.now() - t0, error: String(e).slice(0,500), hint: "先snapshot确认页面状态再重试" }; }
}
async function runCmd(cmd) {
  if (Array.isArray(cmd.batch)) { const results = [];
    for (const sub of cmd.batch) results.push(await runOne({ id: sub.id || cmd.id, tool: sub.tool, args: sub.args }));
    return { id: cmd.id, ok: results.every(r => r.ok), results }; }
  return runOne(cmd);
}
http.createServer((req, res) => {
  if (req.url === "/health") { res.writeHead(200, {"Content-Type":"application/json"}); return res.end(JSON.stringify({ok:true,daemon:"v4"})); }
  if (req.method !== "POST" || req.url !== "/cmd") { res.writeHead(404); return res.end(); }
  let body = ""; req.on("data", d => body += d);
  req.on("end", async () => { try { const cmd = JSON.parse(body || "{}"); const out = await runCmd(cmd);
      res.writeHead(200, {"Content-Type":"application/json"}); res.end(JSON.stringify(out));
    } catch (e) { res.writeHead(500, {"Content-Type":"application/json"}); res.end(JSON.stringify({ok:false,error:String(e).slice(0,300)})); } });
}).listen(PORT, "127.0.0.1", () => console.log("daemon v4 http 127.0.0.1:" + PORT));
let lastId = "";
while (true) {
  try { if (fs.existsSync(INBOX)) { const cmd = JSON.parse(fs.readFileSync(INBOX, "utf8"));
      if (cmd.id && cmd.id !== lastId) { lastId = cmd.id; const out = await runCmd(cmd);
        fs.writeFileSync(OUT, JSON.stringify(out)); console.log("file done", cmd.id); } } }
  catch (e) { console.log("loop err", String(e).slice(0, 200)); }
  await new Promise(r => setTimeout(r, 500));
}
