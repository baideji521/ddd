# -*- coding: utf-8 -*-
"""真实用量查询：向 TRAE 商业接口要**包含缓存**的账单数据。

## 为什么必须这么做

SSE 的 `event:token_usage` 里 `cache_read_input_tokens` 恒为 0，
但这**不代表没有缓存命中** —— 实测同一个会话：

    token_usage:     cache_read_input_tokens = 0
    get_session_usage: cache_read_token = 18560 / input_token = 21886  → 84.8%

真相是「有些模型的事件流会省略缓存用量」（TRAE2API 的注释原话），
要查账单接口才有。

## 接口（来自 TRAE2API/trae_client.py:fetch_session_usage）

    POST https://api5-normal.mchost.guru/api/v1/commercial/get_session_usage
    {"session_id": "<history_data.session_id，不是 user_input.id>"}

注意：session_id 必须用 `event:history` 里 `history_data.session_id`。
用 `user_input.id` 会返回全 0 的空记录。
"""
from __future__ import annotations

import json
import pathlib
import sys
import threading
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import trae_api as API   # noqa: E402

HOST = "https://api5-normal.mchost.guru"
PATH = "/api/v1/commercial/get_session_usage"

_CACHE_PATH = API.ROOT / "data" / "session_usage.json"
_lock = threading.Lock()


def _load() -> dict:
    try:
        return json.loads(_CACHE_PATH.read_text(encoding="utf-8") or "{}")
    except Exception:
        return {}


def _save(doc: dict) -> None:
    try:
        _CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        _CACHE_PATH.write_text(json.dumps(doc, ensure_ascii=False, indent=1),
                               encoding="utf-8")
    except Exception:
        pass


def fetch(account: str, session_id: str, timeout: int = 20) -> dict:
    """查一次真实用量（含缓存命中）。失败返回空 dict。"""
    sid = str(session_id or "").strip()
    if not sid:
        return {}
    try:
        tok = (API.load_auth(account).get("headers") or {}).get("Authorization", "")
    except Exception:
        return {}
    tok = tok.replace("Cloud-IDE-JWT ", "").strip()
    if not tok:
        return {}
    try:
        status, text = API.http_post_json(HOST + PATH, {
            "Authorization": "<REDACTED>" + tok,
            "Content-Type": "application/json",
        }, {"session_id": sid}, timeout=timeout)
    except Exception:
        return {}
    if status != 200:
        return {}
    try:
        doc = json.loads(text)
    except Exception:
        return {}
    if doc.get("code") not in (None, 0, "0"):
        return {}
    data = doc.get("data") if isinstance(doc.get("data"), dict) else doc
    grp = (data.get("user_usage_group_by_session")
           or data.get("userUsageGroupBySession") or {})
    if not isinstance(grp, dict) or not grp:
        return {}
    ei = grp.get("extra_info") or grp.get("extraInfo") or {}
    if not isinstance(ei, dict):
        return {}
    out = {
        "session_id": sid,
        "prompt_tokens": int(ei.get("input_token") or 0),
        "completion_tokens": int(ei.get("output_token") or 0),
        "cache_read_tokens": int(ei.get("cache_read_token") or 0),
        "cache_write_tokens": int(ei.get("cache_write_token") or 0),
        "credits": float(grp.get("credits_float") or 0),
        "model": str(grp.get("model_name") or ""),
        "at": time.time(),
    }
    # 落盘，供额度窗口按天汇总
    with _lock:
        doc2 = _load()
        day = time.strftime("%Y-%m-%d")
        acc = doc2.setdefault(day, {}).setdefault(account, {})
        # 这个接口报的是**按会话累计**（同一 session 第二次请求返回的是两轮之和），
        # 不能直接当作「本次请求」的用量。这里用上一次观测值做差，
        # 把增量一并给出，供中转还原 OpenAI 的单次口径。
        prev = acc.get(sid) if isinstance(acc.get(sid), dict) else {}
        for k, dk in (("prompt_tokens", "d_prompt_tokens"),
                      ("completion_tokens", "d_completion_tokens"),
                      ("cache_read_tokens", "d_cache_read_tokens"),
                      ("cache_write_tokens", "d_cache_write_tokens")):
            out[dk] = max(0, int(out.get(k) or 0) - int(prev.get(k) or 0))
        acc[sid] = out
        # 只留最近 500 条会话记录，防止文件无限增长
        if len(acc) > 500:
            for k in sorted(acc, key=lambda x: acc[x].get("at") or 0)[:-500]:
                acc.pop(k, None)
        _save(doc2)
    return out


def day_summary(account: str, day: str = "") -> dict:
    """某账号某天的真实汇总（token + 缓存命中 + 实际扣费）。"""
    day = day or time.strftime("%Y-%m-%d")
    doc = _load()
    acc = (doc.get(day) or {}).get(account) or {}
    pin = pout = phit = pwrite = 0
    credits = 0.0
    models = {}
    for rec in acc.values():
        if not isinstance(rec, dict):
            continue
        tin = int(rec.get("prompt_tokens") or 0)
        tout = int(rec.get("completion_tokens") or 0)
        thit = int(rec.get("cache_read_tokens") or 0)
        tw = int(rec.get("cache_write_tokens") or 0)
        pin += tin
        pout += tout
        phit += thit
        pwrite += tw
        credits += float(rec.get("credits") or 0)
        m = rec.get("model") or "?"
        slot = models.setdefault(m, {"in": 0, "out": 0, "hit": 0,
                                     "credits": 0.0, "calls": 0})
        slot["in"] += tin
        slot["out"] += tout
        slot["hit"] += thit
        slot["credits"] += float(rec.get("credits") or 0)
        slot["calls"] += 1
    return {"day": day, "account": account, "calls": len(acc),
            "in": pin, "out": pout, "hit": phit, "write": pwrite,
            "credits": round(credits, 4), "models": models}


if __name__ == "__main__":
    acc = sys.argv[1] if len(sys.argv) > 1 else "<acct>"
    sid = sys.argv[2] if len(sys.argv) > 2 else ""
    if sid:
        print(json.dumps(fetch(acc, sid), ensure_ascii=False, indent=1))
    else:
        print(json.dumps(day_summary(acc), ensure_ascii=False, indent=1))
