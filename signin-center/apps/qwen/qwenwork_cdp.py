# -*- coding: utf-8 -*-
"""借千问办公客户端自己的会话做事（CDP）。

## 为什么要这个

签到（`/api/v1/me/daily-check-in/*`）用的是客户端内部那套 **web 身份会话**，
和 `auth-v2.dat` 里的 OAuth token 不是一回事，直接拿 token 打会 401
（"User not authenticated"）。

客户端自己开着 DevTools 调试端口（`%APPDATA%\\QwenWorkCN\\DevToolsActivePort`），
它的渲染进程里暴露了 `window.desktopApi`，其中：

    desktopApi.getCreditsGrowthCardRuntime()     → 签到状态 + 邀请积分
    desktopApi.claimCreditsGrowthCardCheckin()   → 领今日签到

调用这两个就等于在软件里点签到按钮，认证/域名/请求头全部由客户端自己处理，
不需要我们逆协议。

## 前置条件

  - 千问办公客户端正在运行（同一个 Windows 用户、同一个数据目录）
  - 客户端打开了调试端口（默认就有，DevToolsActivePort 文件存在即可）

## 用法

    import qwenwork_cdp as C
    if C.available():
        st = C.checkin_status()      # {"status": "...", ...}
        r  = C.claim_checkin()       # {"result": "CLAIMED", ...}
"""

import base64
import json
import os
import socket
import struct
import urllib.request

DATA_DIR = os.path.join(os.environ.get("APPDATA", ""), "QwenWorkCN")
DEVTOOLS_FILE = os.path.join(DATA_DIR, "DevToolsActivePort")

_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class CdpError(Exception):
    """CDP 连接/调用失败。"""


# ---------------------------------------------------------------------------
def devtools_port() -> str:
    try:
        with open(DEVTOOLS_FILE, encoding="utf-8") as f:
            return f.read().split()[0].strip()
    except (OSError, IndexError) as e:
        raise CdpError("读不到 DevToolsActivePort：%s" % e)


def available() -> bool:
    """客户端在跑且调试端口通。"""
    try:
        port = devtools_port()
        url = "http://127.0.0.1:%s/json/version" % port
        with _NO_PROXY.open(url, timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def _http(port, path, timeout=10):
    url = "http://127.0.0.1:%s%s" % (port, path)
    with _NO_PROXY.open(url, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


# ---------------------------------------------------------------------------
class _WS:
    """极简 WebSocket 客户端（只够跑 CDP 的文本帧）。"""

    def __init__(self, url, timeout=30):
        u = url.split("://", 1)[1]
        hostport, path = u.split("/", 1)
        host, port = hostport.rsplit(":", 1)
        self.s = socket.create_connection((host, int(port)), timeout=timeout)
        self.s.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET /%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\n"
               "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
               "Sec-WebSocket-Version: 13\r\n\r\n" % (path, hostport, key))
        self.s.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.s.recv(4096)
            if not chunk:
                raise CdpError("WebSocket 握手被断开")
            buf += chunk
        if b" 101 " not in buf.split(b"\r\n")[0]:
            raise CdpError("WebSocket 握手失败：%r" % buf.split(b"\r\n")[0][:80])
        self.buf = b""
        self._id = 0

    def _send(self, obj):
        payload = json.dumps(obj).encode()
        hdr = bytearray([0x81])
        n = len(payload)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr += struct.pack(">H", n)
        else:
            hdr.append(0x80 | 127)
            hdr += struct.pack(">Q", n)
        mask = os.urandom(4)
        hdr += mask
        self.s.sendall(bytes(hdr) + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

    def _recv(self):
        while True:
            if len(self.buf) >= 2:
                ln = self.buf[1] & 0x7F
                off = 2
                if ln == 126:
                    while len(self.buf) < 4:
                        self.buf += self.s.recv(4096)
                    ln = struct.unpack(">H", self.buf[2:4])[0]
                    off = 4
                elif ln == 127:
                    while len(self.buf) < 10:
                        self.buf += self.s.recv(4096)
                    ln = struct.unpack(">Q", self.buf[2:10])[0]
                    off = 10
                while len(self.buf) < off + ln:
                    chunk = self.s.recv(65536)
                    if not chunk:
                        raise CdpError("WebSocket 被关闭")
                    self.buf += chunk
                payload = self.buf[off:off + ln]
                self.buf = self.buf[off + ln:]
                try:
                    return json.loads(payload.decode("utf-8", "replace"))
                except ValueError:
                    continue
            chunk = self.s.recv(65536)
            if not chunk:
                raise CdpError("WebSocket 被关闭")
            self.buf += chunk

    def call(self, method, params=None, timeout_ms=30000):
        self._id += 1
        mid = self._id
        self._send({"id": mid, "method": method, "params": params or {}})
        while True:
            msg = self._recv()
            if msg.get("id") == mid:
                return msg

    def evaluate(self, expr, await_promise=False, timeout_ms=30000):
        r = self.call("Runtime.evaluate",
                      {"expression": expr, "returnByValue": True,
                       "awaitPromise": await_promise,
                       "userGesture": True,
                       "timeout": timeout_ms})
        res = (r.get("result") or {}).get("result") or {}
        if "value" in res:
            return res["value"]
        if res.get("description"):
            raise CdpError(res["description"][:300])
        return None

    def close(self):
        try:
            self.s.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
def _page_ws(timeout=30):
    port = devtools_port()
    targets = _http(port, "/json/list")
    page = next((t for t in targets if t.get("type") == "page"), None)
    if not page:
        raise CdpError("客户端没有 page target（可能还在启动）")
    return _WS(page["webSocketDebuggerUrl"], timeout=timeout)


def _js_await(expr: str) -> str:
    return ("(async()=>{try{return JSON.stringify(await (%s))}"
            "catch(e){return 'ERR '+(e&&e.message||e)}})()" % expr)


def _call_api(method: str, timeout_ms=30000):
    """调用 window.desktopApi.<method>()，返回解析后的对象。"""
    w = _page_ws(timeout=max(30, timeout_ms // 1000 + 10))
    try:
        raw = w.evaluate(_js_await("window.desktopApi.%s()" % method),
                         await_promise=True, timeout_ms=timeout_ms)
    finally:
        w.close()
    if isinstance(raw, str) and raw.startswith("ERR "):
        raise CdpError(raw[4:])
    if raw in (None, ""):
        return {}
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return {}


# ---------------------------------------------------------------------------
# 对外
# ---------------------------------------------------------------------------
def growth_runtime() -> dict:
    """签到状态 + 邀请积分（等同卡片上的「今日已签 / 连签」数据）。"""
    return _call_api("getCreditsGrowthCardRuntime") or {}


def claim_checkin() -> dict:
    """领今日签到。返回 {"result": "CLAIMED"|"ALREADY_CLAIMED", ...}。"""
    return _call_api("claimCreditsGrowthCardCheckin") or {}


def checkin_status() -> dict:
    """把 growth_runtime 归一成醒目的签到字段。"""
    rt = growth_runtime()
    dc = (rt or {}).get("dailyCheckIn") or {}
    if not dc:
        return {}
    return {
        "status": dc.get("status"),
        "checked_today": dc.get("status") == "CLAIMED_TODAY",
        "claimable": dc.get("status") == "CLAIMABLE",
        "reward_credits": dc.get("rewardCredits"),
        "streak_days": dc.get("currentStreakDays"),
        "total_claim_days": dc.get("totalClaimDays"),
        "total_reward_credits": dc.get("totalRewardCredits"),
        "next_claim_at": dc.get("nextClaimAt"),
        "invitation_credits": rt.get("invitationRewardsCredits"),
        "raw": rt,
    }


if __name__ == "__main__":
    print("客户端可用:", available())
    if available():
        print("runtime:", json.dumps(growth_runtime(), ensure_ascii=False, indent=1))
