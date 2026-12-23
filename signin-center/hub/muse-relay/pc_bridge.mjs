// PC bridge v2 (2026-12-22): progress echo, timeout error code, no fake ok.
// Env RELAY_URL / RELAY_KEY (or relay.key beside script). Forwards to hub 17701-17708.
import fs from 'fs';
import http from 'http';
import os from 'os';
import path from 'path';
import { fileURLToPath } from 'url';
const dir = path.dirname(fileURLToPath(import.meta.url));
const URL_ = process.env.RELAY_URL || 'wss://<REDACTED-TUNNEL>/muse-relay';
const KEY = process.env.RELAY_KEY ||
  (fs.existsSync(path.join(dir,'relay.key')) ? fs.readFileSync(path.join(dir,'relay.key'),'utf8').trim() : '');
if (!KEY) { console.error('E1001 missing RELAY_KEY'); process.exit(1); }

// keepalive: one TCP per hub port reused, no per-command connect (2026-12-22)
const hubAgent = new http.Agent({keepAlive:true, maxSockets:16, keepAliveMsecs:30000});
function postHub(port, obj){ return new Promise((resolve,reject)=>{
  const body=JSON.stringify(obj);
  const r=http.request({host:'127.0.0.1',port,path:'/cmd',method:'POST',agent:hubAgent,timeout:130000,
    headers:{'Content-Type':'application/json','Content-Length':Buffer.byteLength(body),'Connection':'keep-alive'}},res=>{
    let d=''; res.on('data',c=>d+=c); res.on('end',()=>{ try{resolve(JSON.parse(d))}catch(e){reject(e)} }); });
  r.on('timeout',()=>{ const e=new Error('timeout'); e.name='AbortError'; r.destroy(e); });
  r.on('error',reject); r.end(body); }); }
// a08 20261222: 8488实时事件(SSE)→中转广播→云端守护;只转发不改造;断线自动重连
let CUR_WS = null, EV_BUSY = false, EV_TIMER = null, EV_SINCE = 0, EV_PORT = Number(process.env.EVENTS_PORT || 8488);
// a08 20261222 根治桥假活: 登记成功/收到中转帧(含pong)写 bridge_status.json; 心跳无回>35s 主动断开重连重登记
const STATUS_FILE = path.join(dir, 'bridge_status.json');
const BRIDGE_NAME = process.env.BRIDGE_NAME || '默认';
const PONG_TIMEOUT_MS = Number(process.env.BRIDGE_PONG_TIMEOUT_MS || 35000);
let REG_AT = 0, LAST_PROOF = 0, WS_TAG = 0;
function writeStatus(ev){
  try {
    const o = {pid: process.pid, name: BRIDGE_NAME, ev: ev || '', updated_at: Date.now(),
      registered_at: REG_AT, last_pong_at: LAST_PROOF, ws_ready: (CUR_WS ? CUR_WS.readyState : -1), ws_tag: WS_TAG};
    const tmp = STATUS_FILE + '.tmp' + process.pid;
    fs.writeFileSync(tmp, JSON.stringify(o));
    fs.renameSync(tmp, STATUS_FILE);
  } catch (e) {}
}

function wsSend(o){ try{ if(CUR_WS && CUR_WS.readyState===1){ CUR_WS.send(JSON.stringify(o)); return true; } }catch{} return false; }
function evRetry(ms){ if(EV_TIMER) return; EV_TIMER=setTimeout(()=>{EV_TIMER=null;subscribeEvents();},ms); }
function subscribeEvents(){
  if(EV_BUSY) return; EV_BUSY = true;  // EV-LEAK-20261223单飞:end/error/req-error只排一次重连,防连接堆积耗尽套接字
  const req = http.request({host:'127.0.0.1', port:EV_PORT, path:'/api/events?since='+EV_SINCE, method:'GET', headers:{'Accept':'text/event-stream'}}, res=>{
    if(res.statusCode!==200){ console.log('events HTTP '+res.statusCode); res.resume(); EV_BUSY=false; evRetry(3000); return; }
    let buf=''; res.setEncoding('utf8');
    res.on('data', chunk=>{ buf+=chunk; let i; while((i=buf.indexOf('\n'))>=0){ const line=buf.slice(0,i).trim(); buf=buf.slice(i+1);
      if(line.startsWith('data:')){ try{ const ev=JSON.parse(line.slice(5).trim()); if(ev && ev.seq) EV_SINCE=ev.seq; wsSend({type:'event', channel:'8488', ev, pcb_ms:Date.now()}); }catch{} } } });
    res.on('end', ()=>{EV_BUSY=false;evRetry(2000);});
    res.on('error', ()=>{EV_BUSY=false;evRetry(2000);});
  });
  req.on('error', ()=>{EV_BUSY=false;evRetry(3000);});
  req.end();
}
let port = 17701;
function connect() {
  if (CUR_WS) return;
  const ws = new WebSocket(URL_);
  CUR_WS = ws; WS_TAG = Date.now();

  const send = o => { try { ws.send(JSON.stringify(o)); } catch {} };
  ws.onopen = () => { send({role:'pc', key:KEY, name:BRIDGE_NAME, computer:os.hostname()}); console.log('connected'); };
  ws.onmessage = async (ev) => {
    LAST_PROOF = Date.now(); if (Date.now() - WS_TAG > 1200) writeStatus('msg');
    let req; try { req = JSON.parse(ev.data); } catch { return; }
    if (req.type === 'ping') { send({type:'pong'}); return; }
    if (req.type === 'auth_ok') { REG_AT = Date.now(); LAST_PROOF = REG_AT; writeStatus('auth_ok'); console.log('registered at ' + REG_AT); return; }
    const t0 = Date.now();
    if (!req.id || !req.kind) {
      send({id:req.id||null, agent:req.agent, ok:false, code:'E1001',
            error:'missing id/kind', ms:0}); return;
    }
    if(req.progress)send({id:req.id, type:'progress', step:'received', kind:req.kind, tool:req.tool||null, elapsedMs:0});
    const p = port; port = port >= 17708 ? 17701 : port + 1;
    const beat = req.progress ? setInterval(() =>
      send({id:req.id, type:'progress', step:'running', elapsedMs:Date.now()-t0}), 5000) : null;
    try {
      const out = await postHub(p, req);
      if (!out || typeof out.ok !== 'boolean')
        send({id:req.id, agent:req.agent, ok:false, code:'E2002',
              error:'hub reply malformed', ms:Date.now()-t0});
      else { out.id = req.id; out.executor=BRIDGE_NAME; out.computer=os.hostname(); if (!out.code) out.code = out.ok ? 'OK' : 'E9999'; send(out); }
    } catch (e) {
      const timeout = e && e.name === 'AbortError';
      send({id:req.id, agent:req.agent, ok:false,
            code: timeout ? 'E2001' : 'E3001',
            error: timeout ? 'timeout 130s, no reply from hub' : 'hub unreachable: '+String(e).slice(0,160),
            ms:Date.now()-t0});
    } finally { if(beat)clearInterval(beat); }
  };
  // a08: 10s一次心跳, 超过 PONG_TIMEOUT_MS 收不到任何中转帧(含pong)=半开假活 -> 主动断开重连重登记
  const pingBeat=setInterval(()=>{
    if (ws.readyState !== 1 || CUR_WS !== ws) return;
    writeStatus('beat');
    send({type:'ping', t:Date.now()});
    if (LAST_PROOF && Date.now() - LAST_PROOF > PONG_TIMEOUT_MS) {
      console.log('HALF-OPEN: no pong from relay > ' + PONG_TIMEOUT_MS + 'ms, terminate ws and re-register');
      try { ws.close(); } catch {}
      CUR_WS = null;
      clearInterval(pingBeat);
      setTimeout(() => { if (!CUR_WS) connect(); }, 1500);
    }
  },10000);
  pingBeat.unref && pingBeat.unref();
  ws.onclose = () => { clearInterval(pingBeat); if (CUR_WS === ws) CUR_WS = null; console.log('closed, reconnect 3s'); setTimeout(() => { if (!CUR_WS) connect(); }, 3000); };
  ws.onerror = () => {};
}
connect();
subscribeEvents();  // a08: 8488事件订阅随桥一起起
