# -*- coding: utf-8 -*-
"""千问办公（QwenWorkCN）本机凭据读取模块。

只做一件事：把客户端写出的登录态解出来，供其它脚本使用。
不会修改、不会上传、不会打印令牌。

## 凭据格式（实测 2.5.1 / Windows）

  <APPDATA>\\QwenWorkCN\\Local State
      os_crypt.encrypted_key — Chromium 标准方案：base64("DPAPI" + 加密块)
      解出来是 32 字节主密钥（AES-256-GCM 的 key）

  <APPDATA>\\QwenWorkCN\\auth-v2.dat
      v10 + 12 字节 nonce + (密文 + 末尾 16 字节 tag)
      用上面的主密钥做 AES-256-GCM 解密，得到 JSON：
        token / refreshToken / expiresAt / user / endpoints ...

  <APPDATA>\\QwenWorkCN\\auth.dat
      旧的 electron.safeStorage 格式，内容基本是占位符，可忽略。

## 用法

    from qwenwork_auth import load_identity, primary_token
    ident = load_identity()          # dict
    tok = primary_token(ident)       # 当前可用的 token 字符串

    # 刷新 device_token（签到网关用）
    dt = refresh_device_token(ident)
"""

import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

# --------------------------------------------------------------------------
# 默认路径（可用环境变量覆盖，便于多账号/多开场景）
# --------------------------------------------------------------------------
DATA_DIR_ENV = "QWENWORK_DATA_DIR"
DEFAULT_DATA_DIR = os.path.join(os.environ.get("APPDATA", ""), "QwenWorkCN")

# 端点（从凭据里读，读不到才用这些兜底）
FALLBACK_AUTH_ORIGIN = "https://qwenwork.cn"
FALLBACK_API_ORIGIN = "https://gateway.qwenwork.cn"
FALLBACK_DAILY_ORIGIN = "https://daily.gateway.qwenwork.cn"

_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class AuthError(Exception):
    """凭据读取/解密失败。"""


# --------------------------------------------------------------------------
# 底层：DPAPI 解 Chromium 的 encrypted_key
# --------------------------------------------------------------------------
def dpapi_unprotect(blob: bytes) -> bytes:
    """用 Windows DPAPI 解保护块（当前用户范围）。"""
    if sys.platform != "win32":
        raise AuthError("DPAPI 仅在 Windows 可用")
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _blob(data: bytes):
        buf = ctypes.create_string_buffer(data, len(data))
        return DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    src, _keep = _blob(blob)
    out = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(src), None, None, None, None, 0, ctypes.byref(out)):
        raise AuthError("DPAPI 解密失败（err=%d）" % ctypes.windll.kernel32.GetLastError())
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


# --------------------------------------------------------------------------
# AES-256-GCM（用 Windows CNG，无需第三方包）
# --------------------------------------------------------------------------
def aes_gcm_decrypt(key: bytes, nonce: bytes, blob: bytes) -> bytes:
    """blob = 密文 + 16 字节 tag。"""
    if sys.platform == "win32":
        return _gcm_decrypt_cng(key, nonce, blob)
    # 非 Windows 若装了 cryptography 就退而求其次
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        return AESGCM(key).decrypt(nonce, blob, None)
    except ImportError:
        raise AuthError("需要 Windows CNG 或 cryptography 包")


def aes_gcm_encrypt(key: bytes, nonce: bytes, plain: bytes) -> bytes:
    """返回密文 + 16 字节 tag（与客户端 auth-v2.dat 的布局一致）。"""
    ct, tag = _gcm_encrypt_cng(key, nonce, plain)
    return ct + tag


def _aead_struct(ctypes, wintypes):
    class AEAD(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.ULONG),
            ("dwInfoVersion", wintypes.ULONG),
            ("pbNonce", ctypes.POINTER(ctypes.c_ubyte)),
            ("cbNonce", wintypes.ULONG),
            ("pbAuthData", ctypes.POINTER(ctypes.c_ubyte)),
            ("cbAuthData", wintypes.ULONG),
            ("pbTag", ctypes.POINTER(ctypes.c_ubyte)),
            ("cbTag", wintypes.ULONG),
            ("pbMacContext", ctypes.POINTER(ctypes.c_ubyte)),
            ("cbMacContext", wintypes.ULONG),
            ("cbAAD", wintypes.ULONG),
            ("cbData", ctypes.c_ulonglong),
            ("dwFlags", wintypes.ULONG),
        ]
    return AEAD


def _gcm_encrypt_cng(key: bytes, nonce: bytes, plain: bytes):
    import ctypes
    from ctypes import wintypes

    AEAD = _aead_struct(ctypes, wintypes)
    bcrypt = ctypes.WinDLL("bcrypt.dll")

    def chk(status, what):
        if status != 0:
            raise AuthError("CNG %s 失败（0x%08x）" % (what, status & 0xFFFFFFFF))

    h_alg = ctypes.c_void_p()
    h_key = ctypes.c_void_p()
    try:
        chk(bcrypt.BCryptOpenAlgorithmProvider(ctypes.byref(h_alg), "AES", None, 0), "OpenAlg")
        mode = "ChainingModeGCM"
        chk(bcrypt.BCryptSetProperty(h_alg, "ChainingMode",
                                     ctypes.create_unicode_buffer(mode),
                                     (len(mode) + 1) * 2, 0), "SetMode")
        chk(bcrypt.BCryptGenerateSymmetricKey(h_alg, ctypes.byref(h_key), None, 0,
                                              key, len(key), 0), "GenKey")
        nbuf = (ctypes.c_ubyte * len(nonce)).from_buffer_copy(nonce)
        pbuf = (ctypes.c_ubyte * len(plain)).from_buffer_copy(plain)
        tag = (ctypes.c_ubyte * 16)()

        info = AEAD()
        info.cbSize = ctypes.sizeof(AEAD)
        info.dwInfoVersion = 1
        info.pbNonce = ctypes.cast(nbuf, ctypes.POINTER(ctypes.c_ubyte))
        info.cbNonce = len(nonce)
        info.pbTag = ctypes.cast(tag, ctypes.POINTER(ctypes.c_ubyte))
        info.cbTag = 16
        info.cbData = len(plain)

        out_sz = wintypes.ULONG(0)
        chk(bcrypt.BCryptEncrypt(h_key, pbuf, len(plain), ctypes.byref(info),
                                 None, 0, None, 0, ctypes.byref(out_sz), 0), "EncryptSize")
        obuf = (ctypes.c_ubyte * out_sz.value)()
        chk(bcrypt.BCryptEncrypt(h_key, pbuf, len(plain), ctypes.byref(info),
                                 None, 0, obuf, out_sz.value, ctypes.byref(out_sz), 0), "Encrypt")
        return bytes(obuf[:out_sz.value]), bytes(tag)
    finally:
        if h_key:
            bcrypt.BCryptDestroyKey(h_key)
        if h_alg:
            bcrypt.BCryptCloseAlgorithmProvider(h_alg, 0)


def _gcm_decrypt_cng(key: bytes, nonce: bytes, blob: bytes) -> bytes:
    import ctypes
    from ctypes import wintypes

    AEAD = _aead_struct(ctypes, wintypes)
    bcrypt = ctypes.WinDLL("bcrypt.dll")
    ct, tag = blob[:-16], blob[-16:]

    def chk(status, what):
        if status != 0:
            raise AuthError("CNG %s 失败（0x%08x）" % (what, status & 0xFFFFFFFF))

    h_alg = ctypes.c_void_p()
    h_key = ctypes.c_void_p()
    try:
        chk(bcrypt.BCryptOpenAlgorithmProvider(ctypes.byref(h_alg), "AES", None, 0), "OpenAlg")
        mode = "ChainingModeGCM"
        chk(bcrypt.BCryptSetProperty(h_alg, "ChainingMode",
                                     (len(mode) + 1) * 2 if False else
                                     ctypes.create_unicode_buffer(mode),
                                     (len(mode) + 1) * 2, 0), "SetMode")
        chk(bcrypt.BCryptGenerateSymmetricKey(h_alg, ctypes.byref(h_key), None, 0,
                                              key, len(key), 0), "GenKey")
        nbuf = (ctypes.c_ubyte * len(nonce)).from_buffer_copy(nonce)
        tbuf = (ctypes.c_ubyte * len(tag)).from_buffer_copy(tag)
        ibuf = (ctypes.c_ubyte * len(ct)).from_buffer_copy(ct)

        info = AEAD()
        info.cbSize = ctypes.sizeof(AEAD)
        info.dwInfoVersion = 1
        info.pbNonce = ctypes.cast(nbuf, ctypes.POINTER(ctypes.c_ubyte))
        info.cbNonce = len(nonce)
        info.pbTag = ctypes.cast(tbuf, ctypes.POINTER(ctypes.c_ubyte))
        info.cbTag = len(tag)
        info.cbData = len(ct)

        out_sz = wintypes.ULONG(0)
        chk(bcrypt.BCryptDecrypt(h_key, ibuf, len(ct), ctypes.byref(info),
                                 None, 0, None, 0, ctypes.byref(out_sz), 0), "DecryptSize")
        obuf = (ctypes.c_ubyte * out_sz.value)()
        chk(bcrypt.BCryptDecrypt(h_key, ibuf, len(ct), ctypes.byref(info),
                                 None, 0, obuf, out_sz.value, ctypes.byref(out_sz), 0), "Decrypt")
        return bytes(obuf[:out_sz.value])
    finally:
        if h_key:
            bcrypt.BCryptDestroyKey(h_key)
        if h_alg:
            bcrypt.BCryptCloseAlgorithmProvider(h_alg, 0)


# --------------------------------------------------------------------------
# 读凭据
# --------------------------------------------------------------------------
def data_dir(path: str | None = None) -> str:
    return path or os.environ.get(DATA_DIR_ENV) or DEFAULT_DATA_DIR


def _read_master_key(root: str) -> bytes:
    ls_path = os.path.join(root, "Local State")
    try:
        with open(ls_path, encoding="utf-8") as f:
            ls = json.load(f)
    except OSError as e:
        raise AuthError("读不到 Local State：%s" % e)
    except ValueError as e:
        raise AuthError("Local State 不是合法 JSON：%s" % e)

    enc_b64 = ((ls.get("os_crypt") or {}).get("encrypted_key") or "")
    if not enc_b64:
        raise AuthError("Local State 里没有 os_crypt.encrypted_key")
    raw = base64.b64decode(enc_b64)
    if raw[:5] != b"DPAPI":
        raise AuthError("encrypted_key 不是 DPAPI 格式（前缀 %r）" % raw[:5])
    key = dpapi_unprotect(raw[5:])
    if len(key) not in (16, 24, 32):
        raise AuthError("主密钥长度异常：%d" % len(key))
    return key


def load_identity(root: str | None = None) -> dict:
    """解出 auth-v2.dat，返回完整身份 dict。

    返回结构（节选）：
      {
        "schemaVersion": 3,
        "token": "<REDACTED>",
        "refreshToken": "<REDACTED>",
        "expiresAt": "2026-12-16T13:56:03.664Z",
        "user": {"id":..., "name":"6309", "tier":"个人基础版", ...},
        "endpoints": {"authOrigin":..., "apiOrigin":..., "protocol":...},
        "_auth_dir": "<数据目录>",
        "_key": b"<主密钥>"
      }

    `_key` 不参与序列化，仅供本模块内部刷新 device_token 用。
    """
    root = data_dir(root)
    key = _read_master_key(root)

    auth_v2 = os.path.join(root, "auth-v2.dat")
    if not os.path.isfile(auth_v2):
        raise AuthError("找不到 %s，请先登录千问办公桌面端" % auth_v2)

    with open(auth_v2, "rb") as f:
        raw = f.read()
    if raw[:3] != b"v10":
        raise AuthError("auth-v2.dat 格式未知（前缀 %r），客户端版本可能已变" % raw[:3])
    if len(raw) < 3 + 12 + 16:
        raise AuthError("auth-v2.dat 长度异常：%d" % len(raw))

    nonce = raw[3:15]
    blob = raw[15:]
    plain = aes_gcm_decrypt(key, nonce, blob)
    try:
        ident = json.loads(plain.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise AuthError("解密成功但内容不是 JSON：%s" % e)

    if not ident.get("token"):
        raise AuthError("凭据里没有 token")
    ident["_auth_dir"] = root
    ident["_key"] = key
    return ident


def primary_token(ident: dict | None = None) -> str:
    ident = ident or load_identity()
    return ident["token"]


def dumps_identity_bytes(ident: dict, key: bytes | None = None) -> bytes:
    """把身份 dict 加密成客户端可读的 auth-v2.dat 字节（v10 + nonce + 密文 + tag）。"""
    key = key or ident.get("_key")
    if not key:
        raise AuthError("缺少主密钥，无法加密凭据")
    body = {k: v for k, v in ident.items() if not k.startswith("_")}
    plain = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    nonce = os.urandom(12)
    return b"v10" + nonce + aes_gcm_encrypt(key, nonce, plain)


def refresh_tokens(ident: dict, timeout: int = 20) -> dict:
    """用 refreshToken 走 OAuth2 刷新，返回更新后的 ident（不落盘）。

    客户端每次启动都会刷新并**轮换** refreshToken，所以快照里的 refreshToken
    一旦没跟上轮换就会 invalid_grant —— 这时只能让用户重新登录一次。

    失败抛 AuthError，消息里带服务端原因。
    """
    rt = ident.get("refreshToken")
    if not rt:
        raise AuthError("凭据里没有 refreshToken")
    url = endpoints(ident)["auth"] + "/oauth2/token"
    form = urllib.parse.urlencode({
        "grant_type": "refresh_token",
        "refresh_token": rt,
        "client_id": ident.get("oauthClientId") or "qwenwork-desktop-app",
    }).encode("utf-8")
    req = urllib.request.Request(
        url, data=form, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded",
                 "Accept": "application/json",
                 "User-Agent": "QoderWork"})
    try:
        with _NO_PROXY.open(req, timeout=timeout) as r:
            body = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", "replace")
        try:
            err = json.loads(text).get("error_description") or text
        except ValueError:
            err = text
        raise AuthError("refresh 被拒（HTTP %d）：%s" % (e.code, str(err)[:200]))
    except Exception as e:
        raise AuthError("refresh 请求失败：%s: %s" % (type(e).__name__, e))

    at = body.get("access_token")
    if not at:
        raise AuthError("refresh 响应里没有 access_token")
    new = dict(ident)
    new["token"] = at
    if body.get("refresh_token"):
        new["refreshToken"] = body["refresh_token"]
    try:
        ttl = int(body.get("expires_in") or 0)
    except (TypeError, ValueError):
        ttl = 0
    if ttl > 0:
        import datetime
        exp = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=ttl)
        new["expiresAt"] = exp.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (exp.microsecond // 1000)
    # 服务端不返回 refreshToken 过期时间，去掉旧的过期标记（与 5779 快照一致）
    new.pop("refreshTokenExpiresAt", None)
    old_sess = ident.get("webIdentitySession") or {}
    new["webIdentitySession"] = {
        "version": 1,
        "sessionId": old_sess.get("sessionId") or "",
        "credentialRevision": int(old_sess.get("credentialRevision") or 0) + 1,
        "phase": "active",
    }
    return new


# --------------------------------------------------------------------------
# 端点
# --------------------------------------------------------------------------
def endpoints(ident: dict) -> dict:
    ep = (ident or {}).get("endpoints") or {}
    return {
        "auth": (ep.get("authOrigin") or FALLBACK_AUTH_ORIGIN).rstrip("/"),
        "api": (ep.get("apiOrigin") or FALLBACK_API_ORIGIN).rstrip("/"),
        "daily": FALLBACK_DAILY_ORIGIN.rstrip("/"),
        "protocol": ep.get("protocol") or "",
    }


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
def client_headers(token: str) -> dict:
    """和客户端一致的请求头（部分接口会校验）。"""
    return {
        "Authorization": "Bearer " + token,
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "QoderWork",
        "X-QwenWork-Version": "2.5.1",
        "X-QwenWork-Platform": "win32",
        "X-QwenWork-Arch": "x64",
        "X-QwenWork-Channel": "stable",
        "X-QwenWork-App-Mode": "cloud",
    }


def http_json(url: str, headers: dict, method: str = "GET", body=None, timeout: int = 20):
    """返回 (status, parsed_or_text)。失败不抛，交给调用方判断。"""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _NO_PROXY.open(req, timeout=timeout) as r:
            text = r.read().decode("utf-8", "replace")
            status = r.status
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", "replace")
        status = e.code
    except Exception as e:
        return -1, {"_error": "%s: %s" % (type(e).__name__, e)}
    try:
        return status, json.loads(text)
    except ValueError:
        return status, text


# --------------------------------------------------------------------------
# 业务接口
# --------------------------------------------------------------------------
def query_balance(ident: dict | None = None) -> dict:
    """查余额。实测可用。

    返回 {"ok": True, "balance": 898.05, "freeze": 0.0, ...}
    """
    ident = ident or load_identity()
    base = endpoints(ident)["api"]
    status, body = http_json(base + "/api/v1/adapter/user/balance",
                             client_headers(ident["token"]))
    if status != 200 or not isinstance(body, dict):
        return {"ok": False, "status": status, "raw": body}
    data = body.get("data") or {}
    try:
        bal = float(data.get("balance"))
    except (TypeError, ValueError):
        return {"ok": False, "status": status, "raw": body}
    return {"ok": True, "status": status, "balance": bal,
            "freeze": float(data.get("freeze_credit") or 0),
            "code": body.get("code"), "raw": body}


def refresh_device_token(ident: dict | None = None) -> dict:
    """用 refreshToken 换 device_token（签到网关用）。

    实测可用，返回 {"ok": True, "device_token": "eyJ...", "expires_at": ...}
    """
    ident = ident or load_identity()
    base = endpoints(ident)["api"]
    rt = ident.get("refreshToken")
    if not rt:
        return {"ok": False, "error": "凭据里没有 refreshToken"}
    status, body = http_json(
        base + "/api/v1/deviceToken/refresh",
        {"Accept": "application/json", "Content-Type": "application/json",
         "User-Agent": "qoderwork/2.5.1"},
        "POST", {"refresh_token": rt, "target": "c"})
    if status != 200 or not isinstance(body, dict):
        return {"ok": False, "status": status, "raw": body}
    dt = body.get("device_token") or body.get("token")
    if not dt:
        return {"ok": False, "status": status, "raw": body}
    return {"ok": True, "status": status, "device_token": dt,
            "refresh_token": body.get("refresh_token"),
            "expires_at": body.get("expires_at"),
            "expires_in": body.get("expires_in")}


if __name__ == "__main__":
    try:
        ident = load_identity()
    except AuthError as e:
        print("凭据读取失败：%s" % e)
        sys.exit(2)

    u = ident.get("user") or {}
    ep = endpoints(ident)
    print("用户      : %s（%s）" % (u.get("name"), u.get("tier")))
    print("user id   : %s" % u.get("id"))
    print("套餐      : %s" % u.get("planName"))
    print("到期      : %s" % ident.get("expiresAt"))
    print("apiOrigin : %s" % ep["api"])
    print("daily     : %s" % ep["daily"])

    bal = query_balance(ident)
    if bal["ok"]:
        print("余额      : %.4f（冻结 %.4f）" % (bal["balance"], bal["freeze"]))
    else:
        print("余额查询失败: %s" % bal)

    dt = refresh_device_token(ident)
    print("device_token: %s" % ("OK（%d 字符）" % len(dt["device_token"])
                                if dt["ok"] else "失败 %s" % dt))
