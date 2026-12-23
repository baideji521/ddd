import { WebSocket } from "ws";
const ws = new WebSocket("ws://127.0.0.1:17601", { headers: { Origin: "chrome-extension://aibcilgcgfdagfgddigmabjdcmpjjjif" } });
let pings=0; const t0=Date.now();
ws.on("open", ()=>ws.send(JSON.stringify({type:"hello",browserId:"probe-hb2-xxx",browserName:"probe-hb2",port:17601})));
ws.on("message",(raw)=>{ let m; try{m=JSON.parse(raw.toString());}catch{return;} if(m.type==="ping"){ pings++; console.log(`+${((Date.now()-t0)/1000).toFixed(1)}s PING #${pings} (no pong)`); } });
ws.on("close",()=>{ console.log(`CLOSED after ${((Date.now()-t0)/1000).toFixed(1)}s, pings=${pings}`); process.exit(0); });
setTimeout(()=>{ console.log(`STILL OPEN after 90s pings=${pings}`); process.exit(0); }, 90000);
