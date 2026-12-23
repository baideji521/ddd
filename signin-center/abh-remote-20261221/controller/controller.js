// Ha端控制器：本机HTTP 127.0.0.1:18766，POST /cmd {action,params}，GET /status
// config.json: {relayUrl, adminToken}
import { WebSocket } from "ws";
import http from "node:http"; import fs from "node:fs";
const cfg=JSON.parse(fs.readFileSync(new URL("./config.json",import.meta.url),"utf8"));
let relay=null,seq=0,pending=new Map(),agentOnline=false;
function connect(){
  relay=new WebSocket(cfg.relayUrl);
  relay.on("open",()=>relay.send(JSON.stringify({type:"auth",role:"controller",token:cfg.adminToken})));
  relay.on("message",raw=>{let m;try{m=JSON.parse(raw)}catch{return}
    if(m.type==="auth-ok"){agentOnline=!!m.agentOnline;console.log("中转已连，对方在线:",agentOnline)}
    if(m.type==="agent-status"){agentOnline=!!m.online;console.log("对方在线:",agentOnline)}
    if(m.type==="result"&&pending.has(m.id)){pending.get(m.id)(m);pending.delete(m.id)}
  });
  relay.on("close",()=>{agentOnline=false;setTimeout(connect,3000)});
  relay.on("error",e=>console.log(e.message));
}
connect();
http.createServer((req,res)=>{
  const send=(c,o)=>{res.writeHead(c,{"content-type":"application/json"});res.end(JSON.stringify(o))};
  if(req.url==="/status") return send(200,{ok:true,agentOnline});
  if(req.url==="/cmd"&&req.method==="POST"){
    let body="";req.on("data",d=>body+=d);req.on("end",()=>{
      let j;try{j=JSON.parse(body)}catch{return send(400,{ok:false,error:"bad json"})}
      if(!j.action) return send(400,{ok:false,error:"缺action"});
      const id="r"+(++seq);
      const timer=setTimeout(()=>{pending.delete(id);send(504,{ok:false,error:"超时"})},Number(j.timeoutMs||60000));
      pending.set(id,m=>{clearTimeout(timer);send(200,m)});
      relay.send(JSON.stringify({type:"command",id,action:j.action,params:j.params||{}}));
    });return;
  }
  send(404,{ok:false});
}).listen(18766,"127.0.0.1",()=>console.log("Ha端控制口 http://127.0.0.1:18766  POST /cmd  GET /status"));
