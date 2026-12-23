# -*- coding: utf-8 -*-
"""从客户端数据库提取模型的**全部真实信息**，供 OpenCode 同步。

一份数据解决三件事：
  1. 倍率（含闲时折扣，按当前时间算出生效值）
  2. 上下文长度（context_window_size.max，不是猜的）
  3. 推理档位（reasoning_effort_config.options + default_level）

全部来自 state.vscdb 的 AI.agent.model.model_list_map，
客户端显示什么，我们就同步什么。
"""
from __future__ import annotations

import json
import pathlib
import re
import sqlite3
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import trae_api as API  # noqa: E402

DB_PATH = (pathlib.Path.home() / "AppData/Roaming/Trae CN"
           / "User/globalStorage/state.vscdb")

INTERNAL_PREFIX = ("search_agent", "browser_use", "computer_use", "summary",
                   "refactor", "advisor", "doubao-for-auto", "computer_use")

_cache = {"sig": None, "map": {}}

# 客户端的档位名 → OpenCode 认的档位名
# 客户端：light / high / extra_high
# OpenCode：low / medium / high / xhigh（max 也有）
EFFORT_MAP = {
    "light": "low",
    "medium": "medium",
    "high": "high",
    "extra_high": "xhigh",
    "extra-high": "xhigh",
    "xhigh": "xhigh",
    "low": "low",
    "max": "xhigh",
}


def _open():
    if not DB_PATH.exists():
        raise RuntimeError("找不到客户端数据库：%s" % DB_PATH)
    return sqlite3.connect("file:%s?mode=ro" % DB_PATH.as_posix(), uri=True)


def _pick_key(con, uid: str) -> str:
    cur = con.cursor()
    cur.execute("SELECT key FROM ItemTable "
                "WHERE key LIKE '%AI.agent.model.model_list_map%'")
    keys = [r[0] for r in cur.fetchall()]
    if not keys:
        return ""
    if uid:
        for suffix in ("%s:AI.agent.model.model_list_map" % uid,
                       "%s_AI.agent.model.model_list_map" % uid):
            if suffix in keys:
                return suffix
    # 取最大的一份
    best, size = "", -1
    for k in keys:
        cur.execute("SELECT length(value) FROM ItemTable WHERE key=?", (k,))
        r = cur.fetchone()
        if r and r[0] > size:
            best, size = k, r[0]
    return best


def _out_of(m: dict):
    """输出上限。model_detail_list 里才有 max_tokens（真正的输出上限）；
    prompt_max_tokens 是**输入**上限，不能拿来当输出用。"""
    best = None
    for d in m.get("model_detail_list") or []:
        if not isinstance(d, dict):
            continue
        v = d.get("max_tokens")
        try:
            v = int(v)
        except Exception:
            continue
        if best is None or v > best:
            best = v
    return best


def _ctx_of(m: dict):
    """上下文窗口：取 context_window_size.max 里最内层的数。"""
    cws = m.get("context_window_size") or {}
    val = cws.get("max")
    # max 可能是 [1000000] 这种包一层的
    for _ in range(3):
        if isinstance(val, list):
            val = val[0] if val else None
        elif isinstance(val, dict):
            val = val.get("max") or val.get("default")
        else:
            break
    try:
        return int(val)
    except Exception:
        pass
    try:
        return int(cws.get("default"))
    except Exception:
        return None


def _in_windows(now, windows) -> bool:
    wd = now.tm_wday + 1
    minute = now.tm_hour * 60 + now.tm_min
    for w in windows or []:
        if not isinstance(w, dict):
            continue
        if wd not in (w.get("weekdays") or []):
            continue
        s = int(w.get("start_minute") or 0)
        e = int(w.get("end_minute") or 1440)
        if s <= minute < e:
            return True
    return False


def _rate_of(m: dict, now):
    """(生效倍率, 原价, 是否闲时折扣, 免费)。"""
    feats = m.get("features") or {}
    base = (feats.get("consumption_rate") or {}).get("data", {}).get("rate")
    ad = feats.get("activity_discount") or {}
    data = ad.get("data") or {}
    cur = data.get("current") or {}
    off = data.get("off_peak") or {}
    if cur.get("consumption_rate") is not None:
        base = cur.get("consumption_rate")
    free = bool((feats.get("activity_free") or {}).get("enable"))
    if ad.get("enable") and off and _in_windows(
            now, off.get("time_windows") or []):
        rate = off.get("after_consumption_rate")
        if rate is not None:
            return rate, off.get("before_consumption_rate") or base, True, free
    disc = (feats.get("discount") or {}).get("data") or {}
    if disc.get("consumption_rate") is not None:
        return (disc["consumption_rate"],
                disc.get("original_consumption_rate") or base, True, free)
    return base, base, False, free


def _effort_of(m: dict) -> dict:
    """推理档位：客户端的 light/high/extra_high → OpenCode 的 low/high/xhigh。"""
    cfg = m.get("reasoning_effort_config") or {}
    feats = m.get("features") or {}
    reasoning = bool((feats.get("reasoning") or {}).get("enable"))
    support = bool(cfg.get("support_thinking"))
    opts = cfg.get("options") or []
    levels = []
    for o in opts:
        mapped = EFFORT_MAP.get(str(o).lower())
        if mapped and mapped not in levels:
            levels.append(mapped)
    default = EFFORT_MAP.get(str(cfg.get("default_level") or "").lower(), "")
    return {"reasoning": reasoning, "support_thinking": support,
            "levels": levels, "default": default,
            "raw_options": opts,
            "raw_default": cfg.get("default_level") or ""}


def read(uid: str = "", force: bool = False) -> dict:
    """返回 {模型名: {rate, original, offpeak, free, ctx, out, name, reasoning, levels, default}}"""
    sig = None
    try:
        st = DB_PATH.stat()
        sig = (st.st_mtime, st.st_size, uid)
    except Exception:
        sig = None
    if not force and _cache["map"] and _cache["sig"] == sig and sig is not None:
        return _cache["map"]

    now = time.localtime()
    try:
        con = _open()
        try:
            key = _pick_key(con, uid)
            if not key:
                return _cache["map"] or {}
            cur = con.cursor()
            cur.execute("SELECT value FROM ItemTable WHERE key=?", (key,))
            row = cur.fetchone()
        finally:
            con.close()
    except Exception:
        return _cache["map"] or {}
    if not row:
        return _cache["map"] or {}

    raw = row[0]
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    try:
        doc = json.loads(raw)
    except Exception:
        return _cache["map"] or {}

    out = {}
    order = ["solo_agent", "chat_v3", "builder_v3", "builder",
             "code_reviewer", "refactor"]
    for fn in order:
        for m in doc.get(fn) or []:
            if not isinstance(m, dict):
                continue
            mid = str(m.get("name") or m.get("config_name") or "")
            if not mid or mid in out:
                continue
            if mid.lower().startswith(INTERNAL_PREFIX):
                continue
            rate, orig, offpeak, free = _rate_of(m, now)
            ef = _effort_of(m)
            out[mid] = {
                "id": mid,
                "name": str(m.get("display_name") or mid),
                "rate": rate,
                "original": orig,
                "offpeak": offpeak,
                "free": free,
                "ctx": _ctx_of(m),
                "prompt_max": m.get("prompt_max_tokens"),
                "out": _out_of(m),
                "vision": bool(m.get("multimodal")),
                "reasoning": ef["reasoning"],
                "levels": ef["levels"],
                "default_level": ef["default"],
                "raw_options": ef["raw_options"],
                "raw_default": ef["raw_default"],
            }
    if out:
        _cache["map"] = out
        _cache["sig"] = sig
    return out


def get(mid: str, uid: str = "") -> dict:
    """按 id 找，支持别名（DeepSeek-V4-Pro ↔ DeepSeek-V4-Pro-Official）。"""
    table = read(uid)
    if not table:
        return {}
    if mid in table:
        return table[mid]
    low = str(mid or "").lower().strip()

    def norm(s):
        s = str(s or "").lower()
        s = re.sub(r"[\(（][^)）]*[\)）]", "", s)
        return re.sub(r"[^a-z0-9.]", "", s)

    target = norm(low)
    for k, v in table.items():
        if k.lower() == low:
            return v
    for k, v in table.items():
        if norm(k) == target or norm(v.get("name")) == target:
            return v
    return {}


def snapshot_path() -> pathlib.Path:
    return API.ACCOUNTS / "model_info.json"


def save(uid: str = "") -> dict:
    """把读到的真实信息落盘，OpenCode 同步和挂件都读这一份。"""
    m = read(uid, force=True)
    if not m:
        return {}
    doc = {
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "count": len(m),
        "models": m,
    }
    try:
        snapshot_path().write_text(
            json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass
    return m


if __name__ == "__main__":
    acc = sys.argv[1] if len(sys.argv) > 1 else ""
    uid = ""
    if acc:
        try:
            uid = str(API.entry(acc).get("user_id") or "")
        except Exception:
            uid = ""
    m = save(uid)
    now = time.localtime()
    print("时间 %s（周%d %02d:%02d）  模型 %d 个"
          % (time.strftime("%Y-%m-%d %H:%M", now), now.tm_wday + 1,
             now.tm_hour, now.tm_min, len(m)))
    print()
    print("%-30s %7s %10s %-28s %s" % ("模型", "倍率", "上下文", "推理档位", "默认"))
    for k, v in sorted(m.items(), key=lambda kv: (kv[1]["rate"] or 0)):
        lv = "/".join(v["levels"]) or "-"
        print("%-30s %7s %10s %-28s %s"
              % (k[:29],
                 ("%.2f" % v["rate"]) if v["rate"] is not None else "-",
                 v["ctx"] or "-", lv, v["default_level"] or "-"))
