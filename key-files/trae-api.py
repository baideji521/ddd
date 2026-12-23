# -*- coding: utf-8 -*-
"""TRAE CN 接口客户端（纯 HTTP）。

协议逆向自客户端 main.js（iCubeEntitlementManagementService）：
    POST https://api.trae.cn/trae/api/v2/ug/checkin_credits/status   查签到
    POST https://api.trae.cn/trae/api/v2/ug/checkin_credits/claim    领签到
    POST https://api.trae.cn/trae/api/v2/ug/activity/info            活动
    POST https://api.trae.cn/trae/api/v2/pay/ide_user_pay_status     付费状态
    POST https://api.trae.cn/trae/api/v2/pay/user_current_entitlement_list  额度

鉴权：Authorization: Cloud-IDE-JWT <token>
      设备头：VSCode-SessionId / X-Market-User-Id / X-User-Region / x-lgw-req-sdk-type
"""
from __future__ import annotations

import json
import pathlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
ROOT = HERE.parent

# 直连（与 
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_post_json(url: str, headers: dict, obj, timeout: int = 30):
    """POST JSON，返回 (status, text)。不依赖第三方库，打包也稳。"""
    data = json.dumps(obj if obj is not None else {}, ensure_ascii=False).encode("utf-8")
    h = dict(headers or {})
    if not any(k.lower() == "content-type" for k in h):
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=h, method="POST")
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read().decode("utf-8", "replace")
        except Exception:
            return e.code, ""
    except Exception as e:
        raise RuntimeError("网络错误：%s" % e)
ACCOUNTS = ROOT / "accounts"
REGISTRY = ACCOUNTS / "accounts.json"
LOGS = ROOT / "logs"

BASE = "https://api.trae.cn"
DEFAULT_UA = "VSCode 1.107.1 (Trae CN)"
TRAE_HOME = pathlib.Path.home() / "AppData" / "Roaming" / "Trae CN"
TRAE_EXE = r"C:\Users\Administrator\AppData\Local\Programs\Trae CN\Trae CN.exe"


class TraeError(RuntimeError):
    pass


# -------------
def _ide_version() -> str:
    try:
        import json as _j, os as _o
        _p=_o.path.expandvars(r"%LOCALAPPDATA%\Programs\Trae CN\resources\app\product.json")
        return str(_j.load(open(_p,encoding="utf-8")).get("appVersion") or "3.4.32")
    except Exception:
        return "3.4.32"

def account_dir(name: str) -> pathlib.Path:
    return ACCOUNTS / name


def token_file(name: str) -> pathlib.Path:
    return account_dir(name) / "token.json"


def account_device_id(name: str) -> str:
    """每个账号一个稳定的设备号（x-device-id）。

    签到额度是按设备发的；同一台机器多个账号共用一个设备号时，
    第二个账号会返回 9095。给每个账号分配不同的设备号即可各自每天签到。
    第一个账号用真实设备号，其余顺延 +1/+2…
    """
    e = entry(name)
    if e.get("device_id"):
        dev = str(e["device_id"])
        dup = [a for a in load_registry().get("accounts", [])
               if a.get("name") != name and str(a.get("device_id") or "") == dev]
        if not dup:
            return dev
        # 设备号与别的
        # 否则先签的账号会把这个账号判成设备今日已签。
    real = ""
    try:
        dk = json.loads((account_dir(name) / "device_key.json").read_text(encoding="utf-8"))
        real = str(dk.get("deviceId") or "")
    except Exception:
        pass
    if not real:
        return "0"
    # TRAEFIX: 不再顺延+1/+2自造假设备;同机共用真实设备号如实返回
    if e.get("device_id") != real:  # unchanged: no rewrite (refresh-loop fix 2026-12-23)
        update_entry(name, device_id=real)
    return real


def load_registry() -> dict:
    """读注册表。写入方不只是本进程（挂件/静默同步都会写），
    读到半截 JSON 时先重试几次再当空处理 —— 以前“空”会直接

    造成「未绑定账号」硬报错（2026-12-13 18:33）。"""
    for _try in range(4):
        try:
            d = json.loads(REGISTRY.read_text(encoding="utf-8"))
            if isinstance(d, dict) and isinstance(d.get("accounts"), list):
                return d
            return {"version": 1, "active": None, "accounts": []}
        except FileNotFoundError:
            return {"version": 1, "active": None, "accounts": []}
        except Exception:
            time.sleep(0.05)
    return {"version": 1, "active": None, "accounts": []}


def save_registry(doc: dict) -> None:
    """写注册表：**必须先写临时文件再 replace**。

    直接 write_text 是「先清空再写」，同进程/另一进程的读方恰好落在这个
    瞬间就会读到空文件或半截 JSON（2026-12-13 18:33 实测：静默同步在重写
    accounts.json，主链路同一秒 resolve 到「未绑定账号」，整轮请求直接失败）。
    os.replace 在同一文件系统上是原子的，读方永远只能看到完整旧版或完整新版。
    """
    ACCOUNTS.mkdir(parents=True, exist_ok=True)
    tmp = REGISTRY.with_name("accounts.%d.tmp" % time.time_ns())
    try:
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        # Windows 上：有进程正打开 accounts.json 时 replace 会报 PermissionError
        # （拒绝共享删除）。重试几十毫秒通常就能挤进去，比直接覆写安全得多。
        for _try in range(8):
            try:
                tmp.replace(REGISTRY)
                return
            except PermissionError:
                time.sleep(0.02)
            except OSError:
                break
    except Exception:
        pass
    try:
        if tmp.exists():
            tmp.unlink()
    except Exception:
        pass
    # 兜底：原子替换失败（跨盘/占用）再退回直接写，至少数据不丢
    REGISTRY.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")


def account_names() -> list:
    return [a.get("name", "") for a in load_registry().get("accounts", []) if a.get("name")]


def heal_entry(name: str) -> str:
    """账号名在注册表里查不到时，用磁盘快照把它认回来（自愈）。

    背景：静默同步/换号流程（trae_names.bind_or_update）会先按 **user_id**
    建条目，拿到手机号后再改名成 <acct> 这种友好名；`replace_account` 还会
    把快照目录整体挪进 accounts/.replaced/ 再重建。这几秒里注册表根本没有
    「<acct>」这个名字，主链路就会报「未绑定账号」而整轮失败。

    只要 accounts/<name>/ 目录和 token 快照还在，就还能跑：
      1) 注册表里有同 user_id（或以 uid 为名）的条目 → 把名字改回来；
      2) 什么都没有 → 用快照信息补一条最小可用的条目。
    返回可用于后续请求的账号名；真的救不回来返回空串。
    """
    try:
        if not name or not account_dir(name).is_dir():
            return ""
        uid = ""
        for fn in ("cloudide.json", "token.json", "device_identity.json"):
            try:
                d = json.loads((account_dir(name) / fn).read_text(encoding="utf-8"))
            except Exception:
                continue
            uid = (str(d.get("userId") or "")
                   or str((d.get("account") or {}).get("userId") or "")
                   or uid)
            if not uid and isinstance(d.get("user_id"), (str, int)):
                uid = str(d["user_id"])
            if uid:
                break
        reg = load_registry()
        accs = reg.get("accounts") or []
        hit = None
        for a in accs:
            if not isinstance(a, dict):
                continue
            if (uid and str(a.get("user_id") or "") == uid) or \
               (uid and str(a.get("name") or "") == uid):
                hit = a
                break
        if hit is not None:
            if str(hit.get("name") or "") != name:
                hit["name"] = name
                save_registry(reg)
            return name
        # TRAEFIX: 注册表没有=已被删,不许按快照自动加回(183删了又活根因);只认改名不新建
        return ""
        # 注册表里彻底没有这条：按快照补一条
        dev = ""
        try:
            dk = json.loads((account_dir(name) / "device_key.json")
                            .read_text(encoding="utf-8"))
            dev = str(dk.get("deviceId") or "")
        except Exception:
            pass
        accs.append({"name": name, "user_id": uid, "device_id": dev,
                     "bound_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                     "last_run_at": "", "last_result": "", "exp": None,
                     "auto_healed": time.strftime("%Y-%m-%d %H:%M:%S")})
        reg["accounts"] = accs
        if not reg.get("active"):
            reg["active"] = name
        save_registry(reg)
        return name
    except Exception:
        return ""


def resolve(name: str | None = None) -> str:
    """把 None / 'current' / 空 解析成具体账号名。"""
    reg = load_registry()
    names = [a.get("name") for a in reg.get("accounts", [])]
    if name and name not in names:
        # 读到半截文件的极端情况：稍等一下再读一次，仍没有才走自愈
        time.sleep(0.12)
        reg = load_registry()
        names = [a.get("name") for a in reg.get("accounts", [])]
        if name not in names and heal_entry(name):
            names = names + [name]
    if name in (None, "", "current", "client"):
        if reg.get("active") in names:
            return reg["active"]
        if names:
            return names[0]
        raise TraeError("还没有绑定任何账号，先运行：python _internal/trae_signin.py bind <名字>")
    if name not in names:
        raise TraeError("未绑定账号「%s」；已有：%s" % (name, ", ".join(names) or "无"))
    return name


def entry(name: str) -> dict:
    for a in load_registry().get("accounts", []):
        if a.get("name") == name:
            return a
    return {}


def update_entry(name: str, **fields) -> None:
    reg = load_registry(); changed = False
    for a in reg.get("accounts", []):
        if a.get("name") == name:
            if any(a.get(k) != v for k, v in fields.items()):
                a.update(fields); changed = True
            break
    if changed: save_registry(reg)


# ------------------------------------------------------------------ 认证快照
def load_auth(name: str | None = None) -> dict:
    name = resolve(name)
    p = token_file(name)
    if not p.exists():
        raise TraeError("账号「%s」没有认证快照（%s），先签到期或重新 bind" % (name, p))
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        raise TraeError("认证快照损坏：%s" % exc)
    if not (d.get("headers") or {}).get("Authorization"):
        raise TraeError("账号「%s」认证快照里没有 Authorization" % name)
    return d


def save_auth(name: str, headers: dict, extra: dict | None = None) -> dict:
    """保存认证快照：**保证所有必需数据齐全**。

    要点：
      1. 剔除 CORS 预检残留（Access-Control-Request-*、Sec-Fetch-*、
         Origin、x-request-id 等）—— 这些是浏览器预检请求的头，
         对真实请求毫无用处，还会把关键头挤掉。
      2. 设备指纹类头（x-device-id / -cpu / -brand / -type /
         x-os-version / x-machine-id）一律以账号自己的设备身份为准，
         缺的补上。这是签到和 agent 通道的共同依赖，
         缺了就会出现「9004 订单参数异常」「4011 限流」这类怪问题。
      3. 其余有价值的上游头原样保留。
    """
    name = resolve(name)
    d = account_dir(name)
    d.mkdir(parents=True, exist_ok=True)

    # 1) 丢弃无用的预检/传输层头
    DROP_PREFIX = ("access-control-", "sec-fetch-", "sec-ch-")
    DROP_EXACT = {"cookie", "content-length", "host", "connection",
                  "accept-encoding", "content-type", "accept",
                  "origin", "referer", "x-request-id",
                  "x-ttnet-bypass-decompression", "traceparent",
                  "x-flow-traceparent", "x-tt-trace-id",
                  "x-custom-trace-id", "x-request-pin", "x-requested-at",
                  "x-requested-at-ms"}
    keep = {}
    for k, v in (headers or {}).items():
        if v in (None, ""):
            continue
        lk = str(k).lower()
        if lk in DROP_EXACT:
            continue
        if any(lk.startswith(p) for p in DROP_PREFIX):
            continue
        keep[k] = v

    # 2) 设备指纹：以账号自己的设备身份为准，缺什么补什么
    try:
        import trae_device as DEV
        dev = DEV.headers_for(name)
    except Exception:
        dev = {}
    # 设备号以该账号快照为准（registry → device_identity → 抓到的头）
    try:
        own_dev = str(entry(name).get("device_id") or "")
    except Exception:
        own_dev = ""
    if own_dev:
        dev["x-device-id"] = own_dev
    for k, v in dev.items():
        if not v:
            continue
        # 设备类头强制覆盖：抓包偶尔拿到别的账号/别的机器的不全版本
        keep[k] = v
    # 大小写归一：同一个头不能同时存在 x-device-id 和 X-Device-Id
    DEV_KEYS = ("x-device-id", "x-device-brand", "x-device-type",
                "x-device-cpu", "x-os-version", "x-machine-id")
    norm = {}
    dev_part = {}
    for k, v in keep.items():
        lk = str(k).lower()
        if lk in DEV_KEYS:
            dev_part[lk] = v          # 设备类头统一成小写 key
        else:
            norm[k] = v
    norm.update(dev_part)
    keep = norm

    # 3) 必填兜底：即使什么都抓不到，也要有可用的最小集合
    authz = keep.get("Authorization") or keep.get("authorization") or ""
    if authz and "Authorization" not in keep:
        keep["Authorization"] = authz
        keep.pop("authorization", None)
    keep.setdefault("User-Agent", DEFAULT_UA)
    keep.setdefault("X-User-Region", "CN")
    keep.setdefault("x-lgw-req-sdk-type", "3")
    keep.setdefault("x-net-sdk-domain-dispatch", "1")

    exp = (extra or {}).get("exp")
    if not exp:
        exp = jwt_exp(keep.get("Authorization", ""))
    doc = {
        "headers": keep,
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "user_id": (extra or {}).get("user_id", ""),
        "exp": exp,
    }
    token_file(name).write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return doc


def jwt_exp(auth_header: str):
    tok = (auth_header or "").replace("Cloud-IDE-JWT ", "").strip()
    try:
        p = tok.split(".")[1]
        p += "=" * (-len(p) % 4)
        import base64
        return json.loads(base64.urlsafe_b64decode(p)).get("exp")
    except Exception:
        return None


def days_left(name: str) -> float:
    try:
        exp = load_auth(name).get("exp")
        return (float(exp) - time.time()) / 86400.0 if exp else -1.0
    except Exception:
        return -1.0


def token_expired(auth: dict) -> bool:
    exp = auth.get("exp")
    if not exp:
        return False
    try:
        return time.time() > float(exp) - 60
    except Exception:
        return False


# ------------------------------------------------------------------ 客户端
class TraeClient:
    def __init__(self, name: str | None = None, auth: dict | None = None):
        if auth is None:
            self.name = resolve(name)
            auth = load_auth(self.name)
        else:
            self.name = name or ""
        self.auth = auth
        self.h = dict(self.auth.get("headers") or {})
        self.h.setdefault("Content-Type", "application/json")
        self.h.setdefault("User-Agent", DEFAULT_UA)
        self.h.setdefault("X-User-Region", "CN")
        self.h.setdefault("x-lgw-req-sdk-type", "3")
        self.h.setdefault("x-net-sdk-domain-dispatch", "1")
        # 设备号必须用**该账号自己的**：签到是按「设备 + 账号」判定
        # 今天是否已签。缺了这个头，服务端会退回按别的维度判定，
        # 表现为 A 账号签完，B 账号就来 9004 / did_checked_in=true。
        if True:  # 快照头里的设备号也可能与别的账号重复，必须覆盖
            # 必须走 account_device_id 做重复校验，不能直接读注册表，
            # 否则重复设备号会让后签账号被判设备今日已签。
            dev = account_device_id(self.name)
            if dev:
                self.h["x-device-id"] = dev
        if "authorization" not in {k.lower() for k in self.h}:
            raise TraeError("缺少 Authorization")

    def post(self, path: str, body: dict | None = None, timeout: int = 30) -> dict:
        status, text = http_post_json(BASE + path, self.h, body or {}, timeout=timeout)
        try:
            d = json.loads(text)
        except Exception:
            raise TraeError("HTTP %s 非 JSON：%s" % (status, text[:200]))
        if status != 200:
            raise TraeError("HTTP %s：%s" % (status, json.dumps(d, ensure_ascii=False)[:200]))
        code = d.get("code")
        if code in (1001, 1002, 401):
            raise TraeError("认证失效（code=%s），需要续期凭据" % code)
        return d

    # ---- 签到
    def status(self) -> dict:
        d = self.post("/trae/api/v2/ug/checkin_credits/status", {"req_source": 1}, timeout=8)
        if d.get("code") not in (0, None):
            raise TraeError("查签到失败：%s" % d.get("message"))
        return {
            "checked_in": bool(d.get("checked_in")),
            "did_checked_in": bool(d.get("did_checked_in")),
            "enable": bool(d.get("enable")),
            "credits": d.get("credits") or 0,
            "extra_credits": d.get("extra_credits") or 0,
            "message": d.get("message") or "",
        }

    def claim(self) -> dict:
        d = self.post("/trae/api/v2/ug/checkin_credits/claim", {"req_source": 1})
        return {"ok": d.get("code") == 0, "code": d.get("code"),
                "message": d.get("message") or "", "credits": d.get("credits") or 0}

    # ---- 额度 / 活动
    def entitlements(self) -> dict:
        d = self.post("/trae/api/v2/pay/user_current_entitlement_list", {}, timeout=8)
        body = (d.get("data") or d) if isinstance(d, dict) else {}
        packs = body.get("user_entitlement_pack_list") or []
        total = body.get("total_balance")
        if total is None:
            total = sum((p.get("remain_amount") or 0) for p in packs if isinstance(p, dict))
        return {"total_balance": total,
                "is_pay_freshman": body.get("is_pay_freshman"),
                "is_credits_billing": body.get("is_credits_billing"),
                "usage_summary": body.get("usage_summary") or {},
                "packs": packs}

    def activities(self) -> list:
        d = self.post("/trae/api/v2/ug/activity/info", {"version_code": _ide_version(), "req_source": 1})
        body = (d.get("data") or d) if isinstance(d, dict) else {}
        out = []
        for a in body.get("commercial_activities") or []:
            if not isinstance(a, dict):
                continue
            out.append({"id": a.get("activity_id"), "type": a.get("activity_type"),
                        "enabled": a.get("Enabled"), "start_ms": a.get("start_time_ms"),
                        "end_ms": a.get("end_time_ms"), "extra": a.get("work_extra") or {}})
        return out

    def pay_status(self) -> dict:
        d = self.post("/trae/api/v2/pay/ide_user_pay_status", {})
        body = (d.get("data") or d) if isinstance(d, dict) else {}
        return {"can_purchase_pro_oneweek": body.get("can_purchase_pro_oneweek"),
                "is_pay_freshman": body.get("is_pay_freshman")}

    def user_id(self) -> str:
        return self.auth.get("user_id") or ""


def probe(name: str | None = None) -> dict:
    c = TraeClient(name)
    st = c.status()
    return {"user_id": c.user_id(), "checked_in": st["checked_in"],
            "enable": st["enable"], "credits": st["credits"],
            "extra_credits": st["extra_credits"], "expired": token_expired(c.auth)}#
