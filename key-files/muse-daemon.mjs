// daemon v7 clickfix + unnamed-interactive kept (2026-12-22): error codes + proof (title/url/loaded), no fake ok.
// Codes: OK E1001 format E1003 unknown tool E1005 bad args E2001 timeout
// E2004 page not loaded E2005 extension down E2006 element not found
// E2007 nav failed E9999 internal
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import fs from "fs";
import http from "http";
const INBOX = "D:\\ai-browser-helper\\mcp-bridge\\muse-cmd.json";
const OUT = "D:\\ai-browser-helper\\mcp-bridge\\muse-out.json";
const PORT = 17699;
const TOOLS = new Set(["browsers","tabs","goto","snapshot","click","type","press","scroll","select","upload","wait","inspect","pending","task","ai_chat","block","admin","closeTab","debug","screenshot","console","dialog","downloads","evaluate","cookies_export","cookies_import","cookies_delete","storage","network","network_intercept","hover","drag","rightclick","dblclick","emulate","pause","pause_status","resume"]);
const DEBUG_ALIAS = {screenshot:"screenshot",console:"console",dialog:"dialog",downloads:"downloads",evaluate:"evaljs",cookies_export:"cookies_export",cookies_import:"cookies_import",cookies_delete:"cookies_delete",storage:"storage",network:"network",network_intercept:"network_intercept",hover:"hover",drag:"drag",rightclick:"rightclick",dblclick:"dblclick",emulate:"emulate"};
const t = new StdioClientTransport({ command: "C:\\Program Files\\nodejs\\node.exe", args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"] });
const c = new Client({ name: "muse-daemon", version: "9.0.0" });
await c.connect(t);
const T = (r) => (r?.content || []).filter(x => x.type === "text").map(x => x.text).join("\n");
const INTERACTIVE = new Set(["button","link","textbox","searchbox","combobox","checkbox","radio","menuitem","tab","option","switch","slider","spinbutton","listitem","treeitem","image","img","figure","video","audio","canvas","svg","iframe","details","summary","label","draggable","menu","toolbar","tablist","dialog"]);
const sleep = ms => new Promise(r => setTimeout(r, ms));
function codeOf(msg) {
  const s = String(msg || "");
  if (/not found.*[Tt]ool|[Tt]ool .*not found/.test(s)) return "E1003";
  if (/没有可操控|扩展|no browser|not connected/i.test(s)) return "E2005";
  if (/找不到|没找到|stale|已变化|no element/i.test(s)) return "E2006";
  if (/timeout|超时/i.test(s)) return "E2001";
  if (/invalid|expected|required/i.test(s)) return "E1005";
  return "E9999";
}
function compact(tool, raw, args = {}) {
  let j; try { j = JSON.parse(raw); } catch { return raw.slice(0, 4000); }
  if (tool === "tabs" && Array.isArray(j.tabs))
    return { current: j.current, tabs: j.tabs.map(x => ({ id: x.id, title: String(x.title||"").slice(0,60), url: String(x.url||"").slice(0,120) })) };
  if (tool === "snapshot" && Array.isArray(j.nodes)) {
    const nodes = j.nodes;
    const limit = Math.min(Math.max(Number(args.limit) || 40, 1), 1000);
    const picked = [...nodes.filter(n => INTERACTIVE.has(n.role)), ...nodes.filter(n => !INTERACTIVE.has(n.role))].slice(0, limit);
    const out = { tabId: j.tabId, token: j.token || null, generation: j.generation ?? null, total: j.total ?? j.nodes.length, shown: picked.length, frames: j.frames || [],
      nodes: picked.map(n => { const o={ref:n.ref,role:n.role,name:String(n.name||("("+n.role+")")).slice(0,args.text?500:80)}; if(n.value)o.value=n.value; if(n.checked!=null)o.checked=n.checked; if(n.selected!=null)o.selected=n.selected; if(n.expanded!=null)o.expanded=n.expanded; if(n.disabled)o.disabled=true; if(n.focused)o.focused=true; if(INTERACTIVE.has(n.role))o.interactive=true; if(n.dom)o.dom=true; if(n.tag)o.tag=n.tag; if(n.src)o.src=n.src; if(n.sessionId||(n.frameChain&&n.frameChain.length))o.inFrame=true; if(n.frameId)o.frameId=n.frameId; if(n.rect)o.rect=[n.rect.left,n.rect.top,n.rect.right,n.rect.bottom]; return o; }) };
    if (args.text) {
      const seen = new Set(), parts = [];
      for (const n of j.nodes) { const s = String(n.name || "").trim();
        if (!s || INTERACTIVE.has(n.role) || seen.has(s)) continue; seen.add(s); parts.push(s); }
      out.text = parts.join("\n").slice(-12000);
    }
    return out;
  }
  if (j && typeof j === "object") { const s = JSON.stringify(j); const cap = ["debug","console","network","cookies_export","downloads"].includes(tool) ? 30000 : 4000; return s.length > cap ? s.slice(0,cap) : j; }
  return j;
}
async function tabsNow(agentId="main") {  // ABH-PARALLEL-20261223 按号查标签
  try { const tj = JSON.parse(T(await c.callTool({ name: "tabs", arguments: {agent_id:agentId} })));
    return Array.isArray(tj.tabs) ? tj : null; } catch { return null; }
}
function hostOf(u) { try { return new URL(u).hostname; } catch { return ""; } }
// proof: wait until a tab matching target url has non-empty title+url
async function waitLoaded(targetUrl, tabId, agentId="main") {
  const host = hostOf(targetUrl); const t0 = Date.now();
  for (let i = 0; i < 30; i++) {
    const tj = await tabsNow(agentId);
    if (tj) {
      const cand = tj.tabs.filter(x => x.url && x.title &&
        (host ? hostOf(x.url) === host || x.url.includes(host) : true));
      const hit = tabId ? cand.find(x => x.id === tabId) : cand[cand.length - 1];  // ABH-PARALLEL 有tabId只认自己的,不串别人同站标签
      if (hit) return { loaded: true, tabId: hit.id, title: String(hit.title).slice(0,80),
                         url: String(hit.url).slice(0,160), waitedMs: Date.now()-t0, tabs: tj.tabs.length };
    }
    await sleep(100);
  }
  const tj = await tabsNow(agentId);
  return { loaded: false, waitedMs: Date.now()-t0, tabs: tj ? tj.tabs.length : 0,
           state: tj ? tj.tabs.map(x => ({id:x.id,title:String(x.title||"").slice(0,40),url:String(x.url||"").slice(0,80)})) : [] };
}
async function callToolTimeout(name, args, ms = 45000) {
  return Promise.race([c.callTool({ name, arguments: args }),
    sleep(ms).then(() => { throw new Error("E2001 timeout " + ms + "ms tool=" + name); })]);
}
async function runOne(cmd) {
  const t0 = Date.now();
  const fail = (code, error, extra={}) => ({ id: cmd.id, tool: cmd.tool, ok: false, code, error, ms: Date.now()-t0, ...extra });
  if (!cmd.tool || typeof cmd.tool !== "string") return fail("E1001", "missing tool");
  if (!TOOLS.has(cmd.tool)) return fail("E1003", "unknown tool: " + cmd.tool);
  let args = { ...(cmd.args || {}) };
  if (!args.agent_id) args.agent_id = cmd.agent || "main"; // ABH-PARALLEL-20261223 真传编号,不再全员main
  if (cmd.tool === "snapshot") { if (args.allFrames === undefined) args.allFrames = true; if (args.onlyVisible === undefined) args.onlyVisible = false; }
  if (cmd.tool === "goto") {
    if (!args.url) return fail("E1005", "goto needs args.url");
    // TAB_LIMIT_5 (Ha 2026-12-22): browser tabs max 5. Reuse same-host tab, never keep opening new;
    // at limit close duplicate/newtab/unrelated oldest first, else reuse oldest non-current.
    if (args.tabId === undefined && !args.forceNewTab) {
      try {
        const tj = await tabsNow(args.agent_id);
        if (tj && Array.isArray(tj.tabs)) {
          let tabs = tj.tabs;
          const host = hostOf(args.url);
          const same = host ? tabs.filter(x => hostOf(x.url||"") === host) : [];
          if (same.length) { args.tabId = same[same.length-1].id; args.newTab = false; }
          else if (tabs.length >= 5) {
            const seen = new Set(); const cand = [];
            for (const x of tabs) {
              const h = hostOf(x.url||"");
              if (!x.url || x.url.startsWith("chrome://newtab") || x.url === "about:blank" || (h && seen.has(h))) cand.push(x);
              if (h) seen.add(h);
            }
            for (const x of cand) {
              if (tabs.length < 5) break;
              if (x.id === tj.current) continue;
              try { await c.callTool({name:"closeTab", arguments:{agent_id:"main", tabId:x.id}}); tabs = tabs.filter(y=>y.id!==x.id); } catch {}
            }
            if (tabs.length >= 5) {
              if (args.agent_id && args.agent_id !== "main") return fail("E2006", "ABH-PARALLEL 标签已达上限5且无本号可复用标签,不抢别人标签;先关本号旧标签或等空位 tabs=" + tabs.length);
              const reuse = tabs.find(x => x.id !== tj.current) || tabs[0];
              if (reuse) { args.tabId = reuse.id; args.newTab = false; }
            } else args.newTab = true;
          } else if (args.newTab === undefined) args.newTab = true;
        } else if (args.newTab === undefined) args.newTab = true;
      } catch { if (args.newTab === undefined) args.newTab = true; }
    }
  }
  try {
    if (cmd.tool === "press" && /^control\+w$/i.test(String(args.key || ""))) {
      cmd.tool = "closeTab"; args = args.tabId ? { tabId: args.tabId, agent_id: args.agent_id } : { agent_id: args.agent_id };  // ABH-PARALLEL
    }
    let mcpTool = cmd.tool, mcpArgs = args;
    if (DEBUG_ALIAS[cmd.tool]) { mcpTool = "debug"; const {tabId, ...rest} = args; mcpArgs = {tabId, agent_id: args.agent_id||"main", op: DEBUG_ALIAS[cmd.tool], params: rest}; }
    else if (cmd.tool === "debug") { const {tabId, op, params, ...rest} = args; mcpArgs = {tabId, agent_id: args.agent_id||"main", op, params: {...rest, ...(params||{})}}; }
    let raw = T(await callToolTimeout(mcpTool, mcpArgs));
    if (cmd.tool === "snapshot") {
      for (let i = 0; i < 3; i++) {
        let jj = null; try { jj = JSON.parse(raw); } catch {}
        const tot = jj ? (jj.total ?? (jj.nodes || []).length) : 99; const hasCtl = jj && (jj.nodes||[]).some(n=>['button','link','textbox','combobox','checkbox'].includes(n.role)); if (!jj || tot > 5 || hasCtl) break;
        await sleep(200);
        raw = T(await callToolTimeout(cmd.tool, args));
      }
    }
    // MCP-level errors arrive as text, not exceptions: never fake ok
    if (/^MCP error|Tool .* not found/.test(raw.trim()))
      return fail(codeOf(raw), raw.trim().slice(0, 300));
    let j = null; try { j = JSON.parse(raw); } catch {}
    if (j && j.ok === false) return fail(codeOf(j.error), String(j.error || "failed").slice(0,300));
    const out = { id: cmd.id, tool: cmd.tool, ok: true, code: "OK", error: null,
                  ms: Date.now()-t0, data: compact(cmd.tool, raw, args) };
    if (cmd.tool === "goto") {
      const proof = await waitLoaded(args.url, (j && (j.tabId ?? j.id)) ?? args.tabId, args.agent_id);
      Object.assign(out, proof); out.ms = Date.now()-t0;
      if (!proof.loaded) return fail("E2004", "page not loaded: title/url empty after wait", proof);
    } else if (["click","type","press","scroll","select","snapshot"].includes(cmd.tool)) {
      const tj = await tabsNow(args.agent_id);
      if (tj) { const cur = tj.tabs.find(x => x.id === (args.tabId ?? tj.current));  // ABH-PARALLEL 回执认本号标签不认当前页
        if (cur) { out.url = String(cur.url||"").slice(0,160); out.title = String(cur.title||"").slice(0,80);
                   out.loaded = !!(cur.url && cur.title); out.tabId = cur.id; } }
      if (cmd.tool === "snapshot" && out.data && out.data.total === 0)
        return fail("E2004", "snapshot empty: page not loaded", { url: out.url, title: out.title });
    }
    return out;
  } catch (e) {
    const s = String(e && e.message || e);
    return fail(s.startsWith("E2001") ? "E2001" : codeOf(s), s.slice(0, 300));
  }
}
async function runCmd(cmd) {
  if (Array.isArray(cmd.batch)) { const results = [];
    for (const sub of cmd.batch) results.push(await runOne({ id: sub.id || cmd.id, tool: sub.tool, args: sub.args }));
    const bad = results.find(r => !r.ok);
    return { id: cmd.id, ok: !bad, code: bad ? bad.code : "OK",
             error: bad ? bad.error : null, results }; }
  return runOne(cmd);
}
const _srv=http.createServer((req, res) => {
  if (req.url === "/health") { res.writeHead(200, {"Content-Type":"application/json"});
    return res.end(JSON.stringify({ok:true,code:"OK",daemon:"v9"})); }
  if (req.method !== "POST" || req.url !== "/cmd") { res.writeHead(404); return res.end(); }
  let body = ""; req.on("data", d => body += d);
  req.on("end", async () => { try { const cmd = JSON.parse(body || "{}"); const out = await runCmd(cmd);
      res.writeHead(200, {"Content-Type":"application/json"}); res.end(JSON.stringify(out));
    } catch (e) { res.writeHead(200, {"Content-Type":"application/json"});
      res.end(JSON.stringify({ok:false,code:"E1001",error:"bad format: "+String(e).slice(0,200)})); } });
});
_srv.keepAliveTimeout=75000; _srv.headersTimeout=80000; // hub reuses TCP, no per-command connect
_srv.listen(PORT, "127.0.0.1", () => console.log("daemon v6 allFrames-default + unnamed-interactive kept http 127.0.0.1:" + PORT));
let lastId = "";
while (true) {
  try { if (fs.existsSync(INBOX)) { const cmd = JSON.parse(fs.readFileSync(INBOX, "utf8"));
      if (cmd.id && cmd.id !== lastId) { lastId = cmd.id; const out = await runCmd(cmd);
        fs.writeFileSync(OUT, JSON.stringify(out)); console.log("file done", cmd.id); } } }
  catch (e) { console.log("loop err", String(e).slice(0, 200)); }
  await new Promise(r => setTimeout(r, 500));
}
