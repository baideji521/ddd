# -*- coding: utf-8 -*-
"""从客户端本地直接提取设备指纹（不联网、不开 CDP）。

为什么要这个：
  agent 通道（create_agent_task）要带一整套设备指纹头，
  上游按它判断"是不是客户端本人在用"。缺了或跨账号复用会被判
  异常流量直接回 4011（典型症状：一个账号能聊、另一个一直失败）。

  之前靠 CDP 抓请求头，有两个坑：
    1. 慢 —— 要拉起客户端、轮询等抓包，实测 130 秒以上，
       挂件上就表现为"一直正在刷新凭据"。
    2. 不全 —— 只抓到发那个探测请求的头，常常没有 x-device-cpu。

  其实这些值客户端自己就写在本地：
    aha/TinyStorage      → device_id_str / install_id_str
    logs/**/completion.log → machine_id / os_version / cpu / device_id

  所以直接读文件即可，毫秒级、稳定、每个账号各取各的。
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

TRAE_HOME = pathlib.Path.home() / "AppData/Roaming/Trae CN"
TINY = TRAE_HOME / "aha/TinyStorage"
LOGS = TRAE_HOME / "logs"


# ---------------------------------------------------------------- 设备号
def aha_device() -> dict:
    """解 aha/TinyStorage 里的设备身份（明文 JSON）。"""
    try:
        doc = json.loads(TINY.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return {}
    data = doc.get("tiny_storage_data") or {}
    raw = data.get("aha.device.device_id")
    if not isinstance(raw, str):
        return {}
    try:
        import trae_crypto as CR
        plain = CR.decrypt_text(raw)
        if not plain:
            return {}
        return json.loads(plain)
    except Exception:
        return {}


# ---------------------------------------------------------------- 日志指纹
_LOG_PATTERNS = {
    "machine_id": re.compile(r"machine_id[\"'\s:=]+([0-9a-fA-F]{32,64})"),
    "os_version": re.compile(r"os_version[\"'\s:=]+([A-Za-z0-9 ._\-]{4,40})"),
    "cpu": re.compile(r"\bcpu[\"'\s:=]+(Intel|AMD|Apple[^\"',]{0,12})"),
    "device_id": re.compile(r"device_id[\"'\s:=]+(\d{10,20})"),
}


def _latest_logs(limit: int = 12) -> list:
    """最近的若干 completion.log（新目录优先）。"""
    try:
        dirs = sorted((d for d in LOGS.iterdir() if d.is_dir()),
                      key=lambda d: d.name, reverse=True)
    except Exception:
        return []
    out = []
    for d in dirs:
        for p in d.rglob("completion.log"):
            if p.is_file():
                out.append(p)
                if len(out) >= limit:
                    return out
    return out


def log_fingerprint() -> dict:
    """从客户端日志里抠 machine_id / os_version / cpu / device_id。"""
    found = {}
    for p in _latest_logs():
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        for k, pat in _LOG_PATTERNS.items():
            if k in found:
                continue
            m = pat.search(txt)
            if m:
                found[k] = m.group(1).strip()
        if len(found) == len(_LOG_PATTERNS):
            break
    return found


# ---------------------------------------------------------------- 汇总
def fingerprint(account: str = "") -> dict:
    """该账号应使用的设备指纹（账号自己优先，环境值兜底）。"""
    out: dict = {}
    # 1) 账号自己的 aha 设备号（bind/刷新时存过）
    dev = ""
    if account:
        try:
            import trae_api as API
            p = API.account_dir(account) / "device_identity.json"
            if p.exists():
                d = json.loads(p.read_text(encoding="utf-8"))
                dev = str(d.get("device_id")
                          or (d.get("aha_device") or {}).get("device_id_str")
                          or "")
                out["install_id"] = str(
                    (d.get("aha_device") or {}).get("install_id_str") or "")
                if d.get("machine_id"):
                    out["machine_id"] = str(d["machine_id"])
                if (d.get("aha_device") or {}).get("uuid"):
                    out["uuid"] = str(d["aha_device"]["uuid"])
        except Exception:
            pass
    # 2) 账号没有就用客户端当前设备号
    if not dev:
        dev = str(aha_device().get("device_id_str") or "")
    if dev:
        out["device_id"] = dev

    # 3) 账号自己的 device_fp 机器码优先；都没有才用环境值兜底
    if account and not out.get("machine_id"):
        try:
            import trae_api as API
            _fp = API.account_dir(account) / "device_fp.json"
            if _fp.exists():
                _d = json.loads(_fp.read_text(encoding="utf-8"))
                if _d.get("machine_id"):
                    out["machine_id"] = str(_d["machine_id"])
                if _d.get("uuid") and not out.get("uuid"):
                    out["uuid"] = str(_d["uuid"])
        except Exception:
            pass
    fp = log_fingerprint()
    for k in ("os_version", "cpu"):
        if fp.get(k):
            out[k] = fp[k]
    if not out.get("machine_id") and fp.get("machine_id"):
        out["machine_id"] = fp["machine_id"]
    if not out.get("device_id") and fp.get("device_id"):
        out["device_id"] = fp["device_id"]
    return out


def headers_for(account: str = "") -> dict:
    """直接生成可用的设备指纹请求头。"""
    fp = fingerprint(account)
    h = {}
    if fp.get("device_id"):
        h["x-device-id"] = fp["device_id"]
    h["x-device-type"] = "windows"
    h["x-device-cpu"] = fp.get("cpu") or "Intel"
    h["x-os-version"] = fp.get("os_version") or "Windows 11 Pro"
    if fp.get("machine_id"):
        h["x-machine-id"] = fp["machine_id"]
    # 设备品牌：客户端发的是主板厂商，读不到就用固定值
    h["x-device-brand"] = _brand()
    return h


_brand_cache: dict = {}


def _brand() -> str:
    if "v" in _brand_cache:
        return _brand_cache["v"]
    val = ""
    try:
        import subprocess
        out = subprocess.run(
            ["wmic", "baseboard", "get", "manufacturer"],
            capture_output=True, text=True, timeout=6,
            encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for line in (out.stdout or "").splitlines():
            s = line.strip()
            if s and s.lower() != "manufacturer":
                val = s
                break
    except Exception:
        val = ""
    if not val:
        # 日志里没存品牌，用抓包见过的默认值
        val = "HUANANZHI"
    _brand_cache["v"] = val
    return val


if __name__ == "__main__":
    acc = sys.argv[1] if len(sys.argv) > 1 else ""
    print("aha_device:", json.dumps(aha_device(), ensure_ascii=False))
    print("log 指纹:", json.dumps(log_fingerprint(), ensure_ascii=False))
    print("账号指纹:", json.dumps(fingerprint(acc), ensure_ascii=False, indent=1))
    print("请求头:")
    for k, v in headers_for(acc).items():
        print("  %-18s %s" % (k, v))
