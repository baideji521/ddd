# -*- coding: utf-8 -*-
"""实时倍率：直接扫客户端数据库 state.vscdb。

为什么不联网、不写死：

  1. 写死会过期。DeepSeek-V4.1-Flash 标价 0.12，但客户端界面显示 0.06，
     因为它命中了「闲时折扣」。
  2. 客户端左下角那个倍率，来自 state.vscdb 里
     `AI.agent.model.model_list_map` → `solo_agent[]` →
     `features.activity_discount`，规则（原价/折后价/时间窗）全在里面。
  3. 客户端自己就是按这个时间窗算的，我们照抄即可，不用调接口。

所以：读库 → 按当前本地时间判断是否落在 off_peak 时间窗 → 得出
"现在这一刻真实生效的倍率"，跟客户端显示完全一致。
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

RATES_PATH = HERE.parent / "accounts" / "model_rates.json"
DETAIL_PATH = HERE.parent / "accounts" / "trae_detail_param.json"
DB_PATH = (pathlib.Path.home() / "AppData/Roaming/Trae CN"
           / "User/globalStorage/state.vscdb")

_cfg = {"sig": None, "map": {}}

# 内部/子代理专用模型，不给用户当聊天模型选
INTERNAL_PREFIX = ("search_agent", "browser_use", "computer_use", "summary",
                   "refactor", "advisor", "doubao-for-auto")


# ---------------------------------------------------------------- 时间窗
def _in_windows(now: time.struct_time, windows: list, tz: str = "") -> bool:
    """判断当前时间是否落在闲时折扣窗口内。

    weekdays 用 ISO 编号 1=周一 … 7=周日（Python 的 tm_wday 是 0=周一，
    所以要 +1）。
    start_minute/end_minute 是当天第几分钟，左闭右开。
    """
    wd = now.tm_wday + 1
    minute = now.tm_hour * 60 + now.tm_min
    for w in windows or []:
        if not isinstance(w, dict):
            continue
        days = w.get("weekdays") or []
        if wd not in days:
            continue
        s = int(w.get("start_minute") or 0)
        e = int(w.get("end_minute") or 1440)
        if s <= minute < e:
            return True
    return False


def _discount_rate(feats: dict, now: time.struct_time):
    """从 features 里算出当前生效的倍率，返回 (rate, original, discount_pct)。

    优先级：
      1. activity_discount.off_peak 命中时间窗 → 折后价
      2. activity_discount.current.consumption_rate
      3. features.consumption_rate.data.rate
    """
    ad = feats.get("activity_discount") or {}
    data = ad.get("data") or {}
    cur = data.get("current") or {}
    off = data.get("off_peak") or {}
    base = cur.get("consumption_rate")
    if base is None:
        base = (feats.get("consumption_rate") or {}).get("data", {}).get("rate")
    if ad.get("enable") and off and _in_windows(now, off.get("time_windows") or [],
                                                off.get("time_zone") or ""):
        rate = off.get("after_consumption_rate")
        orig = off.get("before_consumption_rate") or base
        pct = off.get("discount")
        if rate is not None:
            return rate, orig, pct
    # 非闲时
    disc = (feats.get("discount") or {}).get("data") or {}
    if disc.get("consumption_rate") is not None:
        orig = disc.get("original_consumption_rate") or base
        return disc.get("consumption_rate"), orig, None
    pct = cur.get("discount")
    return base, base, pct


def _is_free(feats: dict) -> bool:
    af = feats.get("activity_free") or {}
    if isinstance(af, dict) and af.get("enable"):
        return True
    return False


# ---------------------------------------------------------------- 读库
def _open():
    if not DB_PATH.exists():
        raise RuntimeError("找不到客户端数据库：%s" % DB_PATH)
    return sqlite3.connect("file:%s?mode=ro" % DB_PATH.as_posix(), uri=True)


def _model_list_key(con, uid: str) -> tuple:
    """优先用该账号自己的 map，其次任意账号的，最后用不带前缀的。"""
    cur = con.cursor()
    cands = []
    if uid:
        cands.append("%s:AI.agent.model.model_list_map" % uid)
        cands.append("%s_AI.agent.model.model_list_map" % uid)
    cur.execute("SELECT key FROM ItemTable WHERE key LIKE '%AI.agent.model.model_list_map%'")
    others = [r[0] for r in cur.fetchall()]
    for k in cands:
        if k in others:
            return k, others
    # 退而求其次：取最大的那份（字段最全）
    best, size = "", -1
    for k in others:
        cur.execute("SELECT length(value) FROM ItemTable WHERE key=?", (k,))
        r = cur.fetchone()
        if r and r[0] > size:
            best, size = k, r[0]
    return best, others


def _parse_map(doc: dict, now: time.struct_time) -> dict:
    """从 model_list_map 提倍率；solo_agent 优先，其它 function 兜底。"""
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
            feats = m.get("features") or {}
            rate, orig, pct = _discount_rate(feats, now)
            if rate is None:
                continue
            out[mid] = {
                "rate": rate,
                "original": orig,
                "discount": pct,
                "free": _is_free(feats),
                "name": str(m.get("display_name") or mid),
                "fn": fn,
            }
    return out


def load(uid: str = "", use_cache: bool = True) -> dict:
    """读当前生效倍率表。数据库变了会自动重读。"""
    sig = None
    try:
        st = DB_PATH.stat()
        sig = (st.st_mtime, st.st_size, uid)
    except Exception:
        sig = None
    if use_cache and _cfg["map"] and _cfg["sig"] == sig and sig is not None:
        return _cfg["map"]

    now = time.localtime()
    try:
        con = _open()
        try:
            key, _ = _model_list_key(con, uid)
            if not key:
                return _cfg["map"] or {}
            cur = con.cursor()
            cur.execute("SELECT value FROM ItemTable WHERE key=?", (key,))
            row = cur.fetchone()
        finally:
            con.close()
        if not row:
            return _cfg["map"] or {}
        raw = row[0]
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        doc = json.loads(raw)
        m = _parse_map(doc, now)
        if m:
            _cfg["map"] = m
            _cfg["sig"] = sig
            return m
    except Exception:
        pass
    return _cfg["map"] or {}


def save_cache(m: dict) -> None:
    try:
        RATES_PATH.write_text(json.dumps({
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "count": len(m), "models": m,
        }, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


def refresh(uid: str = "", account: str = "") -> dict:
    """重扫数据库并落盘缓存。"""
    if not uid and account:
        try:
            uid = str(API.entry(account).get("user_id") or "")
        except Exception:
            uid = ""
    m = load(uid, use_cache=False)
    if m:
        save_cache(m)
        return {"ok": True, "count": len(m), "map": m, "source": "vscdb"}
    return {"ok": False, "error": "没从客户端数据库读到倍率",
            "count": len(load(uid)), "map": load(uid)}


def rate_of(mid: str, uid: str = "", default=None):
    row = _lookup(mid, uid)
    if not row:
        return default
    return row.get("rate")


def is_free(mid: str, uid: str = "", default: bool = False) -> bool:
    row = _lookup(mid, uid)
    if not row:
        return default
    return bool(row.get("free"))


def _lookup(mid: str, uid: str = "") -> dict:
    """按 id 精确找，找不到再用显示名做一次模糊匹配。

    数据库里的 key 和我们对外的 id 不一定同名
    （比如库里是 DeepSeek-V4-Pro-Official，对外叫 DeepSeek-V4-Pro），
    所以精确失败后再按 display_name 归一化比对。
    """
    m = load(uid) or {}
    row = m.get(mid)
    if row:
        return row
    low = str(mid or "").lower().strip()
    if not low:
        return {}
    # 1) key 小写相等
    for k, v in m.items():
        if k.lower() == low:
            return v
    # 2) 显示名归一化后相等（去掉空格/连字符/括号后缀）
    def norm(s: str) -> str:
        s = str(s or "").lower()
        s = re.sub(r"[\(（][^)）]*[\)）]", "", s)
        return re.sub(r"[^a-z0-9.]", "", s)
    target = norm(low)
    for k, v in m.items():
        if norm(k) == target or norm(v.get("name") or "") == target:
            return v
    return {}


if __name__ == "__main__":
    acc = sys.argv[1] if len(sys.argv) > 1 else ""
    r = refresh(account=acc)
    print(json.dumps({k: v for k, v in r.items() if k != "map"},
                     ensure_ascii=False, indent=1))
    now = time.localtime()
    print("现在 %s（周%d %02d:%02d）"
          % (time.strftime("%Y-%m-%d %H:%M", now), now.tm_wday + 1,
             now.tm_hour, now.tm_min))
    for k, v in sorted((r.get("map") or {}).items(),
                       key=lambda kv: (kv[1].get("rate") or 0)):
        d = ""
        if v.get("original") and v.get("rate") != v.get("original"):
            d = "  (原价 %.2f)" % v["original"]
        print("  %-28s %.2f%s%s" % (k[:27], v["rate"], d,
                                    "  FREE" if v.get("free") else ""))
