# -*- coding: utf-8 -*-
"""TRAE · 轮询模型（跨账号遍历，长期累积）

## 是什么
把某个模型在所有账号上串成一条链，按顺序使用：一个账号钉死用到上限
（per_account_limit）或被上游限额（429/402），才换下一个账号。

## 不换模型、只换账号
选中「轮询模型_xxx」，就只用 xxx 这个模型，在所有账号上遍历。
绝不自动换到别的模型。

## 长期模式（2026-12-15 起）
- **不再每天 08:00 重置**：biz_day() 恒返回 "pool"，计数与游标长期累积。
- 走完一整轮（所有账号都到上限/限额）→ 停住，不自动重来。
- 手动点游标 = 直接钉到那个账号（并清掉它的本地已用次数，立刻能用）。
- 「重置」是唯一的清零入口。

## 状态文件
  data/pool_config.json   排序方式、账号顺序、上限、参与模型
  data/pool_state.json    单一长期桶 "pool" → 每模型一份计数

## 上游额度 vs 本地上限
  - 本地上限：达到 per_account_limit 次 → 换账号；调大上限可解封
  - 上游额度：429/402 → 标记 quota_dead，重置前不再用这个号
"""
from __future__ import annotations

import json
import os
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(os.path.dirname(HERE), "data")
CONFIG_PATH = os.path.join(DATA_DIR, "pool_config.json")
STATE_PATH = os.path.join(DATA_DIR, "pool_state.json")

DAY_START_HOUR = 8          # （已停用）旧的每日重置时刻，仅作迁移参考
PERMANENT_DAY = "pool"      # 业务日常量：不再按天分桶 → 永不自动重置
PREFIXES = ("轮询模型_", "轮询模型:", "pool_", "pool:")
META_KEY = "__meta__"

_lock = threading.RLock()

DEFAULT_CONFIG = {
    "enabled": False,
    "per_account_limit": 500,
    "order": [],
    "models": [],
    "mode": "fill",          # 遍历：用满才换
    "sort_key": "name",
}


# ------------------------------------------------------------ 模型名
def is_pool_model(name: str) -> bool:
    n = (name or "").strip()
    return any(n.startswith(p) for p in PREFIXES)


def pool_model_base(name: str) -> str:
    """轮询模型_hy4flash-free → hy4flash-free"""
    n = (name or "").strip()
    for p in PREFIXES:
        if n.startswith(p):
            return n[len(p):].strip()
    return n


def display_name(base: str) -> str:
    return "轮询模型_" + (base or "")


# ------------------------------------------------------------ 业务日
def biz_day(ts: float | None = None) -> str:
    """恒定返回同一业务日 key：永不自动重置。"""
    return PERMANENT_DAY


def seconds_to_reset(ts: float | None = None) -> int:
    """定时重置已取消，恒返回 -1（界面据此显示「不自动重置」）。"""
    return -1


# ------------------------------------------------------------ 配置
def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            doc = json.load(f) or {}
        for k in DEFAULT_CONFIG:
            if k in doc:
                cfg[k] = doc[k]
    except (OSError, ValueError):
        pass
    cfg["per_account_limit"] = max(1, int(cfg.get("per_account_limit") or 500))
    for k in ("order", "models"):
        if not isinstance(cfg.get(k), list):
            cfg[k] = []
        cfg[k] = [str(x) for x in cfg[k] if x]
    return cfg


def save_config(cfg: dict) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp, CONFIG_PATH)


def live_accounts() -> list:
    """从 TRAE 账号注册表读真实账号名。"""
    try:
        import trae_api as API
        return [a for a in API.account_names() if a]
    except Exception:
        return []


def effective_order(cfg: dict | None = None, live: list | None = None) -> list:
    """真实账号表决定「有哪些账号」；cfg['order'] 只决定先后顺序。

    新增账号自动追加到末尾，已删除账号自动剔除。
    """
    cfg = cfg or load_config()
    live = [a for a in (live if live is not None else live_accounts()) if a]
    pref = [a for a in (cfg.get("order") or []) if a]
    live_set = set(live)
    out = [a for a in pref if a in live_set]
    for a in live:
        if a not in out:
            out.append(a)
    return out


# ------------------------------------------------------------ 状态
def _load_all() -> dict:
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            doc = json.load(f) or {}
    except (OSError, ValueError):
        return {}
    if not isinstance(doc, dict):
        return {}
    keys = list(doc.keys())
    bad = [k for k in keys
           if not (isinstance(k, str) and len(k) == 10 and k[4] == "-")
           and k != PERMANENT_DAY]
    if keys and bad and len(bad) == len(keys):
        return {}
    if PERMANENT_DAY not in doc and any(
            isinstance(k, str) and len(k) == 10 and k[4] == "-" for k in keys):
        doc = _migrate_daily(doc) or doc
    return doc


def _migrate_daily(doc: dict) -> dict | None:
    """一次性迁移：旧的「按天分桶」→ 单一长期桶。调用方需已持锁。"""
    days = sorted(k for k in doc
                  if isinstance(k, str) and len(k) == 10 and k[4] == "-")
    if not days:
        return None
    merged: dict = {}
    for d in days:
        bucket = doc.get(d)
        if not isinstance(bucket, dict):
            continue
        for base, st in bucket.items():
            if not isinstance(st, dict) or base == META_KEY:
                continue
            m = merged.setdefault(base, {
                "index": 0, "next_index": 0, "used": 0, "total": 0,
                "per_account": {}, "exhausted": [], "quota_dead": {},
                "order": [], "last_account": ""})
            pa = st.get("per_account") or {}
            for a, v in pa.items():
                try:
                    m["per_account"][a] = int(m["per_account"].get(a) or 0) + int(v or 0)
                except (TypeError, ValueError):
                    pass
            try:
                m["total"] = int(m["total"] or 0) + int(st.get("total") or 0)
            except (TypeError, ValueError):
                pass
            if st.get("order"):
                m["order"] = list(st["order"])
            if st.get("index") is not None:
                m["index"] = m["next_index"] = int(st.get("index") or 0)
            if st.get("exhausted"):
                m["exhausted"] = list(st["exhausted"])
            qd = st.get("quota_dead") or {}
            if qd:
                m["quota_dead"] = dict(qd)
            la = str(st.get("last_account") or "")
            if la:
                m["last_account"] = la
    out = {PERMANENT_DAY: merged}
    try:
        tmp = STATE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
            f.write("\n")
        os.replace(tmp, STATE_PATH)
    except OSError:
        return None
    return out


def _save_all(doc: dict) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp, STATE_PATH)


def _fresh_bucket(order: list) -> dict:
    return {"index": 0, "next_index": 0, "used": 0, "total": 0,
            "per_account": {}, "exhausted": [], "quota_dead": {},
            "rounds": 0, "order": list(order), "last_account": ""}


def get_state(model: str, cfg: dict | None = None,
              order: list | None = None) -> dict:
    with _lock:
        cfg = cfg or load_config()
        order = effective_order(cfg, order)
        base = pool_model_base(model)
        day = biz_day()
        doc = _load_all()
        bucket = doc.get(day)
        if not isinstance(bucket, dict):
            bucket = {}
            doc[day] = bucket
        st = bucket.get(base)
        if not isinstance(st, dict) or base == META_KEY:
            st = _fresh_bucket(order)
            # 首建桶：沿用上次停下的账号（若 state 里已有 last_account）
            bucket[base] = st
            _save_all(doc)
            return st

        st.setdefault("index", 0)
        st.setdefault("next_index", int(st.get("index") or 0))
        st.setdefault("used", 0)
        st.setdefault("total", 0)
        st.setdefault("per_account", {})
        st.setdefault("exhausted", [])
        st.setdefault("quota_dead", {})
        st.setdefault("rounds", 0)
        st.setdefault("last_account", "")

        old_order = [a for a in (st.get("order") or []) if a]
        if not order:
            return st

        # 上限调大 → 解封「本地次数满」但没到新上限的号（quota_dead 不解封）
        limit_now = int(cfg.get("per_account_limit") or 500)
        pa_now = st.get("per_account") or {}
        ex_now = set(st.get("exhausted") or [])
        reopened = [a for a in list(ex_now) if int(pa_now.get(a) or 0) < limit_now]
        if reopened:
            ex_now -= set(reopened)
            st["exhausted"] = sorted(ex_now)
            # 保住当前号：解封不等于跳回队首
            cur_i = int(st.get("index") or 0)
            cur_acc = order[cur_i] if 0 <= cur_i < len(order) else ""
            keep = (cur_acc and cur_acc not in ex_now
                    and int(pa_now.get(cur_acc) or 0) < limit_now)
            if not keep and order:
                start = _locate(order, cur_acc or str(st.get("last_account") or ""))
                for step in range(len(order)):
                    j = (start + step) % len(order)
                    if (order[j] not in ex_now
                            and int(pa_now.get(order[j]) or 0) < limit_now):
                        st["index"] = st["next_index"] = j
                        break
            _save_all(doc)

        if old_order != order:
            st["per_account"] = {a: int(pa_now.get(a) or 0)
                                 for a in order if a in pa_now}
            for a in order:
                st["per_account"].setdefault(a, 0)
            st["exhausted"] = [a for a in (st.get("exhausted") or []) if a in order]
            qd = st.get("quota_dead") or {}
            st["quota_dead"] = {k: v for k, v in qd.items() if k in order}
            cur = old_order[int(st.get("index") or 0)] \
                if int(st.get("index") or 0) < len(old_order) else ""
            if cur in order:
                st["index"] = st["next_index"] = order.index(cur)
            else:
                st["index"] = st["next_index"] = min(int(st.get("index") or 0),
                                                     len(order) - 1 if order else 0)
            st["order"] = list(order)
            _save_all(doc)
        return st


def _locate(order: list, acc: str, default: int = 0) -> int:
    try:
        return order.index(acc)
    except ValueError:
        return default


def save_state(model: str, st: dict) -> None:
    with _lock:
        day = biz_day()
        doc = _load_all()
        if not isinstance(doc.get(day), dict):
            doc[day] = {}
        doc[day][pool_model_base(model)] = st
        st["updated"] = int(time.time())
        _save_all(doc)


# ------------------------------------------------------------ 游标
def set_cursor(model: str, account: str,
               cfg: dict | None = None, order: list | None = None) -> dict:
    """把某模型的轮询位置钉到指定账号（界面上点「钉这里」）。"""
    with _lock:
        cfg = cfg or load_config()
        order = effective_order(cfg, order)
        st = get_state(model, cfg, order)
        acc = str(account or "").strip()
        if not acc or acc not in order:
            return st
        i = order.index(acc)
        st["index"] = st["next_index"] = i
        st["last_account"] = acc
        pa = st.setdefault("per_account", {})
        pa[acc] = 0
        st["used"] = 0
        ex = set(st.get("exhausted") or [])
        ex.discard(acc)
        st["exhausted"] = sorted(ex)
        st["stopped"] = False
        st["cursor_set_at"] = int(time.time())
        save_state(model, st)
        return st


def cursor_of(model: str, cfg: dict | None = None,
              order: list | None = None) -> str:
    """当前钉在哪个号（只读）。"""
    with _lock:
        cfg = cfg or load_config()
        order = effective_order(cfg, order)
        st = get_state(model, cfg, order)
        la = str(st.get("last_account") or "")
        if la and la in order:
            return la
        idx = int(st.get("index") or 0)
        return order[idx] if 0 <= idx < len(order) else ""


# ------------------------------------------------------------ 轮询
def pick(model: str, cfg: dict | None = None, order: list | None = None) -> dict:
    """挑当前该用的账号（针对某个轮询模型）。

    遍历模式：一个账号一直用到上限或额度超了，才换下一个。
    走完一整轮且全满 → 停住，不再自动重来。
    """
    with _lock:
        cfg = cfg or load_config()
        order = effective_order(cfg, order)
        limit = int(cfg.get("per_account_limit") or 500)
        st = get_state(model, cfg, order)
        if not order:
            return {"account": None, "used": 0, "limit": limit,
                    "exhausted": True, "reason": "无账号"}

        idx = int(st.get("index") or 0)
        pa = st.get("per_account") or {}
        ex = set(st.get("exhausted") or [])
        qd = st.get("quota_dead") or {}
        n = len(order)
        for step in range(n):
            i = (idx + step) % n
            acc = order[i]
            used_n = int(pa.get(acc) or 0)
            if qd.get(acc):              # 上游额度耗尽 → 不再用
                continue
            if used_n >= limit:          # 本地上限满
                ex.add(acc)
                continue
            ex.discard(acc)
            st["exhausted"] = sorted(ex)
            st["index"] = st["next_index"] = i
            st["used"] = used_n
            st["last_account"] = acc
            st["stopped"] = False
            save_state(model, st)
            return {"account": acc, "used": used_n, "limit": limit,
                    "exhausted": False, "index": i}

        st["exhausted"] = sorted(ex)
        if len(ex) + len(qd) >= len(order) and not st.get("stopped"):
            st["rounds"] = int(st.get("rounds") or 0) + 1
            st["stopped"] = True
        save_state(model, st)
        return {"account": None, "used": 0, "limit": limit,
                "exhausted": True,
                "reason": "已跑完 %d 轮，全部账号额度/上限已用尽（点游标或重置继续）"
                          % int(st.get("rounds") or 0)}


def record_success(model: str, account: str, cfg: dict | None = None,
                   order: list | None = None) -> dict:
    """记一次成功调用，index 推进到下一个可用账号。"""
    with _lock:
        cfg = cfg or load_config()
        order = effective_order(cfg, order)
        limit = int(cfg.get("per_account_limit") or 500)
        st = get_state(model, cfg, order)
        pa = st.setdefault("per_account", {})
        pa[account] = int(pa.get(account) or 0) + 1
        st["total"] = int(st.get("total") or 0) + 1

        ex = set(st.get("exhausted") or [])
        qd = st.get("quota_dead") or {}
        if pa[account] >= limit:
            ex.add(account)

        try:
            start = order.index(account)
        except ValueError:
            start = int(st.get("index") or 0)
        n = len(order)
        nxt = start
        for step in range(n):
            j = (start + step) % n
            a = order[j]
            if qd.get(a):
                continue
            if int(pa.get(a) or 0) >= limit:
                ex.add(a)
                continue
            nxt = j
            break
        st["exhausted"] = sorted(ex)
        st["index"] = st["next_index"] = nxt
        st["used"] = int(pa.get(order[nxt]) or 0) if n > 0 else 0
        st["last_account"] = order[nxt] if n and 0 <= nxt < n else account
        save_state(model, st)
        return st


def mark_exhausted(model: str, account: str, reason: str = "",
                   cfg: dict | None = None, order: list | None = None) -> dict:
    """上游 429/402：标记 quota_dead，重置前不再用这个号。"""
    with _lock:
        cfg = cfg or load_config()
        order = effective_order(cfg, order)
        st = get_state(model, cfg, order)
        ex = set(st.get("exhausted") or [])
        if account:
            ex.add(account)
        st["exhausted"] = sorted(ex)
        qd = st.setdefault("quota_dead", {})
        if account:
            qd[account] = {"reason": str(reason)[:160], "at": int(time.time())}
        try:
            idx = order.index(account) + 1
        except ValueError:
            idx = int(st.get("index") or 0) + 1
        st["index"] = st["next_index"] = idx % len(order) if order else 0
        pa = st.get("per_account") or {}
        st["used"] = int(pa.get(order[idx], 0)) if idx < len(order) else 0
        if order and 0 <= st["index"] < len(order):
            st["last_account"] = order[st["index"]]
        if reason:
            st["last_reason"] = str(reason)[:200]
        save_state(model, st)
        return st


def reset(models: list | None = None) -> None:
    """手动重置（长期模式下唯一的清零入口）。"""
    with _lock:
        doc = _load_all()
        if not models:
            doc.pop(PERMANENT_DAY, None)
        else:
            b = doc.get(PERMANENT_DAY) or {}
            for m in models:
                b.pop(pool_model_base(m), None)
            doc[PERMANENT_DAY] = b
        _save_all(doc)


def reset_position(new_order: list) -> None:
    """排序后从新顺序的第一个账号开始（不清次数、不清 quota_dead）。"""
    with _lock:
        doc = _load_all()
        bucket = doc.get(PERMANENT_DAY)
        if not isinstance(bucket, dict):
            return
        for base, st in list(bucket.items()):
            if not isinstance(st, dict):
                continue
            st["index"] = st["next_index"] = 0
            st["order"] = list(new_order)
            st["last_account"] = str(new_order[0]) if new_order else ""
        _save_all(doc)


# ------------------------------------------------------------ 概览
def summary(cfg: dict | None = None, order: list | None = None) -> dict:
    with _lock:
        cfg = cfg or load_config()
        order = effective_order(cfg, order)
        limit = int(cfg.get("per_account_limit") or 500)
        out = []
        for m in cfg.get("models") or []:
            st = get_state(m, cfg, order)
            ex = set(st.get("exhausted") or [])
            qd = st.get("quota_dead") or {}
            pa = st.get("per_account") or {}
            idx = int(st.get("index") or 0)
            rows = []
            la = str(st.get("last_account") or "")
            for i, acc in enumerate(order):
                rows.append({
                    "account": acc,
                    "used": int(pa.get(acc) or 0),
                    "exhausted": acc in ex,
                    "quota_dead": bool(qd.get(acc)),
                    "quota_reason": (qd.get(acc) or {}).get("reason", ""),
                    "current": (i == idx and acc not in ex and not qd.get(acc)),
                    "cursor": (acc == la) or (not la and i == idx),
                })
            out.append({
                "model": m, "label": display_name(m),
                "total": int(st.get("total") or 0),
                "limit": limit, "rows": rows,
                "rounds": int(st.get("rounds") or 0),
                "cursor": str(st.get("last_account") or "") or (
                    order[idx] if idx < len(order) else ""),
                "all_exhausted": all(r["exhausted"] or r["quota_dead"]
                                     for r in rows) if rows else True,
            })
        return {"enabled": bool(cfg.get("enabled")), "limit": limit,
                "order": order, "day": biz_day(),
                "auto_reset": False,
                "seconds_to_reset": seconds_to_reset(), "models": out}


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "show"
    if cmd == "show":
        s = summary()
        print("业务日:", s["day"], "（不自动重置）")
        print("上限  :", s["limit"], "次/账号")
        print("账号序:", ", ".join(s["order"]) or "(空)")
        for m in s["models"]:
            print("\n【%s】累计 %d 次%s"
                  % (m["label"], m["total"],
                     "  ⚠ 全部跑完" if m["all_exhausted"] else ""))
            for r in m["rows"]:
                flag = ("←游标" if r["cursor"] else
                        ("上游限额" if r["quota_dead"] else
                         ("满" if r["exhausted"] else "")))
                print("   %-12s %4d/%-4d %s"
                      % (r["account"], r["used"], m["limit"], flag))
    elif cmd == "reset":
        reset(sys.argv[2:] or None)
        print("已重置")
    else:
        print("用法: python trae_pool.py [show|reset [模型...]]")
