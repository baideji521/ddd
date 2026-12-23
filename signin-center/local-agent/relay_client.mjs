// Remote executor route for local-agent: connect relay as cloud, send one cmd by target name.
// Key read at runtime from pc_bridge folder, never printed.
// ping/pong/progress杂行跳过(ping回pong),只认本命令id的回执,stdout只输出一行JSON。
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
const dir = path.dirname(fileURLToPath(import.meta.url));
const keyPath = path.join(dir, '..', 'hub', 'muse-relay', 'relay.key');
const KEY = fs.readFileSync(keyPath, 'utf8').trim();
const URL_ = 'wss://<REDACTED-TUNNEL>/muse-relay';
let input = '';
process.stdin.on('data', d => input += d);
process.stdin.on('end', () => {
  let cmd;
  try { cmd = JSON.parse(input); }
  catch { console.log(JSON.stringify({ok:false,code:'E1001',error:'bad json stdin'})); process.exit(0); }
  const timeoutMs = Number(cmd._timeoutMs || 60000); delete cmd._timeoutMs;
  let done = false, sent = false;
  const finish = obj => { if (done) return; done = true; clearTimeout(timer);
    console.log(JSON.stringify(obj)); try { ws.close(); } catch {} process.exit(0); };
  const ws = new WebSocket(URL_);
  const timer = setTimeout(() => finish({id:cmd.id,ok:false,code:'E2001',error:'relay timeout'}), timeoutMs);
  ws.onopen = () => ws.send(JSON.stringify({role:'cloud', key:KEY}));
  ws.onmessage = ev => {
    let m; try { m = JSON.parse(ev.data); } catch { return; }
    if (m.type === 'ping') { try { ws.send(JSON.stringify({type:'pong'})); } catch {} return; }
    if (m.type === 'pong' || m.type === 'progress') return;
    if (m.type === 'auth_ok') { if (!sent) { sent = true; ws.send(JSON.stringify(cmd)); } return; }
    if (m.id === cmd.id) finish(m);
  };
  ws.onerror = () => finish({id:cmd.id,ok:false,code:'E3002',error:'relay connect failed'});
  ws.onclose = () => finish({id:cmd.id,ok:false,code:'E3002',error:'relay closed before reply'});
});
