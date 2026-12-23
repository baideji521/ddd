const ai=await import('file:///D:/签到中心/mcp-relay/ai-tools.js');
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const log=(...a)=>console.log(new Date().toISOString(),...a);
import net from 'node:net';
function call(msg){return new Promise(res=>{const s=net.connect(17878,'127.0.0.1');let b='';s.setEncoding('utf8');s.on('connect',()=>s.write(JSON.stringify(msg)+'\n'));s.on('data',d=>{b+=d;if(b.includes('\n')){s.destroy();res(JSON.parse(b.split('\n')[0]));}});});}
ai.ensureConnection('a99');
await sleep(800);
log('conn',JSON.stringify(ai.connectionStatus()));
let t0=Date.now();
log('submit',JSON.stringify(await call({op:'submit',aid:'a99',task:{id:'a99-longconn-'+t0,type:'ai',assignee:'a99',goal:'test',steps:[],accept:'ok'}})));
let w=await ai.waitTask('a99',86400000);
log('wait got',w.task&&w.task.id,'ms',Date.now()-t0);
t0=Date.now(); log('stop busy',JSON.stringify(await call({op:'stop_agent',aid:'a99',reason:'busy-control-test'})),'ms',Date.now()-t0);
await sleep(200); log('buffered stop',JSON.stringify(ai.connectionStatus().a99));
w=await ai.waitTask('a99',86400000); log('stop task',w.task&&w.task.type);
log('clear',JSON.stringify(await call({op:'clear_stop',aid:'a99'})));
for(let i=0;i<10;i++){ await sleep(30000); const st=await ai.brokerStatus(); log('sample',i,JSON.stringify(st.connections&&st.connections.a99),'waiters',JSON.stringify(st.waiters)); }
log('DONE'); process.exit(0);
