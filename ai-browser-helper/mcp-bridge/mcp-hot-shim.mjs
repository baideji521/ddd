#!/usr/bin/env node
// MCP 热更新垫片（2026-12-22 Ha定：改完不用关开开关、不用重发号）
// Cherry 只拉起本垫片一次；垫片持有 stdio，转发 JSON-RPC 给实现子进程
// (server.js / index.js)。实现文件 mtime 变化 -> 自动重启实现子进程、
// 重放 initialize 握手，现有会话/连接自动续上，Ha 什么都不用动。
// 用法: node mcp-hot-shim.mjs <impl.js> [watchFile1,watchFile2,...]
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const impl = process.argv[2];
if (!impl) { process.stderr.write('[hot-shim] usage: mcp-hot-shim.mjs <impl.js> [watchFiles]\n'); process.exit(2); }
const watchFiles = [impl, ...((process.argv[3] || '').split(',').filter(Boolean))];
const log = (...a) => process.stderr.write('[hot-shim ' + path.basename(impl) + '] ' + a.join(' ') + '\n');

let child = null;
let initRequest = null;      // 捕获的 initialize 请求（重放用）
let initNotification = null; // notifications/initialized
let replaying = false;
let pendingFromClient = [];  // 重启期间客户端来的请求，先排队
let bufClient = '', bufChild = '';
let mtimes = new Map();

function snapshotMtimes() {
  mtimes = new Map(watchFiles.map(f => { try { return [f, fs.statSync(f).mtimeMs]; } catch { return [f, 0]; } }));
}
function changed() {
  for (const f of watchFiles) {
    let m = 0; try { m = fs.statSync(f).mtimeMs; } catch {}
    if (m !== mtimes.get(f)) return f;
  }
  return null;
}
function startChild(reason) {
  snapshotMtimes();
  child = spawn(process.execPath, [impl], { env: process.env, stdio: ['pipe', 'pipe', 'inherit'], windowsHide: true });
  const mine = child;
  log('impl start pid=' + child.pid + ' reason=' + reason);
  bufChild = '';
  child.stdout.setEncoding('utf8');
  child.stdout.on('data', (d) => {
    bufChild += d; let i;
    while ((i = bufChild.indexOf('\n')) >= 0) {
      const line = bufChild.slice(0, i); bufChild = bufChild.slice(i + 1);
      if (!line.trim()) continue;
      if (replaying) {
        // 吞掉重放握手的 initialize 响应，之后恢复转发
        try {
          const m = JSON.parse(line);
          if (initRequest && m.id === initRequest.id) {
            replaying = false;
            log('handshake replayed, flushing ' + pendingFromClient.length + ' queued');
            if (initNotification) child.stdin.write(JSON.stringify(initNotification) + '\n');
            for (const q of pendingFromClient.splice(0)) child.stdin.write(q + '\n');
            continue;
          }
        } catch {}
      }
      process.stdout.write(line + '\n');
    }
  });
  child.on('exit', (code) => {
    log('impl exit pid=' + mine.pid + ' code=' + code);
    if (child !== mine) return; // 热更新时旧进程退出，不误触发二次重启
    child = null;
    // 实现崩了自动拉起（文件没改也拉），会话不断
    setTimeout(() => { if (!child) { startChild('crash-restart'); replayHandshake(); } }, 500);
  });
  child.stdin.on('error', () => {});
}
function replayHandshake() {
  if (!initRequest || !child) return;
  replaying = true;
  child.stdin.write(JSON.stringify(initRequest) + '\n');
  // 兜底：3秒没等到响应也恢复转发，别堵死
  setTimeout(() => {
    if (replaying) {
      replaying = false;
      log('handshake replay timeout, flushing anyway');
      if (initNotification && child) child.stdin.write(JSON.stringify(initNotification) + '\n');
      for (const q of pendingFromClient.splice(0)) if (child) child.stdin.write(q + '\n');
    }
  }, 3000);
}
function restartImpl(reason) {
  const old = child; child = null;
  if (old) { try { old.kill(); } catch {} }
  startChild(reason);
  replayHandshake();
}
// 文件变化自动热更新（1秒查 mtime，不是任务轮询）
setInterval(() => {
  const f = changed();
  if (f) { log('file changed: ' + f + ' -> hot reload'); restartImpl('file-changed'); }
}, 1000);

process.stdin.setEncoding('utf8');
process.stdin.on('data', (d) => {
  bufClient += d; let i;
  while ((i = bufClient.indexOf('\n')) >= 0) {
    const line = bufClient.slice(0, i); bufClient = bufClient.slice(i + 1);
    if (!line.trim()) continue;
    try {
      const m = JSON.parse(line);
      if (m.method === 'initialize') initRequest = m;
      if (m.method === 'notifications/initialized') initNotification = m;
    } catch {}
    if (replaying || !child) { pendingFromClient.push(line); continue; }
    child.stdin.write(line + '\n');
  }
});
process.stdin.on('end', () => { if (child) try { child.kill(); } catch {} process.exit(0); });
startChild('initial');
