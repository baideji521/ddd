// BitBrowser executor bridge v2: Local API 54345 + CDP, AI-helper style snapshot/click/type/press.
// MCP endpoint /mcp needs x-api-key (enable auth in Bit settings). Token read from config only.
import fs from 'fs'; import os from 'os'; import path from 'path';
let tool=null, args={}; const DAEMON = process.argv[2]==='--daemon';
if(!DAEMON){ const req=JSON.parse(process.argv[2]||'{}'); tool=req.tool; args=req.args||{}; }
const API = 'http://127.0.0.1:54345';
function token() { try { const c = JSON.parse(fs.readFileSync(path.join(process.env.APPDATA, 'BitBrowser', 'config.json'), 'utf8'));
  for (const k of Object.keys(c)) if (/token|api.?key/i.test(k) && typeof c[k] === 'string' && c[k].length > 8) return c[k]; } catch {} return null; }
async function post(p, b) { const h = { 'Content-Type': 'application/json' }; const tk = token(); if (tk) h['x-api-key'] = tk;
  const r = await fetch(API + p, { method: 'POST', headers: h, body: JSON.stringify(b || {}) }); return { status: r.status, json: await r.json().catch(() => null) }; }
async function envs() { const r = await post('/browser/list', { page: 0, pageSize: 50 }); if (!r.json?.success) throw new Error('list failed ' + r.status);
  return r.json.data.list; }
async function pick() { const list = await envs();
  const e = args.id ? list.find(x => x.id === args.id) : args.name ? list.find(x => x.name === args.name) : args.seq ? list.find(x => x.seq === args.seq) : list[0];
  if (!e) throw new Error('env not found'); return e; }
const stateFile = path.join(os.tmpdir(), 'bitbrowser-cdp.json');
const refsFile = path.join(os.tmpdir(), 'bitbrowser-refs.json');
function loadJson(f) { try { return JSON.parse(fs.readFileSync(f, 'utf8')); } catch { return {}; } }
async function openEnv(e) { const r = await post('/browser/open', { id: e.id });
  if (!r.json?.success) throw new Error('open failed ' + JSON.stringify(r.json).slice(0, 200));
  const st = loadJson(stateFile); st[e.id] = r.json.data.http; fs.writeFileSync(stateFile, JSON.stringify(st));
  return r.json.data; }
async function cdpHttp(e) { const st = loadJson(stateFile); if (st[e.id]) { try { const r = await fetch(`http://${st[e.id]}/json/list`); if (r.ok) return st[e.id]; } catch {} }
  return (await openEnv(e)).http; }
async function pageWs(e) { const http = await cdpHttp(e); const tabs = await (await fetch(`http://${http}/json/list`)).json();
  const pages = tabs.filter(x => x.type === 'page');
  const p = args.url ? pages.find(x => x.url.includes(args.url)) : pages[pages.length - 1] || pages[0];
  return { http, pages: pages.map(x => ({ title: x.title, url: x.url })), page: p }; }
const cdpCache = new Map(); // wsUrl -> {ws,send,ready} resident CDP long connection, reused per command
function cdp(wsUrl) { const hit = cdpCache.get(wsUrl);
  if (hit && hit.ws.readyState === 1) return Promise.resolve(hit);
  if (hit) cdpCache.delete(wsUrl);
  return new Promise((res, rej) => { const ws = new WebSocket(wsUrl); let id = 0; const pend = new Map();
  const entry = { ws, reused:false, send: (method, params = {}) => new Promise((r, rj) => { const i = ++id; pend.set(i, r);
    try { ws.send(JSON.stringify({ id: i, method, params })); } catch(e){ pend.delete(i); rj(e); } }) };
  ws.onmessage = ev => { const m = JSON.parse(ev.data); if (pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } };
  ws.onclose = () => { if (cdpCache.get(wsUrl) === entry) cdpCache.delete(wsUrl);
    for (const r of pend.values()) r({ error:{message:'cdp closed'} }); pend.clear(); };
  ws.onerror = rej; ws.onopen = () => { cdpCache.set(wsUrl, entry); res(entry); }; }); }
const INTER = new Set(['button','link','textbox','checkbox','radio','combobox','listbox','option','menuitem','tab','switch','slider','spinbutton','InputTime','searchbox','image','figure','video','canvas','svg','iframe','label','form','group','heading']);
const sleep = ms => new Promise(r => setTimeout(r, ms));
function prop(n, name) { const p = (n.properties || []).find(x => x.name === name); return p ? p.value?.value : undefined; }
async function axNodes(send) {
  const ax = await send('Accessibility.getFullAXTree');
  const all = ax.result?.nodes || [];
  const seen = new Map();
  const nodes = all.filter(n => INTER.has(n.role?.value)).map((n, i) => {
    const role = n.role.value, name = n.name?.value || '';
    const key = role + '|' + name.toLowerCase(); const occ = seen.get(key) || 0; seen.set(key, occ + 1);
    const out = { ref: i + 1, role, name, value: n.value?.value ?? '', occ, backendDOMNodeId: n.backendDOMNodeId };
    const checked = prop(n, 'checked'); if (checked !== undefined) out.checked = checked === true || checked === 'true';
    if (prop(n, 'disabled')) out.disabled = true;
    if (prop(n, 'focused')) out.focused = true;
    return out;
  });
  return { all, nodes };
}
async function evalJs(send, expression) {
  const t = await send('Runtime.evaluate', { expression, returnByValue: true });
  return t.result?.result?.value;
}
async function resolveObject(send, backendDOMNodeId) {
  const r = await send('DOM.resolveNode', { backendNodeId: backendDOMNodeId });
  return r.result?.object?.objectId;
}
async function callOn(send, objectId, fn, fnArgs = []) {
  const r = await send('Runtime.callFunctionOn', { objectId, functionDeclaration: fn, arguments: fnArgs.map(v => ({ value: v })), returnByValue: true });
  if (r.result?.exceptionDetails) throw new Error('callFunctionOn failed: ' + (r.result.exceptionDetails.text || '').slice(0, 200));
  return r.result?.result?.value;
}
// Find target element fresh (identity recheck, never click a different element).
async function findTarget(send, e) {
  let want = null;
  if (args.ref) {
    const saved = loadJson(refsFile)[e.id];
    want = saved?.nodes?.find(n => n.ref === Number(args.ref));
    if (!want) return { error: { ok: false, code: 'E2006', error: 'ref ' + args.ref + ' not in last snapshot, run snapshot first' } };
  } else if (args.name !== undefined || args.role) {
    want = { role: args.role || '', name: args.name || '', occ: args.occ || 0 };
  } else {
    return { error: { ok: false, code: 'E1005', error: tool + ' needs args.ref (from snapshot) or args.name/role' } };
  }
  const { nodes } = await axNodes(send);
  const cands = nodes.filter(n => (!want.role || n.role === want.role) && n.name.toLowerCase() === String(want.name).toLowerCase());
  const node = cands[want.occ || 0];
  if (!node) return { error: { ok: false, code: 'E2006', error: `element not found: ${want.role} "${want.name}" occ=${want.occ || 0}, re-run snapshot` } };
  return { node };
}
const KEYS = { Enter: [13, '\r'], Tab: [9, '\t'], Escape: [27], Backspace: [8], Delete: [46], Space: [32, ' '],
  ArrowDown: [40], ArrowUp: [38], ArrowLeft: [37], ArrowRight: [39], Home: [36], End: [35], PageDown: [34], PageUp: [33] };
async function main() {
  if (tool === 'list') { const list = await envs(); return { envs: list.map(e => ({ seq: e.seq, name: e.name, id: e.id, status: e.status })) }; }
  if (tool === 'mcp') { const tk = token(); if (!tk) return { ok: false, code: 'E2005', error: 'Bit MCP needs x-api-key: enable Local API auth in Bit settings (system settings -> Local API), token not in config yet' };
    const r = await fetch(API + '/mcp', { method: 'POST', headers: { 'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream', 'x-api-key': tk },
      body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: args.method || 'tools/list', params: args.params || {} }) });
    return { status: r.status, body: (await r.text()).slice(0, 4000) }; }
  const e = await pick();
  if (tool === 'open') { const d = await openEnv(e); return { env: e.name, seq: e.seq, http: d.http, coreVersion: d.coreVersion, pid: d.pid }; }
  if (tool === 'close') { const r = await post('/browser/close', { id: e.id }); return { env: e.name, success: !!r.json?.success }; }
  if (tool === 'tabs') { const { pages } = await pageWs(e); return { env: e.name, tabs: pages }; }
  if (!['goto','snapshot','click','type','press','screenshot'].includes(tool))
    return { ok: false, code: 'E1003', error: 'unknown bitbrowser tool: ' + tool };
  const { page } = await pageWs(e); if (!page) throw new Error('no page tab');
  const _cdp = await cdp(page.webSocketDebuggerUrl); const { ws, send } = _cdp;
  try {
    if (!_cdp._enabled) { await send('Page.enable'); await send('Accessibility.enable'); await send('Runtime.enable'); await send('DOM.enable'); _cdp._enabled = true; }
    if (tool === 'goto') {
      const target = args.gotoUrl || args.target || args.url2;
      if (!target) return { ok: false, code: 'E1005', error: 'goto needs args.gotoUrl' };
      await send('Page.navigate', { url: target });
      let info = {}, waited = 0; const limit = args.waitMs || 8000;
      while (waited < limit) { await sleep(500); waited += 500;
        info = await evalJs(send, '({title:document.title,url:location.href,ready:document.readyState})') || {};
        if (info.ready === 'complete' || (info.ready === 'interactive' && info.url && !info.url.startsWith('about:'))) break; }
      if (!info.url || info.url.startsWith('about:') || info.ready === 'loading') return { ok: false, code: 'E2004', error: 'page not loaded after ' + waited + 'ms url=' + info.url + ' ready=' + info.ready, env: e.name, ...info };
      return { env: e.name, ...info, loaded: true, waitedMs: waited };
    }
    if (tool === 'snapshot') {
      const { all, nodes } = await axNodes(send);
      const dom = args.media ? await evalJs(send, `[...document.querySelectorAll('img,video,canvas,svg,iframe')].map(el=>({tag:el.tagName.toLowerCase(),src:(el.src||'').slice(0,120),alt:el.alt||''}))`) : [];
      const info = await evalJs(send, '({title:document.title,url:location.href})') || {};
      const saved = loadJson(refsFile); const entry = { url: info.url, nodes: nodes.map(n => ({ ref: n.ref, role: n.role, name: n.name, occ: n.occ })) };
      if (JSON.stringify(saved[e.id]) !== JSON.stringify(entry)) { saved[e.id] = entry; fs.writeFileSync(refsFile, JSON.stringify(saved)); }
      return { env: e.name, title: info.title, url: info.url, loaded: !!info.title, axTotal: all.length, total: nodes.length, nodes, media: dom };
    }
    if (tool === 'screenshot') {
      const r = await send('Page.captureScreenshot', { format: 'png' });
      const data = r.result?.data; if (!data) return { ok: false, code: 'E2002', error: 'screenshot returned no data' };
      const file = path.join(os.tmpdir(), 'bitbrowser-shot-' + Date.now() + '.png');
      fs.writeFileSync(file, Buffer.from(data, 'base64'));
      return { env: e.name, file, bytes: fs.statSync(file).size };
    }
    if (tool === 'press') {
      const key = args.key; if (!key) return { ok: false, code: 'E1005', error: 'press needs args.key' };
      let modifiers = 0, k = key;
      if (key.includes('+')) { const parts = key.split('+'); k = parts.pop();
        for (const p of parts) modifiers |= { Control: 2, Alt: 1, Shift: 8, Meta: 4 }[p] || 0; }
      const [vk, text] = KEYS[k] || [k.length === 1 ? k.toUpperCase().charCodeAt(0) : 0, k.length === 1 ? k : undefined];
      const base = { key: k, code: k.length === 1 ? 'Key' + k.toUpperCase() : k, windowsVirtualKeyCode: vk, modifiers };
      await send('Input.dispatchKeyEvent', { type: 'keyDown', ...base, ...(text && !modifiers ? { text } : {}) });
      await send('Input.dispatchKeyEvent', { type: 'keyUp', ...base });
      await sleep(300);
      const info = await evalJs(send, '({title:document.title,url:location.href})') || {};
      return { env: e.name, key, ...info };
    }
    // click / type
    const { node, error } = await findTarget(send, e);
    if (error) return error;
    const objectId = await resolveObject(send, node.backendDOMNodeId);
    if (!objectId) return { ok: false, code: 'E2006', error: 'element resolve failed, re-run snapshot' };
    const before = await evalJs(send, '({title:document.title,url:location.href})') || {};
    if (tool === 'click') {
      const state = await callOn(send, objectId, `function(){ this.scrollIntoView({block:'center'}); if(this.focus)this.focus(); this.click();
        return {tag:this.tagName,checked:!!this.checked,value:(this.value??''),text:(this.innerText||this.value||'').slice(0,80)}; }`);
      await sleep(400);
      const after = await evalJs(send, '({title:document.title,url:location.href})') || {};
      const changed = before.url !== after.url || before.title !== after.title || state.checked !== (node.checked || false);
      return { env: e.name, clicked: { ref: node.ref, role: node.role, name: node.name }, ...state, changed, title: after.title, url: after.url };
    }
    // type
    const text = args.text ?? args.value;
    if (text === undefined) return { ok: false, code: 'E1005', error: 'type needs args.text' };
    const state = await callOn(send, objectId, `function(t){ this.scrollIntoView({block:'center'}); if(this.focus)this.focus();
      if(this.isContentEditable){ document.execCommand('selectAll',false,null); document.execCommand('insertText',false,t); }
      else { const proto=this.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;
        const setter=Object.getOwnPropertyDescriptor(proto,'value')?.set;
        if(setter) setter.call(this,t); else this.value=t;
        this.dispatchEvent(new Event('input',{bubbles:true})); this.dispatchEvent(new Event('change',{bubbles:true})); }
      return {tag:this.tagName,value:(this.value??this.innerText??'')}; }`, [String(text)]);
    if (args.submit) { await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, text: '\r' });
      await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 }); await sleep(500); }
    return { env: e.name, typed: { ref: node.ref, role: node.role, name: node.name }, value: state.value, length: String(state.value).length };
  } finally { if (!DAEMON) { try{ws.close();}catch{} } } // daemon: keep CDP connection resident
}
async function runReq(r){ tool=r.tool; args=r.args||{};
  try { const d = await main();
    return (d && d.ok === false) ? d : { ok:true, code:'OK', data:d, daemonPid:process.pid, cdpConns:cdpCache.size };
  } catch(e){ return { ok:false, code:'E9999', error:String(e.message||e).slice(0,300) }; } }
if (DAEMON) { // resident: stdin JSON-lines in, stdout JSON-lines out, serial queue, CDP reused
  let buf='', chain=Promise.resolve();
  process.stdin.setEncoding('utf8');
  process.stdin.on('data', chunk => { buf += chunk; let i;
    while ((i = buf.indexOf('\n')) >= 0) { const line = buf.slice(0,i); buf = buf.slice(i+1);
      if (!line.trim()) continue;
      chain = chain.then(async () => { let r; try { r = JSON.parse(line); } catch { return; }
        const out = await runReq(r); process.stdout.write(JSON.stringify(out)+'\n'); }); } });
  console.log(JSON.stringify({ready:true,pid:process.pid}));
} else {
  runReq({tool,args}).then(d => console.log(JSON.stringify(d)));
}
