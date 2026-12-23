// Resident bridge to official Jianying MCP (@capcut/jianying-mcp, ByteDance).
// Hub spawns this once (--daemon); stdin/stdout JSON lines {tool,args} ->
// {ok,code,result|error}. Official MCP stdio child stays alive (constant
// connection); initialize once. tool="tools" lists tool names.
import { spawn } from 'child_process';
import readline from 'readline';
const VERSION = process.env.JIANYING_MCP_VERSION || '0.8.120';

import fs from 'fs';
import path from 'path';
import os from 'os';
// Ha 2026-12-23: hide black windows. Spawn node directly on the cached
// @capcut/jianying-mcp entry; cmd.exe/npx .cmd shims spawn a visible console.
function findJyEntry(version){
  const base=path.join(process.env.LOCALAPPDATA||path.join(os.homedir(),'AppData','Local'),'npm-cache','_npx');
  try{ for(const d of fs.readdirSync(base)){
    const pkg=path.join(base,d,'node_modules','@capcut','jianying-mcp');
    try{ const meta=JSON.parse(fs.readFileSync(path.join(pkg,'package.json'),'utf8'));
      if(meta.version===version){
        const bin=typeof meta.bin==='string'?meta.bin:(meta.bin&&meta.bin['jianying-mcp']);
        const entry=path.join(pkg,bin||'bin/jianying-mcp.cjs');
        if(fs.existsSync(entry)) return entry;
      } }catch(e){}
  } }catch(e){}
  return null;
}
const _jyEntry=findJyEntry(VERSION);
const child = _jyEntry
  ? spawn(process.execPath, [_jyEntry], {stdio:['pipe','pipe','pipe'], windowsHide:true})
  : spawn('cmd.exe', ['/d','/c','npx','--yes','--package=@capcut/jianying-mcp@'+VERSION,'--registry=https://registry.npmjs.org/','jianying-mcp'], {stdio:['pipe','pipe','pipe'], windowsHide:true});
let buf='', id=0; const pending=new Map();
child.stderr.on('data',()=>{});
child.stdout.setEncoding('utf8');
child.stdout.on('data',d=>{buf+=d;let i;while((i=buf.indexOf('\n'))>=0){
  const line=buf.slice(0,i).trim();buf=buf.slice(i+1);if(!line)continue;
  let m;try{m=JSON.parse(line)}catch{continue}
  if(m.id!==undefined&&pending.has(m.id)){pending.get(m.id)(m);pending.delete(m.id)}
}});
function send(method,params,timeoutMs=180000){const myId=++id;
  return new Promise((res,rej)=>{pending.set(myId,res);
    child.stdin.write(JSON.stringify({jsonrpc:'2.0',id:myId,method,params})+'\n');
    setTimeout(()=>{if(pending.has(myId)){pending.delete(myId);rej(new Error('timeout '+method))}},timeoutMs)})}
let ready=null;
async function ensure(){
  if(!ready) ready=(async()=>{
    const init=await send('initialize',{protocolVersion:'2024-11-05',capabilities:{},
      clientInfo:{name:'muse-executor',version:'1.0.0'}},120000);
    if(init.error) throw new Error('initialize: '+JSON.stringify(init.error).slice(0,300));
    child.stdin.write(JSON.stringify({jsonrpc:'2.0',method:'notifications/initialized',params:{}})+'\n');
    return init.result?.serverInfo||{};
  })();
  return ready;
}
const rl=readline.createInterface({input:process.stdin});
console.log(JSON.stringify({ready:true,pid:process.pid,version:VERSION}));
for await (const line of rl){
  if(!line.trim()) continue;
  let q; try{q=JSON.parse(line)}catch{console.log(JSON.stringify({ok:false,code:'E1001',error:'bad json'}));continue}
  try{
    const server=await ensure();
    if(q.tool==='tools'){
      const r=await send('tools/list',{});
      const names=(r.result?.tools||[]).map(t=>t.name);
      console.log(JSON.stringify({ok:true,code:'OK',server,count:names.length,tools:names}));
    } else {
      const r=await send('tools/call',{name:q.tool,arguments:q.args||{}},
        Number(q.timeoutMs)||180000);
      if(r.error) console.log(JSON.stringify({ok:false,code:'E9999',error:JSON.stringify(r.error).slice(0,500),server}));
      else {
        const sc=r.result?.structuredContent;
        const isErr=!!r.result?.isError;
        console.log(JSON.stringify({ok:!isErr,code:isErr?'E9999':'OK',
          error:isErr?JSON.stringify(sc||r.result?.content||'').slice(0,500):null,
          server,result:sc??r.result}));
      }
    }
  }catch(e){ ready=null;
    console.log(JSON.stringify({ok:false,code:'E3001',error:String(e.message||e).slice(0,500)})); }
}
