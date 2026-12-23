// 自检：不依赖绿灯，直接测核心执行逻辑 + MCP 握手。
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { executeTask, config, greenLight, peekInbox, readOutbox } from './relay.js';
import { spawn } from 'node:child_process';

const results = [];
const check = async (name, fn) => {
  try { await fn(); results.push({ name, ok: true }); console.log('PASS', name); }
  catch (e) { results.push({ name, ok: false, error: String(e?.message || e) }); console.log('FAIL', name, e?.message || e); }
};

await check('shell echo', async () => {
  const r = await executeTask({ type: 'shell', command: 'echo hello-relay' });
  assert.equal(r.ok, true);
  assert.match(r.stdout, /hello-relay/);
});

await check('shell failure exit code', async () => {
  const r = await executeTask({ type: 'shell', command: process.platform === 'win32' ? 'exit /b 7' : 'exit 7' });
  assert.equal(r.ok, false);
  assert.equal(r.exitCode, 7);
});

await check('file write + read', async () => {
  const rel = path.join('processing', '_selfcheck.txt');
  const abs = path.join(config.root, rel);
  const w = await executeTask({ type: 'file', op: 'write', path: rel, content: 'ok-123' });
  assert.equal(w.ok, true);
  const r = await executeTask({ type: 'file', op: 'read', path: rel });
  assert.equal(r.ok, true);
  assert.equal(r.content, 'ok-123');
  fs.rmSync(abs, { force: true });
});

await check('program node --version', async () => {
  const r = await executeTask({ type: 'program', command: process.execPath, args: ['--version'] });
  assert.equal(r.ok, true);
  assert.match(r.stdout, /^v\d+/);
});

await check('unknown type rejected', async () => {
  await assert.rejects(() => executeTask({ type: 'nope' }), /未知任务 type/);
});

await check('greenLight returns shape', async () => {
  const g = await greenLight();
  assert.equal(typeof g.green, 'boolean');
  assert.ok(g.url);
});

await check('peekInbox/readOutbox callable', async () => {
  assert.ok(Array.isArray(peekInbox()));
  assert.ok(Array.isArray(readOutbox()));
});

await check('MCP stdio handshake (tools/list)', async () => {
  const child = spawn(process.execPath, [path.join(config.root, 'server.js')], {
    cwd: config.root, env: process.env, stdio: ['pipe', 'pipe', 'pipe'],
  });
  let stdout = '';
  child.stdout.on('data', (b) => { stdout += b.toString(); });
  const send = (obj) => child.stdin.write(JSON.stringify(obj) + '\n');
  send({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'selfcheck', version: '1' } } });
  await new Promise((r) => setTimeout(r, 500));
  send({ jsonrpc: '2.0', method: 'notifications/initialized' });
  send({ jsonrpc: '2.0', id: 2, method: 'tools/list', params: {} });
  await new Promise((r) => setTimeout(r, 500));
  child.kill();
  const lines = stdout.split('\n').filter(Boolean).map((l) => { try { return JSON.parse(l); } catch { return null; } }).filter(Boolean);
  const init = lines.find((l) => l.id === 1);
  const tools = lines.find((l) => l.id === 2);
  assert.ok(init?.result?.serverInfo?.name === 'signin-hub-mcp-relay', 'initialize failed');
  const names = (tools?.result?.tools || []).map((t) => t.name);
  for (const n of ['green_light', 'process_inbox', 'run_task', 'outbox']) assert.ok(names.includes(n), `missing tool ${n}`);
});

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} passed`);
process.exit(failed.length ? 1 : 0);
