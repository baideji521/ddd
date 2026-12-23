// 本地小桥：只监听 127.0.0.1，扩展 WebSocket 连进来，MCP server 发命令过来。
// 无密钥：靠"只监听本机 + 只接受扩展来源 + 命令只从 MCP 通道进"三道防线。
import { WebSocketServer } from "ws";
import http from "http";
// 架构定版（2026-12-22 Ha）：常驻桥只有一个（bridge-server.mjs，监听
// 17601-17610 接扩展 + 共享口17698 接MCP）；所有 MCP 实例一律做客户端
// 连共享口17698，永不监听17601-17610、永不报端口占用。
// 链：1号→MCP→桥(中转/解释器)→AI好帮手扩展→浏览器。
export const SHARED_PORT = 17698;

const PORT_RANGE = [17601, 17602, 17603, 17604, 17605, 17606, 17607, 17608, 17609, 17610];

// 扩展（浏览器）连进来时一定会带 Origin: chrome-extension://<id>。
// 其它本机程序（curl / 脚本）没有这个头，或伪造不了浏览器发起的握手。
// 注意：ws 的 Origin 可以被自定义客户端伪造，所以这只是第一道门槛，
// 真正的门在「只监听 127.0.0.1 + 命令只能从 MCP 通道进」。
export function isExtensionOrigin(origin) {
  if (!origin || typeof origin !== "string") return false;
  return /^chrome-extension:\/\/[a-p]{32}$/.test(origin.trim());
}

// 扩展 SW 保活：Chrome 116+ 收到 WebSocket 消息会重置 MV3 service worker 的空闲计时器，
// 所以小桥每 20s 发一次 ping，扩展回 pong，SW 就不会被空闲回收（Muse 建议，2026-12-19）。
export const HEARTBEAT_INTERVAL_MS = 20000;

/**
 * 给一条扩展连接挂心跳。返回 stop()。
 * - 每个周期发 {type:"ping"}；收到 {type:"pong"} 清零漏答计数。
 * - 连续漏答超过 maxMissed 次 → 调 onDead() 并 terminate（避免僵尸连接占着 browserId）。
 * - 连接已断（readyState!==1）时直接跳过，不发。
 */
export function attachHeartbeat(ws, {
  intervalMs = HEARTBEAT_INTERVAL_MS,
  maxMissed = 2,
  onDead = () => {},
} = {}) {
  let missed = 0;
  let stopped = false;
  const onMessage = (raw) => {
    let msg;
    try { msg = JSON.parse(raw.toString()); } catch { return; }
    if (msg && msg.type === "pong") missed = 0;
  };
  ws.on("message", onMessage);
  const timer = setInterval(() => {
    if (stopped) return;
    if (ws.readyState !== 1) return;
    if (missed > maxMissed) {
      try { onDead(); } catch {}
      try { ws.terminate(); } catch {}
      return;
    }
    missed += 1;
    try { ws.send(JSON.stringify({ type: "ping" })); } catch {}
  }, intervalMs);
  if (typeof timer.unref === "function") timer.unref();
  const stop = () => {
    if (stopped) return;
    stopped = true;
    clearInterval(timer);
    ws.off?.("message", onMessage);
  };
  return stop;
}

export class Bridge {
  constructor({ log = () => {} } = {}) {
    this.log = log;
    this.clients = new Map();   // browserId -> { ws, meta, pending }
    this.seq = 0;
    this.servers = [];          // 监听中的端口，退出时关闭
    this.sharedOwner = false;   // 本进程是共享口主人
    this.sharedClient = false;  // 本进程已转客户端接已有桥（端口被自家桥占时）
    this.sharedInfo = null;     // {pid, browsers} 已有桥主人信息
  }

  // 在端口段里找出空闲端口全部监听；扩展连哪个端口就是哪个浏览器实例。
  async listen() {
    const results = await this._tryListen();
    // 端口已被自家桥占用（第二个MCP实例）：自动转客户端接已有桥共享口，
    // 不报占用错误、不让智能体以为好帮手坏了（2026-12-22 Ha屏幕现报修复）。
    if (!this.sharedOwner) await this.probeShared();
    // 主人死了自动接管：每5秒重试没占到的端口+共享口；客户端模式定期复探主人
    this._retry = setInterval(async () => {
      await this._tryListen().catch(() => {});
      if (!this.sharedOwner) await this.probeShared().catch(() => {});
    }, 5000);
    if (this._retry.unref) this._retry.unref();
    return results;
  }
  // MCP 客户端模式（2026-12-22 Ha架构定版）：MCP 永不监听 17601-17610，
  // 只连常驻桥共享口 17698；桥再连 AI好帮手扩展。链：1号→MCP→桥→扩展→浏览器。
  async connectClient() {
    const info = await this.probeShared();
    if (!this._retry) {
      this._retry = setInterval(() => { this.probeShared().catch(() => {}); }, 5000);
      if (this._retry.unref) this._retry.unref();
    }
    return info;
  }
  // 探已有桥共享口：回 ok+browsers 即自家桥活着，转客户端模式
  async probeShared() {
    try {
      const r = await fetch(`http://127.0.0.1:${SHARED_PORT}/browsers`,
        { signal: AbortSignal.timeout(2000) });
      const j = await r.json();
      if (j && j.ok && Array.isArray(j.browsers)) {
        const was = this.sharedClient;
        this.sharedClient = true;
        this.sharedInfo = { pid: j.pid || null, browsers: j.browsers, sharedPort: SHARED_PORT };
        if (!was) this.log(`已接已有桥（客户端模式）：共享口127.0.0.1:${SHARED_PORT}` +
          (j.pid ? ` 主人pid=${j.pid}` : ' 主人pid未报(旧版主人)') +
          ` 在线浏览器${j.browsers.length}个，命令经共享口转发，不抢端口`);
        return this.sharedInfo;
      }
    } catch { /* 共享口没人，主人不在 */ }
    if (this.sharedClient) { this.sharedClient = false; this.sharedInfo = null; }
    return null;
  }
  bridgeInfo() {
    return { sharedOwner: !!this.sharedOwner, sharedClient: !!this.sharedClient,
      sharedPort: SHARED_PORT, ownerPid: this.sharedOwner ? process.pid : (this.sharedInfo?.pid || null),
      mode: this.sharedOwner ? 'owner' : (this.sharedClient ? 'client' : 'none') };
  }
  async _tryListen() {
    const { once } = await import("node:events");
    const results = [];
    this._bound = this._bound || new Set();
    for (const port of PORT_RANGE) {
      if (this._bound.has(port)) { results.push(port); continue; }
      const wss = new WebSocketServer({ host: "127.0.0.1", port });
      try {
        wss.on("connection", (ws, req) => this._onConnection(ws, req));
        await once(wss, "listening");
        this.servers.push(wss); this._bound.add(port); results.push(port);
      } catch (err) { try { wss.close(); } catch {} }
    }
    if (!this._sharedServer) {
      const srv = http.createServer((req, res) => this._sharedHttp(req, res));
      try {
        await new Promise((resolve, reject) => {
          srv.once("error", reject);
          srv.listen(SHARED_PORT, "127.0.0.1", resolve);
        });
        this._sharedServer = srv; this.sharedOwner = true;
        this.log(`共享口主人：127.0.0.1:${SHARED_PORT}`);
      } catch { this.sharedOwner = false; }
    }
    return results;
  }
  _sharedHttp(req, res) {
    const reply = (obj) => { res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify(obj)); };
    if (req.url === "/browsers") return reply({ ok: true, browsers: this.listBrowsers(), owner: true, pid: process.pid, sharedPort: SHARED_PORT });
    if (req.method !== "POST" || req.url !== "/shared") { res.writeHead(404); return res.end(); }
    let body = ""; req.on("data", d => body += d);
    req.on("end", async () => {
      try {
        const { browserId, action, params, timeoutMs } = JSON.parse(body || "{}");
        const r = await this._commandLocal(browserId, action, params || {}, timeoutMs || 30000);
        reply(r);
      } catch (e) { reply({ ok: false, error: String(e?.message || e) }); }
    });
  }
  async _forward(browserId, action, params, timeoutMs) {
    const r = await fetch(`http://127.0.0.1:${SHARED_PORT}/shared`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ browserId, action, params, timeoutMs }),
      signal: AbortSignal.timeout((timeoutMs || 30000) + 10000),
    });
    return await r.json();
  }
  async listBrowsersShared() {
    const local = this.listBrowsers();
    if (local.length) return local;
    const info = await this.probeShared();
    return info ? info.browsers : local;
  }

  _send(ws, obj) {
    if (ws.readyState === 1) ws.send(JSON.stringify(obj));
  }

  _onConnection(ws, req) {
    // 防线 1：只接受本机回环连接
    const addr = req.socket.remoteAddress;
    if (addr !== "127.0.0.1" && addr !== "::1") { ws.close(); return; }
    // 防线 2：只接受扩展来源（浏览器握手会带 chrome-extension://<id>）
    const origin = req.headers?.origin;
    if (origin !== undefined && !isExtensionOrigin(origin)) {
      this.log(`拒绝非扩展来源：${origin}`);
      ws.close(1008, "origin not allowed");
      return;
    }
    let meta = null;

    ws.on("message", (raw) => {
      let msg;
      try { msg = JSON.parse(raw.toString()); } catch { return; }
      if (msg.type === "hello") {
        // 扩展自报：浏览器名 + 端口；同名后到覆盖先到
        meta = { browserName: String(msg.browserName || "未命名"), port: Number(msg.port) || 0 };
        const id = String(msg.browserId || `port-${meta.port}`);
        // 旧连接若还在（同 browserId 重连）先停掉它的心跳，免得两套心跳打架
        const old = this.clients.get(id);
        if (old && old.stopHeartbeat) old.stopHeartbeat();
        this.clients.set(id, { ws, meta, pending: new Map() });
        // SW 保活：连上就开始发 ping（扩展回 pong）
        const client = this.clients.get(id);
        client.stopHeartbeat = attachHeartbeat(ws, {
          onDead: () => this.log(`心跳超时，断开：${meta.browserName}`),
        });
        this._send(ws, { type: "hello-ack", browserId: id, browsers: this.listBrowsers() });
        this._broadcastBrowsers();
        this.log(`扩展接入：${meta.browserName}（${id}）`);
        return;
      }
      if (msg.type === "result" && meta) {
        const client = this._findByWs(ws);
        const cb = client?.pending.get(msg.id);
        if (cb) { client.pending.delete(msg.id); cb(msg); }
        return;
      }
      if (msg.type === "event" && meta) {
        this.log(`事件：${meta.browserName} ${msg.action || ""}`);
      }
      // Muse 3：扩展侧的 pending 变化（建/结算/过期）→ 同步给小桥权威存储
      if (msg.type === "pending_sync") {
        try { this.onPendingSync?.(msg, this._findByWs(ws)?.meta); } catch {}
        return;
      }
    });

    ws.on("close", () => {
      const client = this._findByWs(ws);
      if (client) {
        if (client.stopHeartbeat) client.stopHeartbeat();
        for (const cb of client.pending.values()) cb({ ok: false, error: "扩展断开" });
        this.clients.delete([...this.clients.keys()].find(k => this.clients.get(k) === client));
        this._broadcastBrowsers();
        this.log(`扩展断开：${client.meta.browserName}`);
      }
    });
  }

  _findByWs(ws) {
    for (const c of this.clients.values()) if (c.ws === ws) return c;
    return null;
  }

  // 把在线浏览器列表推给所有扩展，供弹窗的「多浏览器这样分」面板显示
  _broadcastBrowsers() {
    const list = this.listBrowsers();
    for (const c of this.clients.values()) {
      this._send(c.ws, { type: "browsers", browsers: list });
    }
  }

  listBrowsers() {
    return [...this.clients.entries()].map(([id, c]) => ({
      browserId: id, name: c.meta.browserName, port: c.meta.port, connected: c.ws.readyState === 1,
    }));
  }

  // 选中目标浏览器；未指定时若只有一个在线就自动用它的 id
  resolveTarget(browserId) {
    if (browserId && this.clients.has(browserId)) return browserId;
    if (!browserId && this.clients.size === 1) return [...this.clients.keys()][0];
    return null;
  }

  async command(browserId, action, params = {}, timeoutMs = 30000) {
    if (!this.resolveTarget(browserId) && !this.sharedOwner) {
      // 客户端模式：经共享口转发给已有桥主人
      try { return await this._forward(browserId, action, params, timeoutMs); }
      catch (e) {
        const info = await this.probeShared();
        if (info) throw new Error(`已接已有桥(共享口${SHARED_PORT})但命令转发失败：${e.message || e}`);
        /* 主人不在，走本地报错 */
      }
    }
    return this._commandLocal(browserId, action, params, timeoutMs);
  }
  async _commandLocal(browserId, action, params = {}, timeoutMs = 30000) {
    const id = this.resolveTarget(browserId);
    if (!id) throw new Error("没有可操控的浏览器；先让扩展连上，或用 browsers 工具查看在线浏览器");
    const client = this.clients.get(id);
    const cmdId = `c${++this.seq}`;
    return new Promise((resolve) => {
      const timer = setTimeout(() => {
        client.pending.delete(cmdId);
        resolve({ ok: false, error: `命令超时：${action}` });
      }, timeoutMs);
      client.pending.set(cmdId, (msg) => {
        clearTimeout(timer);
        resolve(msg);
      });
      this._send(client.ws, { type: "command", id: cmdId, action, params });
    });
  }

  close() { for (const s of this.servers) s.close(); }
}
