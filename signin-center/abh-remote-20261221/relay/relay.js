// AI好帮手远程中转：只转发扩展命令，不执行任何本机命令。
// 环境变量: RELAY_PORT(默认18765) PAIR_CODE(对方配对码,必填) ADMIN_TOKEN(Ha端令牌,必填)
import { WebSocketServer } from "ws";
import crypto from "node:crypto";
const port = Number(process.env.RELAY_PORT || 18765);
const pairCode = process.env.PAIR_CODE || "";
const adminToken = process.env.ADMIN_TOKEN || "";
if (pairCode.length < 16 || adminToken.length < 16) { console.error("PAIR_CODE和ADMIN_TOKEN必须各至少16位"); process.exit(1); }
const eq = (a,b)=>{ const x=Buffer.from(String(a)),y=Buffer.from(String(b)); return x.length===y.length && crypto.timingSafeEqual(x,y); };
let agent=null, controllers=new Set(), agentMeta=null;
const wss=new WebSocketServer({host:"127.0.0.1",port});
console.log(`relay listening 127.0.0.1:${port} (前面用nginx/Caddy做wss反代)`);
wss.on("connection",(ws,req)=>{
  let role=null;
  const authTimer=setTimeout(()=>ws.close(1008,"auth timeout"),5000);
  ws.on("message",raw=>{
    let m; try{m=JSON.parse(raw)}catch{return}
    if(!role){
      if(m.type!=="auth"){ws.close(1008,"auth first");return}
      if(m.role==="agent" && eq(m.code,pairCode)){ role="agent"; agent=ws; agentMeta={name:String(m.name||"remote"),since:new Date().toISOString()}; clearTimeout(authTimer); ws.send(JSON.stringify({type:"auth-ok",role})); console.log("agent online",agentMeta.name); broadcast({type:"agent-status",online:true,meta:agentMeta}); }
      else if(m.role==="controller" && eq(m.token,adminToken)){ role="controller"; controllers.add(ws); clearTimeout(authTimer); ws.send(JSON.stringify({type:"auth-ok",role,agentOnline:!!agent,meta:agentMeta})); console.log("controller online"); }
      else ws.close(1008,"bad credential");
      return;
    }
    if(role==="controller"){
      if(m.type==="status"){ ws.send(JSON.stringify({type:"agent-status",online:!!agent,meta:agentMeta})); return; }
      if(m.type==="command"){
        if(!agent||agent.readyState!==1){ ws.send(JSON.stringify({type:"result",id:m.id,ok:false,error:"对方不在线"})); return; }
        agent.send(JSON.stringify(m)); return;
      }
    }
    if(role==="agent" && ["result","event","hello","browsers"].includes(m.type)) broadcast(m);
  });
  ws.on("close",()=>{ clearTimeout(authTimer); if(ws===agent){agent=null;agentMeta=null;broadcast({type:"agent-status",online:false});console.log("agent offline");} controllers.delete(ws); });
});
function broadcast(m){ for(const c of controllers) if(c.readyState===1) c.send(JSON.stringify(m)); }
setInterval(()=>{ for(const ws of wss.clients) if(ws.readyState===1) ws.ping(); },20000);
