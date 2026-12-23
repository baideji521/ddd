# -*- coding: utf-8 -*-
"""TRAE 凭据续期（每账号独立，挂件自己跑，不需要点客户端 UI）。

凭据结构（逆向自 main.js 的 iCubeAuthManager / userStorage / byteCrypto）：
  storage.json
    "iCubeAuthInfo://icube-dc:<deviceId>"  → 设备密钥对（AES 加密，见 trae_crypto）
    "iCubeAuthInfo://icube.cloudide"       → refreshToken / token / expiredAt / userId

续期链路：
  1) 首选纯 HTTP：ExchangeToken
       POST https://api.trae.cn/trae/api/v3/oauth/ExchangeToken
       header: Content-Type + x-cloudide-token(<旧 token>)
       body  : ClientID/RefreshToken/DeviceInfo/DeviceProof/IDEVersion
       DeviceProof.Signature = ECDSA-P256-SHA256("POST /path <clientId> <rt> <ts> <nonce>")
     服务端对非客户端原生网络栈（aha）的请求会返回 20403 Token device not match，
     所以纯 HTTP 只能算"碰运气"，失败就走 2)。
  2) 兜底（可靠）：让客户端自己刷
       - 用解密器把 storage.json 里该账号的 expiredAt 改成过去时间（备份原值）
       - 带调试端口拉起 TRAE；客户端启动即用 refreshToken 换新 token
       - 用 CDP 抓渲染进程里真实注入的 Authorization → 落盘
       - 把客户端的 token/expiredAt 写回去，保持客户端状态一致
     客户端同一个 refreshToken 可重复使用（实测多次成功），所以这条链路稳定。
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import pathlib
import re
import sys
import time
import uuid

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(HERE))

import trae_crypto as CR  # noqa: E402
import trae_api as API  # noqa: E402

CLIENT_ID = "ono9krqynydwx5"
IDE_VERSION = "3.4.30"
HOST = "https://api.trae.cn"
EXCHANGE_PATH = "/trae/api/v3/oauth/ExchangeToken"

TRAE_HOME = API.TRAE_HOME
TRAE_STORAGE = TRAE_HOME / "User" / "globalStorage" / "storage.json"
TRAE_EXE = API.TRAE_EXE
PORT = 9333


class RefreshError(RuntimeError):
    pass


# ------------------------------------------------------------------ 读 TRAE 存储
def read_trae_state() -> dict:
    """从 TRAE 的 storage.json 解密出设备密钥对（含 deviceId）和 cloudide 认证信息。

    优先走 Node 助手（WorkBuddy 同款：借客户端运行时解密），失败再退回纯 Python。
    """
    try:
        import trae_auth as A
        if A.available():
            st = A.state()
            st["device"].setdefault("deviceId", "")
            return {"device": st["device"], "cloudide": st["cloudide"]}
    except Exception:
        pass

    if not TRAE_STORAGE.exists():
        raise RefreshError("找不到 TRAE 存储：%s" % TRAE_STORAGE)
    try:
        doc = json.loads(TRAE_STORAGE.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RefreshError("storage.json 读取失败：%s" % exc)

    device, cloudide, device_id = None, None, ""
    for k, v in doc.items():
        k = str(k)
        if not k.startswith("iCubeAuthInfo://") or not isinstance(v, str):
            continue
        plain = CR.decrypt_text(v)
        if not plain:
            continue
        if "icube-dc:" in k:
            try:
                device = json.loads(plain)
            except Exception:
                pass
            device_id = k.split("icube-dc:", 1)[1].strip()
        elif k.endswith("icube.cloudide"):
            try:
                cloudide = json.loads(plain)
            except Exception:
                pass

    if not device or not device.get("privateKeyPEM"):
        raise RefreshError("没解出设备私钥（客户端没登录过？）")
    if not cloudide or not cloudide.get("refreshToken"):
        raise RefreshError("没解出 refreshToken")
    device["deviceId"] = device_id
    return {"device": device, "cloudide": cloudide}


def _account_files(name: str):
    d = API.account_dir(name)
    return d / "device_key.json", d / "cloudide.json"


def read_live_into(name: str) -> dict:
    """从 TRAE 当前登录的账号读一份**完整**快照，写到 accounts/<name>/。

    关键：cloudide 里必须保留客户端原样的完整 userInfo 结构
    （userId + account + uidFusionInfo + host + userRegion …），
    否则客户端启动时会 parseUserInfo 失败 → 判定损坏 → clearUserInfo。
    """
    loc = read_trae_state()
    d = API.account_dir(name)
    d.mkdir(parents=True, exist_ok=True)
    dev_p, cloud_p = _account_files(name)
    dev_p.write_text(json.dumps(loc["device"], ensure_ascii=False, indent=1), encoding="utf-8")
    cloud_p.write_text(json.dumps(loc["cloudide"], ensure_ascii=False, indent=1), encoding="utf-8")
    _capture_template()
    return loc


def load_local(name: str, force_from_trae: bool = False) -> dict:
    dev_p, cloud_p = _account_files(name)
    if not force_from_trae and dev_p.exists() and cloud_p.exists():
        try:
            dev = json.loads(dev_p.read_text(encoding="utf-8"))
            if dev.get("privateKeyPEM") and dev.get("deviceId"):
                return {"device": dev, "cloudide": json.loads(cloud_p.read_text(encoding="utf-8"))}
        except Exception:
            pass
    return read_live_into(name)


# ------------------------------------------------------------------ 设备信息
def _account_machine(name: str = "") -> dict:
    """该账号自己的机器码（device_identity / device_fp），没有回 {}。"""
    if not name:
        return {}
    out = {}
    for fn in ("device_identity.json", "device_fp.json"):
        try:
            d = json.loads((API.account_dir(name) / fn).read_text(
                encoding="utf-8"))
        except Exception:
            continue
        for k in ("machine_id", "machine_uuid", "sqm_id", "dev_device_id"):
            if d.get(k) and k not in out:
                out[k] = str(d[k])
    return out


def _machine_id(name: str = "") -> str:
    own = _account_machine(name).get("machine_id")
    if own:
        return own
    logs = TRAE_HOME / "logs"
    if logs.exists():
        try:
            dirs = sorted([d for d in logs.iterdir() if d.is_dir()],
                          key=lambda x: x.stat().st_mtime, reverse=True)[:12]
        except Exception:
            dirs = []
        for d in dirs:
            for name, pat in (("dynamicConfig.log", r"mid=([0-9a-f]{64})"),
                              ("alog.log", r'"machineId":"([0-9a-f]{64})"')):
                f = d / name
                if not f.exists():
                    continue
                try:
                    txt = f.read_text(encoding="utf-8", errors="replace")[:400000]
                except Exception:
                    continue
                m = re.search(pat, txt)
                if m:
                    return m.group(1)
    try:
        raw = (TRAE_HOME / "machineid").read_text(encoding="utf-8").strip()
        if raw:
            import hashlib
            return hashlib.sha256(raw.encode()).hexdigest()
    except Exception:
        pass
    return ""


def _template() -> dict:
    try:
        return json.loads((API.ACCOUNTS / "device_info_template.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def _capture_template() -> None:
    if (API.ACCOUNTS / "device_info_template.json").exists():
        return
    logs = TRAE_HOME / "logs"
    if not logs.exists():
        return
    try:
        dirs = sorted([d for d in logs.iterdir() if d.is_dir()],
                      key=lambda x: x.stat().st_mtime, reverse=True)[:12]
    except Exception:
        return
    for d in dirs:
        f = d / "main.log"
        if not f.exists():
            continue
        try:
            txt = f.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        m = re.search(r"\[exchangeToken\(?:ByRefreshToken\)?\] request \S+ (\{.*)", txt)
        if not m:
            continue
        raw = m.group(1)
        depth, end = 0, 0
        for i, ch in enumerate(raw):
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        try:
            info = json.loads(raw[:end]).get("DeviceInfo") or {}
        except Exception:
            continue
        if info:
            info.pop("DevicePublicKey", None)
            API.ACCOUNTS.mkdir(parents=True, exist_ok=True)
            (API.ACCOUNTS / "device_info_template.json").write_text(
                json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
            return


def device_info(public_key_pem: str, device_id: str, name: str = "") -> dict:
    tpl = _template()
    return {
        "DeviceID": device_id,
        "MachineID": _machine_id(name),
        "PlatformCode": tpl.get("PlatformCode") or "IDE_PC",
        "DeviceType": tpl.get("DeviceType") or "PC",
        "DeviceName": tpl.get("DeviceName") or ((os.environ.get("COMPUTERNAME") or "PC") + "的电脑"),
        "DeviceModel": tpl.get("DeviceModel") or "",
        "ClientVersion": IDE_VERSION,
        "DevicePublicKey": public_key_pem,
        "DeviceBrand": tpl.get("DeviceBrand") or "",
        "DeviceCPU": tpl.get("DeviceCPU") or "",
        "OSInfo": tpl.get("OSInfo") or "windows",
        "OSVersion": tpl.get("OSVersion") or "Windows 11 Pro",
    }


def build_proof(private_key_pem: str, refresh_token: str) -> dict:
    key = serialization.load_pem_private_key(private_key_pem.encode(), password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise RefreshError("私钥不是 EC 类型")
    ts = int(time.time())
    nonce = uuid.uuid4().hex
    # 关键：客户端 main.js 的 F$e 用 join(`\n`)，换行分隔；不是空格！
    msg = "\n".join(["POST", EXCHANGE_PATH, CLIENT_ID, refresh_token, str(ts), nonce])
    sig = key.sign(msg.encode(), ec.ECDSA(hashes.SHA256()))
    return {"Signature": base64.b64encode(sig).decode(), "Timestamp": ts, "Nonce": nonce}


# ------------------------------------------------------------------ 1) 纯 HTTP
def _dig(doc: dict) -> dict:
    for cand in (doc, doc.get("Result") or {}, doc.get("result") or {}, doc.get("data") or {}):
        if not isinstance(cand, dict):
            continue
        tok = cand.get("Token") or cand.get("token")
        if tok:
            return {"token": tok,
                    "refreshToken": cand.get("RefreshToken") or cand.get("refreshToken") or "",
                    "expiredAt": cand.get("TokenExpireAt") or cand.get("ExpiredAt"),
                    "refreshExpiredAt": cand.get("RefreshExpireAt") or cand.get("RefreshExpiredAt")}
    return {}


def exchange_http(name: str, timeout: int = 30) -> dict:
    loc = load_local(name)
    dev, cloud = loc["device"], loc["cloudide"]
    rt = cloud.get("refreshToken") or ""
    if not rt:
        raise RefreshError("refreshToken 为空")
    proof = build_proof(dev["privateKeyPEM"], rt)
    body = {
        "ClientID": CLIENT_ID, "ClientSecret": "", "RefreshToken": rt,
        "DeviceInfo": device_info(dev["publicKeyPEM"], dev["deviceId"], name),
        "DeviceProof": {"Signature": proof["Signature"], "Timestamp": proof["Timestamp"],
                        "Nonce": proof["Nonce"]},
        "IDEVersion": IDE_VERSION,
    }
    headers = {"Content-Type": "application/json", "User-Agent": API.DEFAULT_UA}
    if cloud.get("token"):
        headers["x-cloudide-token"] = cloud["token"]

    # 首选 Node 助手（Electron/BoringSSL，和客户端同源），它比 OpenSSL 更接近客户端
    node_note = ""
    try:
        import trae_auth as A
        if A.available():
            r = A.exchange(body, {"Content-Type": "application/json",
                                  **({"x-cloudide-token": cloud["token"]} if cloud.get("token") else {})})
            if r.get("ok"):
                got = _dig(r.get("json") or {})
                if got.get("token"):
                    _apply_token(name, got["token"], got.get("refreshToken") or "",
                                 exp_ms=got.get("expiredAt"))
                    return {"action": "refreshed", "via": "node",
                            "user_id": API.entry(name).get("user_id"),
                            "exp": API.jwt_exp(got["token"]),
                            "days_left": round(API.days_left(name), 2)}
            node_note = (r.get("json") or {}).get("ResponseMetadata", {}).get("Error", {}).get("Message") or r.get("text", "")[:80]
    except Exception as exc:
        node_note = str(exc)[:80]

    status, text = API.http_post_json(HOST + EXCHANGE_PATH, headers, body, timeout=timeout)
    try:
        d = json.loads(text)
    except Exception:
        raise RefreshError("HTTP %s 非 JSON：%s" % (status, text[:160]))
    if status != 200:
        err = (((d.get("ResponseMetadata") or {}).get("Error") or {}).get("Message")
               or json.dumps(d, ensure_ascii=False)[:160])
        raise RefreshError("HTTP %s %s（node: %s）" % (status, err, node_note or "-"))
    got = _dig(d)
    if not got.get("token"):
        raise RefreshError("ExchangeToken 没返回 token")
    _apply_token(name, got["token"], got.get("refreshToken") or "",
                 exp_ms=got.get("expiredAt"))
    return {"action": "refreshed", "via": "http", "user_id": API.load_auth(name).get("user_id"),
            "exp": API.jwt_exp(got["token"]),
            "days_left": round(API.days_left(name), 2)}


def _machine_headers(name: str = "") -> dict:
    """真实设备头（来自渲染进程抓包）：
        X-Market-User-Id = machineid 文件内容
        VSCode-SessionId  = sha256(machineid)
    """
    import hashlib
    mid = _account_machine(name).get("machine_uuid") or ""
    if not mid:
        try:
            mid = (TRAE_HOME / "machineid").read_text(encoding="utf-8").strip()
        except Exception:
            pass
    sid = hashlib.sha256(mid.encode()).hexdigest() if mid else _machine_id(name)
    return {"X-Market-User-Id": mid, "VSCode-SessionId": sid}


def _apply_token(name: str, token: str, refresh_token: str = "", exp_ms=None) -> dict:
    """把新 token 写进 accounts/<name>/token.json 和 cloudide.json。"""
    mh = _machine_headers(name)
    tpl = _template()
    dev_id = API.account_device_id(name)
    headers = {
        "Authorization": "<REDACTED>" + token,
        "User-Agent": API.DEFAULT_UA,
        "X-User-Region": "CN",
        "X-Market-Client-Id": "VSCode 1.107.1",
        "X-Market-User-Id": mh["X-Market-User-Id"],
        "VSCode-SessionId": mh["VSCode-SessionId"],
        "x-lgw-req-sdk-type": "3",
        "x-net-sdk-domain-dispatch": "1",
        # 签到接口还要求这几个设备头（见 _applyUgDeviceHeaders），缺一个就是 9004
        "x-device-id": dev_id or "0",
        "x-device-brand": tpl.get("DeviceBrand") or "Unknown",
        "x-device-type": tpl.get("OSInfo") or "windows",
        "x-os-version": tpl.get("OSVersion") or "Windows 11 Pro",
        "x-app-version": IDE_VERSION,
    }
    exp = API.jwt_exp(token)
    doc = API.save_auth(name, headers, {"user_id": API.entry(name).get("user_id") or "",
                                        "exp": exp})
    _, cloud_p = _account_files(name)
    try:
        cloud = json.loads(cloud_p.read_text(encoding="utf-8"))
    except Exception:
        cloud = {}
    # 保留完整的 userInfo 结构，只更新 token 相关字段
    cloud["token"] = token
    if refresh_token:
        cloud["refreshToken"] = refresh_token
    if exp:
        cloud["expiredAt"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(exp)) + ".000Z"
    cloud.setdefault("userId", API.entry(name).get("user_id") or "")
    cloud_p.write_text(json.dumps(cloud, ensure_ascii=False, indent=1), encoding="utf-8")
    API.update_entry(name, exp=exp, last_refresh=time.strftime("%Y-%m-%d %H:%M:%S"))
    return doc


# ------------------------------------------------------------------ 2) 让客户端自己刷
def _storage_set_cloudide(mutator) -> None:
    """读 storage.json → 解密 cloudide → mutator(dict) → 加密写回（原文件备份一次）。"""
    doc = json.loads(TRAE_STORAGE.read_text(encoding="utf-8"))
    key = next((k for k in doc if str(k).endswith("icube.cloudide")), None)
    if not key or not isinstance(doc.get(key), str):
        raise RefreshError("storage.json 里没有 icube.cloudide")
    info = json.loads(CR.decrypt_text(doc[key]))
    mutator(info)
    doc[key] = CR.encrypt_text(json.dumps(info, ensure_ascii=False, separators=(",", ":")))
    bak = TRAE_STORAGE.with_suffix(".json.bak-trae")
    if not bak.exists():
        try:
            bak.write_bytes(TRAE_STORAGE.read_bytes())
        except Exception:
            pass
    TRAE_STORAGE.write_text(json.dumps(doc, ensure_ascii=False, indent=4), encoding="utf-8")


def _trae_running() -> bool:
    try:
        out = __import__("subprocess").run(
            ["tasklist", "/FI", "IMAGENAME eq Trae CN.exe", "/NH"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
        return "Trae CN" in (out.stdout or "")
    except Exception:
        return False


def _port_alive(port: int = PORT) -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/json/version" % port, timeout=5):
            return True
    except Exception:
        return False


def _start_trae(port: int = PORT) -> None:
    import subprocess
    subprocess.run(["taskkill", "/F", "/IM", "Trae CN.exe"], capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    time.sleep(4)
    subprocess.Popen([TRAE_EXE, "--remote-debugging-port=%d" % port],
                     cwd=str(pathlib.Path(TRAE_EXE).parent), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _wait_port(timeout: float = 60.0, port: int = PORT) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _port_alive(port):
            return True
        time.sleep(2)
    return False


def refresh_via_client(name: str, port: int = PORT, timeout: float = 120.0) -> dict:
    """强制客户端刷新一次，然后 CDP 抓新 token。"""
    import trae_token as T

    if not pathlib.Path(TRAE_EXE).exists():
        raise RefreshError("找不到 TRAE：%s" % TRAE_EXE)

    old_auth = None
    try:
        old_auth = API.load_auth(name)
    except Exception:
        pass
    old_exp = (old_auth or {}).get("exp") or 0

    # 1) 把客户端认为的过期时间改成过去（加密写回）
    def _expire(info):
        info["tokenReleaseAt"] = "2020-01-01T00:00:00.000Z"
        info["expiredAt"] = "2020-01-01T00:00:00.000Z"
    _storage_set_cloudide(_expire)

    # 2) 拉起客户端（已在带端口运行就不打扰）
    if not _port_alive(port):
        _start_trae(port)
    if not _wait_port(60, port):
        raise RefreshError("TRAE 调试端口起不来")

    # 3) 轮询抓取，直到拿到真 token（客户端登录/刷新可能需要几十秒）
    got, best = None, None
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(3)
        try:
            # save=True：把抓到的**整套**请求头一起落盘（设备指纹是账号级的，
            # 只取 token 会让 agent 通道缺 x-device-* 被判异常流量）
            r = asyncio.run(T.capture_async(port, timeout=25, save=True, name=name))
        except Exception:
            continue
        tok = (r.get("headers") or {}).get("Authorization", "").replace("Cloud-IDE-JWT ", "").strip()
        if len(tok) < 80:
            continue
        best = r
        exp = r.get("exp") or 0
        if exp and exp > (old_exp or 0) + 60:
            got = r
            break

    if not got:
        got = best
    if not got:
        raise RefreshError("客户端刷新后仍抓不到凭据（登录可能未完成）")

    token = (got.get("headers") or {}).get("Authorization", "").replace("Cloud-IDE-JWT ", "").strip()
    if not token:
        raise RefreshError("抓到的凭据里没有 Authorization")

    _apply_token(name, token)

    # 4) 把 token/expiredAt 写回客户端，保持两边一致
    exp = got.get("exp")

    def _restore(info):
        info["token"] = token
        if exp:
            info["expiredAt"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(exp)) + ".000Z"
            info["tokenReleaseAt"] = info["expiredAt"]
    try:
        _storage_set_cloudide(_restore)
    except Exception:
        pass

    return {"action": "refreshed", "via": "client",
            "user_id": got.get("user_id") or API.entry(name).get("user_id"),
            "exp": exp, "days_left": round(API.days_left(name), 2)}


# ------------------------------------------------------------------ 对外
def capture_full(name: str, port: int = PORT, timeout: float = 40.0) -> dict:
    """从客户端抓一份**完整**凭据快照并落盘。

    这是「刷新当前账号凭据」的核心：不只拿 token，还要把整套设备指纹头
    （x-device-id / x-device-cpu / x-machine-id / x-lscbd-aid / x-os-version
    / x-medusa …）一起存进该账号的 token.json。

    agent 通道的这些头是**账号级**的，硬编码或跨账号复用会让上游判成
    异常设备直接 4011（典型症状：另一个账号正常，这个账号一直失败）。
    """
    import trae_token as T

    # 只复用已经在跑的客户端，不主动拉起（用户没开就不打扰）
    if not _port_alive(port):
        raise RefreshError("客户端没有开调试端口，跳过 CDP 抓取"
                           "（挂件不会主动启动 TRAE）")

    r = asyncio.run(T.capture_async(port, timeout=timeout, save=True, name=name))
    hdr = r.get("headers") or {}
    return {"ok": True, "via": "cdp-capture",
            "user_id": r.get("user_id") or "",
            "exp": r.get("exp"),
            "header_count": len(hdr),
            "has_device": bool(hdr.get("x-device-id") or hdr.get("x-device-brand")),
            "saved": r.get("saved")}


def refresh_and_capture(name: str | None = None, port: int = PORT,
                        force: bool = True) -> dict:
    """刷新凭据 + 采集设备指纹。

    设备指纹不再靠 CDP 抓包：那是 130 秒级的操作，挂件上表现为
    "一直正在刷新凭证"。指纹直接读客户端本地文件（毫秒级）。

    force=True：**不看剩余天数、直接续期**。
    手动点「刷新当前账号凭据」就是要立刻把当前账号续上，
    不能被随机阈值挡住（阈值只用于自动续期，防止后台频繁请求）。
    """
    name = API.resolve(name)
    out = {"name": name}

    # 1) 设备指纹：本地直接读，不联网、不重启客户端
    fp = {}
    try:
        import trae_device as DEV
        fp = DEV.fingerprint(name)
        out["headers"] = fp
        out["header_count"] = len(fp)
        if fp:
            try:
                p = API.account_dir(name) / "device_fp.json"
                p.write_text(json.dumps(fp, ensure_ascii=False, indent=1),
                             encoding="utf-8")
            except Exception:
                pass
    except Exception as exc:
        out["fingerprint_error"] = str(exc)[:120]

    # 2) 续期。只走 node/http：客户端重启方案要 130 秒以上，不放在这里
    before = 0
    try:
        before = API.entry(name).get("exp") or 0
    except Exception:
        before = 0
    try:
        r = refresh(name, prefer="node", allow_client=False)
        out.update({"exp": r.get("exp"), "via": r.get("via")})
        try:
            out["exp_extended"] = bool(r.get("exp")
                                       and int(r.get("exp")) > int(before))
        except Exception:
            out["exp_extended"] = None
    except Exception as exc:
        out["refresh_error"] = str(exc)[:160]
        out["exp_extended"] = False

    # 3) 补齐并规范化凭据快照 —— 保证「刷新」后所有必需数据齐全。
    #    即使这次只拿到部分头，也要用账号自己的设备身份补全后落盘，
    #    否则签到/agent 通道会因为缺 x-device-id 之类而失败。
    try:
        cur = API.load_auth(name)
        API.save_auth(name, cur.get("headers") or {},
                      {"user_id": cur.get("user_id") or "",
                       "exp": cur.get("exp") or out.get("exp")})
        out["headers_saved"] = len((API.load_auth(name).get("headers") or {}))
    except Exception as exc:
        out["save_error"] = str(exc)[:120]

    # 4) 账号资料（手机号/昵称）—— OpenCode 显示名依赖它
    try:
        import trae_names as N
        pr = N.sync_profile(name) or {}
        out["profile_ok"] = bool(pr.get("ok"))
    except Exception as exc:
        out["profile_error"] = str(exc)[:120]

    # 5) 客户端真实模型信息（倍率/上下文/档位）—— OpenCode 配置依赖它
    try:
        import trae_modelinfo as MI
        mi = MI.save(str(API.entry(name).get("user_id") or ""))
        out["models_saved"] = len(mi)
    except Exception as exc:
        out["modelinfo_error"] = str(exc)[:120]

    out["days_left"] = round(API.days_left(name), 2)
    return out


def refresh(name: str | None = None, prefer: str = "http",
            allow_client: bool = True) -> dict:
    """续期。allow_client=False 时不做客户端重启方案（那个要 130 秒+）。"""
    name = API.resolve(name)
    errors = []
    # 首选 node/http：已确认签名算法（换行分隔）+ BoringSSL，能真正换新 token
    # 客户端重启方案作为最后兜底（它改的是客户端当前登录账号，不适合任意账号）
    if prefer == "client":
        order = ("client", "node", "http")
    elif allow_client:
        order = ("node", "http", "client")
    else:
        order = ("node", "http")
    for how in order:
        try:
            if how in ("node", "http"):
                r = exchange_http(name)
                # 确认 exp 真的变大，否则不算成功
                new_exp = int(r.get("exp") or API.entry(name).get("exp") or 0)
            else:
                r = refresh_via_client(name)
                new_exp = int(r.get("exp") or 0)
            if how != "client" and new_exp <= 0:
                raise RefreshError("续期后 exp 无效")
            return r
        except Exception as exc:
            errors.append("%s: %s" % (how, exc))
    raise RefreshError("续期失败 —— " + " | ".join(errors))


def renew_threshold(name: str) -> float:
    """该账号的续期阈值（天）：每个账号固定一个 10~14 的随机值。

    为什么随机而不是统一：
      所有账号总在同一时刻、同一剩余天数续期，请求节奏过于一致，
      容易被上游识别成脚本。给每个账号一个固定的随机阈值，
      行为就接近真人（有人 12 天续、有人 14 天续）。

    阈值一旦定下就存进账号目录，之后一直用它：
      否则每次调用都重新随机，等于没有阈值（可能刚续完又立刻再续）。
    """
    import secrets
    p = API.account_dir(name) / "renew_policy.json"
    try:
        if p.exists():
            d = json.loads(p.read_text(encoding="utf-8"))
            v = float(d.get("threshold_days") or 0)
            if 1 <= v <= 30:
                return v
    except Exception:
        pass
    # 第一次：在 10~14 之间取一个，保留一位小数
    val = round(10 + secrets.randbelow(41) / 10.0, 1)   # 10.0 ~ 14.0
    if val > 14.0:
        val = 14.0
    try:
        p.write_text(json.dumps({
            "threshold_days": val,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass
    return val


def ensure_fresh(name: str | None = None, threshold_days: float | None = None) -> dict:
    """剩余天数降到该账号的随机阈值以下才续期。

    threshold_days 传 None 时用账号自己的随机值（10~14 天）。
    """
    name = API.resolve(name)
    if threshold_days is None:
        threshold_days = renew_threshold(name)
    left = API.days_left(name)
    if left >= 0 and left > threshold_days:
        return {"action": "skip", "name": name, "days_left": round(left, 2),
                "threshold": threshold_days}
    r = refresh(name)
    r["name"] = name
    r["threshold"] = threshold_days
    return r


if __name__ == "__main__":
    cmd = (sys.argv[1] if len(sys.argv) > 1 else "ensure").lower()
    who = sys.argv[2] if len(sys.argv) > 2 else None
    try:
        if cmd == "ensure":
            print(json.dumps(ensure_fresh(who), ensure_ascii=False, indent=1))
        elif cmd == "refresh":
            print(json.dumps(refresh(who, prefer="client" if "--client" in sys.argv else "http"),
                             ensure_ascii=False, indent=1))
        elif cmd == "read":
            loc = read_trae_state()
            print("私钥      :", bool(loc["device"].get("privateKeyPEM")))
            print("deviceId  :", loc["device"].get("deviceId"))
            print("refreshTok:", (loc["cloudide"].get("refreshToken") or "")[:30])
            print("userId    :", loc["cloudide"].get("userId"))
            print("MachineID :", _machine_id())
        else:
            print("用法: trae_refresh.py [ensure|refresh|read] [账号] [--client]")
    except Exception as exc:
        print("失败：%s" % exc)
        raise SystemExit(1)
