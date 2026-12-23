// 对方端小桥：本机17601接扩展，主动连Ha服务器中转。只转发扩展命令，无shell/文件功能。
import { WebSocketServer, WebSocket } from "ws";
import fs from "node:fs";
const cfg=JSON.parse(fs.readFileSync(new URL("./config.json",import.meta.url),"utf8"));
if(!cfg.relayUrl||!cfg.pairCode){console.error("config.json缺relayUrl/pairCode");process.exit(1)}
let ext=null, relay=null, retry=1000;
const wss=new WebSocketServer({host:"127.0.0.1",port:17601});
console.log("本机小桥 127.0.0.1:17601，等Chrome扩展连接…");
wss.on("connection",(ws,req)=>{
  const origin=req.headers?.origin||"";
  if(!/^chrome-extension:\/\/[a-p]{32}$/.test(origin)){ws.close(1008,"only extension");return}
  ext=ws; console.log("扩展已连接");
  ws.on("message",raw=>{ let m;try{m=JSON.parse(raw)}catch{return}
    if(m.type==="hello"){ ws.send(JSON.stringify({type:"hello-ack",browserId:m.browserId||"remote-17601",browsers:[{browserId:m.browserId||"remote-17601",name:m.browserName||cfg.name||"远程Chrome",port:17601,connected:true}]})); }
    if(relay?.readyState===1) relay.send(JSON.stringify(m));
  });
  ws.on("close",()=>{if(ext===ws)ext=null;console.log("扩展断开")});
  const hb=setInterval(()=>{if(ws.readyState===1)ws.send(JSON.stringify({type:"ping"}))},20000);
  ws.on("close",()=>clearInterval(hb));
});
function connectRelay(){
  relay=new WebSocket(cfg.relayUrl);
  relay.on("open",()=>{retry=1000;relay.send(JSON.stringify({type:"auth",role:"agent",code:cfg.pairCode,name:cfg.name||"远程Chrome"}));console.log("已连中转",cfg.relayUrl)});
  relay.on("message",raw=>{let m;try{m=JSON.parse(raw)}catch{return}
    if(m.type==="command"){
      if(!ext||ext.readyState!==1){relay.send(JSON.stringify({type:"result",id:m.id,ok:false,error:"对方Chrome扩展未连接"}));return}
      ext.send(JSON.stringify(m));
    }});
  relay.on("close",()=>{console.log(`中转断开，${retry/1000}秒后重连`);setTimeout(connectRelay,retry);retry=Math.min(retry*2,30000)});
  relay.on("error",e=>console.log("中转错误",e.message));
}
connectRelay();
