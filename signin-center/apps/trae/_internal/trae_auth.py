# -*- coding: utf-8 -*-
"""凭据助手调用层（WorkBuddy 同款操作）。

WorkBuddy 的 signin.py 是这样拿 token 的：
    subprocess.Popen([WorkBuddy.exe, "-e", AUTH_HELPER_JS], env={ELECTRON_RUN_AS_NODE:1})
    stdin 写一条 JSON，stdout 读一条 JSON

这里对 TRAE 做一模一样的事：
    subprocess.Popen([Trae CN.exe, trae_helper.js], env={ELECTRON_RUN_AS_NODE:1})

好处：
  - 解密逻辑跑在客户端自己的运行时里（同源、同版本），不用在 Python 里另复刻一套
  - 发 ExchangeToken 用的是 Electron 的 BoringSSL（versions.openssl=0.0.0），
    和 Chromium 同源；纯 Python/OpenSSL 会被网关以 20403 拒绝
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import threading
import time

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(HERE))

import trae_api as API  # noqa: E402

HELPER = HERE / "trae_helper.js"
TIMEOUT = 35.0
IN_LIMIT = 1024 * 1024
OUT_LIMIT = 4 * 1024 * 1024

_HELPER_OK = None      # 缓存探测结果


class HelperError(RuntimeError):
    pass


def available() -> bool:
    global _HELPER_OK
    if _HELPER_OK is None:
        try:
            r = call({"op": "probe"}, timeout=20)
            _HELPER_OK = bool(r.get("ok"))
        except Exception:
            _HELPER_OK = False
    return bool(_HELPER_OK)


def call(payload: dict, timeout: float = TIMEOUT) -> dict:
    """跑一次助手：stdin 一条 JSON，stdout 一条 JSON。"""
    exe = API.TRAE_EXE
    if not pathlib.Path(exe).exists():
        raise HelperError("找不到 TRAE：%s" % exe)
    if not HELPER.exists():
        raise HelperError("找不到助手脚本：%s" % HELPER)

    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(data) > IN_LIMIT:
        raise HelperError("请求过大")
    env = {k: v for k, v in __import__("os").environ.items()
           if not k.upper().startswith(("NODE_", "ELECTRON_"))}
    env["ELECTRON_RUN_AS_NODE"] = "1"

    # STARTF_FORCEOFFFEEDBACK: Trae CN.exe 是 GUI 程序, 每秒被拉起时
    # Windows 会显示"正在启动"转圈光标; 关掉启动反馈, 鼠标不再转。
    si = subprocess.STARTUPINFO()
    si.dwFlags |= 0x80  # STARTF_FORCEOFFFEEDBACK
    try:
        p = subprocess.Popen([exe, str(HELPER)], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             env=env, shell=False, startupinfo=si,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as exc:
        raise HelperError("启动助手失败：%s" % exc)

    out, err = {}, {}

    def _read(name, pipe, limit):
        try:
            out[name] = pipe.read(limit + 1)
            if len(out[name]) > limit:
                p.kill()
        except Exception:
            pass

    threads = [threading.Thread(target=_read, args=("stdout", p.stdout, OUT_LIMIT), daemon=True),
               threading.Thread(target=_read, args=("stderr", p.stderr, 8192), daemon=True)]
    for t in threads:
        t.start()
    try:
        p.stdin.write(data)
        p.stdin.close()
    except Exception:
        pass
    try:
        p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        raise HelperError("助手超时")
    for t in threads:
        t.join(2)
    if p.poll() is None:
        p.kill()

    raw = (out.get("stdout") or b"").decode("utf-8", "replace").strip()
    if not raw:
        e = (out.get("stderr") or b"").decode("utf-8", "replace")[:300]
        raise HelperError("助手无输出（%s）" % (e or "exit %s" % p.returncode))
    try:
        return json.loads(raw.splitlines()[-1])
    except Exception:
        raise HelperError("助手返回非 JSON：%s" % raw[:200])


_STATE_CACHE = {"t": 0.0, "v": None}
_STATE_TTL = 15.0  # uid 检测每秒调用; 缓存 15 秒, 不再每秒拉起 Trae 助手


def state() -> dict:
    now = time.time()
    if _STATE_CACHE["v"] is not None and now - _STATE_CACHE["t"] < _STATE_TTL:
        return _STATE_CACHE["v"]
    v = _state_uncached()
    _STATE_CACHE["t"] = now
    _STATE_CACHE["v"] = v
    return v


def _state_uncached() -> dict:
    """通过助手读并解密本地认证状态。

    返回的 cloudide 是客户端原样的完整 userInfo（含 account / uidFusionInfo 等），
    不要裁剪字段——客户端 parseUserInfo 要求 userId + account 同时在。
    """
    r = call({"op": "state"})
    if not r.get("ok"):
        raise HelperError("读取状态失败：%s" % r.get("error"))
    cloudide = dict(r.get("cloudide") or {})
    # 兼容旧版助手：没回完整结构时用字段补齐
    cloudide.setdefault("refreshToken", r.get("refreshToken") or "")
    cloudide.setdefault("token", r.get("token") or "")
    cloudide.setdefault("expiredAt", r.get("expiredAt") or "")
    cloudide.setdefault("userId", r.get("userId") or "")
    return {"device": {"privateKeyPEM": r["privateKeyPEM"],
                       "publicKeyPEM": r["publicKeyPEM"],
                       "deviceId": r["deviceId"]},
            "cloudide": cloudide,
            "machine_id": r.get("machineId") or ""}


def exchange(body: dict, headers: dict, timeout: float = 40) -> dict:
    """通过助手（BoringSSL）发 ExchangeToken。返回 {ok,status,json,text}。"""
    _STATE_CACHE["v"] = None
    return call({"op": "exchange", "body": body, "headers": headers}, timeout=timeout)


if __name__ == "__main__":
    try:
        print(json.dumps(call({"op": "probe"}, timeout=20), ensure_ascii=False, indent=1))
        print(json.dumps({k: (v if k != "device" else "…")
                          for k, v in state().items()}, ensure_ascii=False, indent=1))
    except Exception as exc:
        print("失败：%s" % exc)
        raise SystemExit(1)
