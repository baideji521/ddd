# -*- coding: utf-8 -*-
"""本地连签统计（T+1 递增）。

TRAE 上游不提供连签天数（status 接口没有，客户端库里也没有），
所以本地自己记：
  - 每天签到成功后，记下「该账号在 YYYY-MM-DD 签过」
  - 连签 = 从今天往前数，连续签到的天数
  - 中间断一天就重新从 1 开始

数据：data/checkin_history.json
  {"<acct>": {"days": ["2026-12-11", "2026-12-12", ...],
              "last": "2026-12-12", "streak": 2}}
"""
from __future__ import annotations

import json
import pathlib
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import trae_api as API   # noqa: E402

PATH = API.ROOT / "data" / "checkin_history.json"
_cache = {"sig": None, "doc": {}}


def _load() -> dict:
    try:
        st = PATH.stat()
        sig = (st.st_mtime, st.st_size)
        if _cache["sig"] != sig:
            _cache["doc"] = json.loads(PATH.read_text(encoding="utf-8") or "{}")
            _cache["sig"] = sig
    except Exception:
        pass
    return _cache["doc"]


def _save(doc: dict) -> None:
    try:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        PATH.write_text(json.dumps(doc, ensure_ascii=False, indent=1),
                        encoding="utf-8")
        st = PATH.stat()
        _cache["sig"] = (st.st_mtime, st.st_size)
        _cache["doc"] = doc
    except Exception:
        pass


def _streak_of(days: list) -> int:
    """从今天往前数连续天数。今天没签就看昨天（T+1 语义）。"""
    got = set(days)
    today = time.localtime()
    # 最多回溯 400 天，避免坏数据死循环
    n = 0
    for back in range(0, 400):
        t = time.localtime(time.time() - back * 86400)
        d = time.strftime("%Y-%m-%d", t)
        if d in got:
            n += 1
        elif back == 0:
            # 今天还没签：不算断，继续看昨天
            continue
        else:
            break
    return n


def mark(name: str, day: str = "", reset: bool = False) -> dict:
    """记录今天签到成功（幂等：同一天只记一次）。

    reset=True 时把该账号的历史清零再记 —— 「刷新凭据」等于把这个号
    重新登记一次，连签从 0 开始（T=0）。
    """
    day = day or time.strftime("%Y-%m-%d")
    doc = _load()
    if reset:
        doc[name] = {"days": [], "last": "", "streak": 0}
    rec = doc.setdefault(name, {"days": [], "last": "", "streak": 0})
    days = rec.setdefault("days", [])
    if day not in days:
        days.append(day)
        days.sort()
        rec["days"] = days[-400:]
    rec["last"] = day
    rec["streak"] = _streak_of(rec["days"])
    _save(doc)
    return {"name": name, "day": day, "streak": rec["streak"],
            "total_days": len(rec["days"])}


def reset(name: str) -> dict:
    """刷新凭据时调用：该账号连签归零，从今天重新开始记。"""
    return mark(name, reset=True)


def streak(name: str) -> int:
    """读该账号当前连签天数（不联网）。"""
    doc = _load()
    rec = doc.get(name) or {}
    days = rec.get("days") or []
    if not days:
        return 0
    return _streak_of(days)


def total(name: str) -> int:
    rec = (_load().get(name) or {})
    return len(rec.get("days") or [])


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "mark":
        who = sys.argv[2] if len(sys.argv) > 2 else ""
        for n in ([who] if who else API.account_names()):
            print(json.dumps(mark(n), ensure_ascii=False))
    else:
        for n in API.account_names():
            print("%-8s 连签 %d 天（累计 %d 天）"
                  % (n, streak(n), total(n)))
