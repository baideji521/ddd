'use strict';
/*
 * TRAE 凭据助手 —— 在 TRAE 自己的运行时里跑（ELECTRON_RUN_AS_NODE=1）。
 *
 * 这是 WorkBuddy 那套 signin.py 的同款操作：
 *   客户端 exe 当 Node 用，读本地加密存储、用 BoringSSL 发请求，
 *   stdin 收一条 JSON，stdout 回一条 JSON。
 *
 * 支持的操作：
 *   {"op":"probe"}                       → 运行时信息
 *   {"op":"state"}                       → 解密 storage.json 里的设备密钥 + cloudide 认证
 *   {"op":"exchange","body":{...},"headers":{...}}
 *                                        → 用 https(BoringSSL) POST ExchangeToken
 */

const fs = require('fs');
const path = require('path');
const https = require('https');
const crypto = require('crypto');

// ---------------- 本地加密（byteCrypto 复刻） ----------------
const Nme = Buffer.from([82, 9, 106, 213, 48, 54, 165, 56, 191, 64, 163, 158, 129, 243, 215, 251,
  124, 227, 57, 130, 155, 47, 255, 135, 52, 142, 67, 68, 196, 222, 233, 203,
  84, 123, 148, 50, 166, 194, 35, 61, 238, 76, 149, 11, 66, 250, 195, 78,
  8, 46, 161, 102, 40, 217, 36, 178, 118, 91, 162, 73, 109, 139, 209, 37]);
const Lme = Buffer.from([31, 221, 168, 51, 136, 7, 199, 49, 177, 18, 16, 89, 39, 128, 236, 95,
  96, 81, 127, 169, 25, 181, 74, 13, 45, 229, 122, 159, 147, 201, 156, 239,
  160, 224, 59, 77, 174, 42, 245, 176, 200, 235, 187, 60, 131, 83, 153, 97,
  23, 43, 4, 126, 186, 119, 214, 38, 225, 105, 20, 99, 85, 33, 12, 125]);
const HEAD = Buffer.from([116, 99, 5, 16, 0, 0]);
const VB = 32, AP = 64;

function sha512(buf) { return crypto.createHash('sha512').update(buf).digest(); }

function salt() {
  const s = Buffer.alloc(64);
  for (let i = 0; i < 64; i++) s[i] = Nme[i] ^ Lme[i];
  return s;
}

function derive(key32) {
  const h1 = sha512(key32);
  const h2 = sha512(Buffer.concat([h1, salt()]));
  return [h2.subarray(0, 16), h2.subarray(16, 32)];
}

function decryptText(b64) {
  const raw = Buffer.from(b64, 'base64');
  if (raw.length < 6 + VB) return '';
  for (let i = 0; i < 6; i++) if (raw[i] !== HEAD[i]) return '';
  const key32 = raw.subarray(6, 38);
  const [key, iv] = derive(key32);
  const d = crypto.createDecipheriv('aes-128-cbc', key, iv);
  let body;
  try {
    body = Buffer.concat([d.update(raw.subarray(38)), d.final()]);
  } catch (e) { return ''; }
  if (body.length <= AP) return '';
  const chk = body.subarray(0, AP);
  const payload = body.subarray(AP);
  if (!sha512(payload).subarray(0, AP).equals(chk)) return '';
  return payload.toString('utf8');
}

// ---------------- storage.json ----------------
function traeHome() {
  return path.join(process.env.APPDATA || '', 'Trae CN');
}

function readStorage() {
  const p = path.join(traeHome(), 'User', 'globalStorage', 'storage.json');
  return { path: p, doc: JSON.parse(fs.readFileSync(p, 'utf8')) };
}

function readState() {
  const { doc } = readStorage();
  let device = null, cloudide = null, deviceId = '';
  for (const k of Object.keys(doc)) {
    const v = doc[k];
    if (typeof k !== 'string' || !k.startsWith('iCubeAuthInfo://') || typeof v !== 'string') continue;
    const plain = decryptText(v);
    if (!plain) continue;
    if (k.includes('icube-dc:')) {
      try { device = JSON.parse(plain); } catch (e) { }
      deviceId = k.split('icube-dc:')[1].trim();
    } else if (k.endsWith('icube.cloudide')) {
      try { cloudide = JSON.parse(plain); } catch (e) { }
    }
  }
  if (!device || !device.privateKeyPEM) throw { reason: 'NO_DEVICE_KEY' };
  if (!cloudide || !cloudide.refreshToken) throw { reason: 'NO_REFRESH_TOKEN' };
  device.deviceId = deviceId;
  return { device, cloudide, storage: path.join(traeHome(), 'User', 'globalStorage', 'storage.json') };
}

function machineId() {
  const home = path.join(traeHome(), 'logs');
  try {
    const dirs = fs.readdirSync(home).filter(d => /^\d{8}T/.test(d))
      .map(d => [d, fs.statSync(path.join(home, d)).mtimeMs])
      .sort((a, b) => b[1] - a[1]).slice(0, 12);
    for (const [d] of dirs) {
      for (const [f, re] of [['dynamicConfig.log', /mid=([0-9a-f]{64})/],
      ['alog.log', /"machineId":"([0-9a-f]{64})"/]]) {
        const p = path.join(home, d, f);
        if (!fs.existsSync(p)) continue;
        const m = fs.readFileSync(p, 'utf8').match(re);
        if (m) return m[1];
      }
    }
  } catch (e) { }
  return '';
}

// ---------------- 操作 ----------------
function doProbe() {
  return {
    ok: true,
    electron: process.versions.electron,
    node: process.versions.node,
    openssl: process.versions.openssl,
    chrome: process.versions.chrome,
    runtime: process.execPath,
  };
}

function doState() {
  const st = readState();
  return {
    ok: true,
    deviceId: st.device.deviceId,
    privateKeyPEM: st.device.privateKeyPEM,
    publicKeyPEM: st.device.publicKeyPEM,
    // 回传**完整**的 cloudide（userId / account / uidFusionInfo / host / userRegion …）
    // 客户端 parseUserInfo 要求必须有 userId 和 account，缺一个就判损坏
    cloudide: st.cloudide,
    refreshToken: st.cloudide.refreshToken,
    token: st.cloudide.token || '',
    expiredAt: st.cloudide.expiredAt || '',
    userId: String(st.cloudide.userId || ''),
    machineId: machineId(),
  };
}

function doExchange(req) {
  const body = JSON.stringify(req.body || {});
  const headers = Object.assign({
    'Content-Type': 'application/json',
    'Content-Length': Buffer.byteLength(body),
  }, req.headers || {});
  return new Promise((resolve) => {
    const r = https.request({
      host: 'api.trae.cn', path: '/trae/api/v3/oauth/ExchangeToken',
      method: 'POST', headers,
    }, (res) => {
      let data = '';
      res.on('data', (c) => data += c);
      res.on('end', () => {
        let json = null;
        try { json = JSON.parse(data); } catch (e) { }
        resolve({ ok: res.statusCode === 200, status: res.statusCode, text: data, json });
      });
    });
    r.on('error', (e) => resolve({ ok: false, status: 0, text: String(e), json: null }));
    r.write(body);
    r.end();
  });
}

// ---------------- stdio ----------------
let chunks = [];
process.stdin.on('data', (c) => chunks.push(c));
process.stdin.on('end', async () => {
  let reply;
  try {
    const req = JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}');
    if (req.op === 'probe') reply = doProbe();
    else if (req.op === 'state') reply = doState();
    else if (req.op === 'exchange') reply = await doExchange(req);
    else reply = { ok: false, error: 'UNKNOWN_OP' };
  } catch (e) {
    reply = { ok: false, error: (e && e.reason) || String(e) };
  }
  process.stdout.write(JSON.stringify(reply), () => process.exit(reply.ok ? 0 : 1));
});
