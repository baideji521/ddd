# -*- coding: utf-8 -*-
"""轮询模型（跨账号遍历 + 每日重置 + 持久记忆）

## 是什么

把「某个模型」在所有账号上串成一条链，按顺序轮流使用，各账号独立计次。

    轮询模型_hy4flash，上限 500 次/账号
    → 6309 用 500 次 → 2483 用 500 → 8310 → 6113 → 0020 → 5779

额度用超（上游拒绝）或达到上限 → 自动换下一个账号；
全部用完 → 今天该模型不可用，**08:00 自动重置**。

## 多模型

可以同时开多个轮询模型，**每个模型各自独立计数、独立轮转**：

    pool_config.json
    {
      "enabled": true,
      "per_account_limit": 500,
      "order": ["6309","2483","8310","6113","0020","5779"],
      "models": ["hy4flash-free", "deepseek-v4.1-flash"]
    }

→ OpenCode 里出现 `轮询模型_hy4flash-free`、`轮询模型_deepseek-v4.1-flash`

## 持久记忆

状态写 `pool_state.json`，按模型分开存：

    {
      "2026-12-12": {
        "hy4flash-free": {"index": 2, "used": 120, "total": 620,
                          "per_account": {...}, "exhausted": [...]},
        ...
      }
    }

挂件/中转/电脑重启都不会丢，绝不清零重来。
只保留最近 2 天的记录，8:00 跨日自动换新 bucket。
"""

from __future__ import annotations

import json
import os
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "pool_config.json")
STATE_PATH = os.path.join(HERE, "pool_state.json")

DAY_START_HOUR = 8          # （已停用）旧的每日重置时刻，仅作迁移参考
PERMANENT_DAY = "pool"      # 业务日常量：不再按天分桶 → 永不自动重置
PREFIXES = ("轮询模型_", "轮询模型:", "pool_", "pool:")

_lock = threading.RLock()

DEFAULT_CONFIG = {
    "enabled": False,
    "per_account_limit": 500,
    "order": [],
    "models": [],
    # 固定遍历：一个账号用到上限/额度超了才换下一个
    "mode": "fill",
    # 排序方式记忆：下次打开/重启沿用
    "sort_key": "bal_asc",
}


# ------------------------------------------------------------ 模型名解析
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
# 2026-12-15 改：不再每天 08:00 重置。biz_day() 固定返回同一个 key，
# 计数与游标长期累积；只有用户点「重置」或点游标才清。
# 保留函数签名是为了兼容旧状态文件（仍是 日期 → 模型 → 计数 三层）。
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
    if not isinstance(cfg.get("order"), list):
        cfg["order"] = []
    if not isinstance(cfg.get("models"), list):
        cfg["models"] = []
    cfg["models"] = [str(m) for m in cfg["models"] if m]
    return cfg


def save_config(cfg: dict) -> None:
    os.makedirs(HERE, exist_ok=True)
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp, CONFIG_PATH)


def effective_order(cfg: dict | None = None,
                    live_accounts: list | None = None) -> list:
    """算出「实际参与的账号顺序」，自适应新增/删除账号。

    规则：
      1. live_accounts（真实账号表）决定「有哪些账号」
      2. cfg["order"] 只决定「已有账号谁先谁后」
      3. 新账号（order 里没有的）自动追加到末尾
      4. 已删除的账号自动剔除

    → 用户新增一个账号，不改任何配置就自动加入轮询。
    """
    cfg = cfg or load_config()
    live = [a for a in (live_accounts or []) if a]
    pref = [a for a in (cfg.get("order") or []) if a]
    live_set = set(live)
    out = [a for a in pref if a in live_set]           # 保留偏好顺序
    for a in live:                                     # 补上新增的
        if a not in out:
            out.append(a)
    return out


# ------------------------------------------------------------ 状态（按模型分桶）
def _load_all() -> dict:
    """读状态文件。只认「日期 → 模型 → 计数」三层新格式。

    旧版本（顶层直接是 used/total）会被识别并丢弃，不污染。
    """
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            doc = json.load(f) or {}
    except (OSError, ValueError):
        return {}
    if not isinstance(doc, dict):
        return {}
    keys = [k for k in doc.keys()]
    bad = [k for k in keys
           if not (isinstance(k, str) and len(k) == 10 and k[4] == "-")
           and k != PERMANENT_DAY]
    if keys and bad and len(bad) == len(keys):
        return {}          # 全是认不出的旧格式，丢掉
    if PERMANENT_DAY not in doc and any(
            isinstance(k, str) and len(k) == 10 and k[4] == "-" for k in keys):
        doc = _migrate_daily(doc) or doc
    return doc


def _migrate_daily(doc: dict) -> dict | None:
    """一次性迁移：旧的「按天分桶」→ 单一长期桶。

    规则（尽量保留你已有的进度）：
      - per_account / total：各日求和（历史用量不再清零）
      - index / last_account：取最近一天的位置（就是「上次停在哪个号」）
      - exhausted / quota_dead：取最近一天（上游限额是事实，不能当没发生）
      - __meta__.day_anchor：取最近一天的锚点
    迁完把旧日桶删掉，避免反复扫描。调用方需已持锁。
    """
    days = sorted(k for k in doc
                  if isinstance(k, str) and len(k) == 10 and k[4] == "-")
    if not days:
        return None
    merged: dict = {}
    anchor: dict = {}
    meta_at = 0
    for d in days:
        bucket = doc.get(d)
        if not isinstance(bucket, dict):
            continue
        for base, st in bucket.items():
            if not isinstance(st, dict):
                continue
            if base == META_KEY:
                a = st.get("day_anchor")
                if isinstance(a, dict):
                    for kk, vv in a.items():
                        if kk != "_at" and vv:
                            anchor[kk] = vv
                meta_at = max(meta_at, int(st.get("_at") or 0))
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
            # 后面的天覆盖前面的：位置/耗尽标记以最新为准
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
    out: dict = {PERMANENT_DAY: merged}
    if anchor or meta_at:
        meta = dict(anchor)
        if meta_at:
            meta["_at"] = meta_at
        out[PERMANENT_DAY][META_KEY] = {"day_anchor": meta}
    try:
        tmp = STATE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
            f.write("\n")
        os.replace(tmp, STATE_PATH)
        try:
            import sys as _sys
            print("[pool] 状态已迁移为长期模式：%d 个旧日桶 → 单桶（%d 个模型）"
                  % (len(days), len(merged)), file=_sys.stderr, flush=True)
        except Exception:
            pass
    except OSError:
        return None
    return out


def _save_all(doc: dict) -> None:
    os.makedirs(HERE, exist_ok=True)
    # 长期模式：不再删旧日桶（只有 PERMANENT_DAY 一个键，本来也不会膨胀）
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp, STATE_PATH)


def _fresh_bucket(order: list) -> dict:
    return {"index": 0, "next_index": 0, "used": 0, "total": 0,
            "per_account": {}, "exhausted": [], "quota_dead": {},
            "rounds": 0, "order": list(order), "last_account": ""}


# ------------------------------------------------------------ 游标 / 轮次
# 语义（用户定义，2026-12-15）：
#   • 不每日重置：计数与游标长期累积，只有点「重置」或点游标才清。
#   • 一个模型一条链：钉死当前号用到上限/额度超 → 换下一个，依次循环。
#   • 走完一整轮（回到起点）且该号也超了 → 停住，不再无限循环消耗。
#   • 手动点游标 = 直接钉到那个号（记为当前位置，重启后仍在）。
def set_cursor(model: str, account: str,
               cfg: dict | None = None, order: list | None = None) -> dict:
    """把某模型的轮询位置钉到指定账号（界面上点游标）。返回新状态。"""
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
        # 手动钉到这个号 = 点名要用它：把它的本地已用次数清零续一轮（否则
        # 已跑到 limit 的号点了也没用，pick 会立即跳过）；quota_dead 是上游
        # 事实不能抹（不过也可以手动再点一次换其他号）。
        pa = st.setdefault("per_account", {})
        pa[acc] = 0
        st["used"] = 0
        ex = set(st.get("exhausted") or [])
        ex.discard(acc)
        st["exhausted"] = sorted(ex)
        st["stopped"] = False          # 解除停住，能继续跑
        st["cursor_set_at"] = int(time.time())
        save_state(model, st)
        return st


def cursor_of(model: str, cfg: dict | None = None,
              order: list | None = None) -> str:
    """当前钉在哪个号（只读，不推进位置）。"""
    with _lock:
        cfg = cfg or load_config()
        order = effective_order(cfg, order)
        st = get_state(model, cfg, order)
        la = str(st.get("last_account") or "")
        if la and la in order:
            return la
        idx = int(st.get("index") or 0)
        return order[idx] if 0 <= idx < len(order) else ""


# ------------------------------------------------------------ 跨日锚点（记住停在哪号）
# 需求：每天关签到中心时轮询到哪个号，下次打开必须还从那个号继续。
# 当日 bucket 只活到次日 08:00，所以把「最后实际使用的账号」单独记在 __meta__
# 的 day_anchor 里（跟着 _save_all 落盘、按天覆盖），新的一天没有 per_account
# 计数冲突，直接按锚点定位起始位置。
META_KEY = "__meta__"


def _anchor_read(doc: dict, day: str) -> dict:
    b = doc.get(day)
    if not isinstance(b, dict):
        return {}
    m = b.get(META_KEY)
    return m if isinstance(m, dict) else {}


def anchor_account(model: str, cfg: dict | None = None) -> str:
    """读某轮询模型「最近一次停在哪个号」（跨业务日有效）。

    过滤：值必须是当前账号表里的真实账号，否则旧 bug 写进去的
    时间戳/脏值会被当账号用。
    """
    with _lock:
        base = pool_model_base(model)
        doc = _load_all()
        valid = set(effective_order(cfg or load_config()))
        for day in sorted((d for d in doc if isinstance(d, str) and len(d) == 10),
                          reverse=True):
            a = ((_anchor_read(doc, day).get("day_anchor") or {}).get(base) or "")
            a = str(a).strip()
            if a and (not valid or a in valid):
                return a
        return ""


def _anchor_write(doc: dict, base: str, account: str) -> None:
    """记录「这个轮询模型现在停在哪个号」。调用方需已持锁。"""
    day = biz_day()
    bucket = doc.get(day)
    if not isinstance(bucket, dict):
        bucket = {}
        doc[day] = bucket
    meta = bucket.get(META_KEY)
    if not isinstance(meta, dict):
        meta = {}
        bucket[META_KEY] = meta
    anchors = meta.get("day_anchor")
    if not isinstance(anchors, dict):
        anchors = {}
    if account and anchors.get(base) != account:
        anchors[base] = account
        anchors["_at"] = int(time.time())
        meta["day_anchor"] = anchors


def _locate(order: list, acc: str, default: int = 0) -> int:
    try:
        return order.index(acc)
    except ValueError:
        return default


def get_state(model: str, cfg: dict | None = None,
              order: list | None = None) -> dict:
    """取某模型的轮询状态（长期累积，不再每日重置）。

    账号表变化（新增/删除）**不会清零计数**：
    - 新增账号：自动追加到链尾，计数从 0 开始
    - 删除账号：从状态里剔除，其余账号计数原样保留

    首次建桶时不回到 order[0]，而是接着上次停下的账号（见 day_anchor）。
    """
    with _lock:
        cfg = cfg or load_config()
        order = effective_order(cfg, order)
        base = pool_model_base(model)
        day = biz_day()
        doc = _load_all()
        bucket_day = doc.get(day)
        if not isinstance(bucket_day, dict):
            bucket_day = {}
            doc[day] = bucket_day
        st = bucket_day.get(base)
        if not isinstance(st, dict) or base == META_KEY:
            st = _fresh_bucket(order)
            # 新的一天：从「昨天关软件时停的那个号」继续，而不是永远回 order[0]
            anc = str(_anchor_read(doc, day).get("day_anchor", {}).get(base) or "") \
                  or anchor_account(model)
            k = _locate(order, anc)
            if anc and k < len(order):
                st["index"] = st["next_index"] = k
                st["last_account"] = anc
            bucket_day[base] = st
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
        st.setdefault("round_start", int(st.get("index") or 0))
        st.setdefault("last_account", "")

        # ── 自适应账号表变化，不清零 ──
        old_order = [a for a in (st.get("order") or []) if a]
        if not order:
            # 读不到账号表（临时异常）→ 什么都不改，避免误清空计数
            return st

        # 上限被调大时，把「已满但实际没到新上限」的账号解封
        limit_now = int(cfg.get("per_account_limit") or 500)
        pa_now = st.get("per_account") or {}
        ex_now = set(st.get("exhausted") or [])
        reopened = [a for a in list(ex_now)
                    if int(pa_now.get(a) or 0) < limit_now]
        if reopened:
            ex_now -= set(reopened)
            st["exhausted"] = sorted(ex_now)
            # 解封不等于跳回队首：先保住「当前正在用的这个号」。
            # （以前这里从 order[0] 扫第一个未满的，会把跑到一半的进度打回去，
            #   比如停在 8310，一解封就弹回 6309。）
            cur_i = int(st.get("index") or 0)
            cur_acc = order[cur_i] if 0 <= cur_i < len(order) else ""
            keep = (cur_acc and cur_acc not in ex_now
                    and int(pa_now.get(cur_acc) or 0) < limit_now)
            if not keep:
                if order and cur_i >= len(order):
                    st["index"] = st["next_index"] = _locate(order, cur_acc)
                elif order:
                    # 当前号真不能用 → 从它背后来第一个可用的，不回头抢队首
                    start = _locate(order, cur_acc or str(st.get("last_account") or ""))
                    for step in range(len(order)):
                        j = (start + step) % len(order)
                        if (order[j] not in ex_now
                                and int(pa_now.get(order[j]) or 0) < limit_now):
                            st["index"] = st["next_index"] = j
                            break
            _save_all(doc)

        if old_order != order:
            pa = st.get("per_account") or {}
            # 只保留仍存在的账号
            st["per_account"] = {a: int(pa.get(a) or 0)
                                 for a in order if a in pa}
            for a in order:
                st["per_account"].setdefault(a, 0)
            # 已删除账号从 exhausted 里剔除
            st["exhausted"] = [a for a in (st.get("exhausted") or [])
                               if a in order]
            # 把 index 重新定位到「当前正在用的那个账号」
            cur = old_order[int(st.get("index") or 0)] \
                if int(st.get("index") or 0) < len(old_order) else ""
            if cur in order:
                st["index"] = st["next_index"] = order.index(cur)
            else:
                st["index"] = min(int(st.get("index") or 0), len(order))
                st["next_index"] = st["index"]
            st["order"] = list(order)
            _save_all(doc)
        elif order and not old_order:
            st["order"] = list(order)
        return st


def save_state(model: str, st: dict) -> None:
    with _lock:
        day = biz_day()
        doc = _load_all()
        if not isinstance(doc.get(day), dict):
            doc[day] = {}
        doc[day][pool_model_base(model)] = st
        st["updated"] = int(time.time())
        # 跟随位置落盘「现在停在哪个号」，供跨日/重开后继续
        try:
            _ord = [a for a in (st.get("order") or []) if a]
            _i = int(st.get("index") or 0)
            _cur = str(st.get("last_account") or "") or \
                   (_ord[_i] if 0 <= _i < len(_ord) else "")
            if _cur:
                _anchor_write(doc, pool_model_base(model), _cur)
                st["last_account"] = _cur
        except Exception:
            pass
        _save_all(doc)


# ------------------------------------------------------------ 轮询
def pick(model: str, cfg: dict | None = None,
         order: list | None = None) -> dict:
    """挑当前该用的账号（针对某个轮询模型）。

    遍历模式：一个账号一直用到达到上限或额度超了，才换下一个。
    走完一整轮（回到本轮起点）且仍然没有可用号 → 停住，不再循环。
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

        # 从当前 index 往后找第一个「未耗尽且未满」的账号
        n = len(order)
        for step in range(n):
            i = (idx + step) % n
            acc = order[i]
            used_n = int(pa.get(acc) or 0)

            # 上游额度真耗尽的账号：重置前不再用
            if qd.get(acc):
                continue

            # 本地次数上限：没到上限就可用（不受过期的 exhausted 标记影响）
            if used_n >= limit:
                ex.add(acc)
                continue
            if acc in ex:
                # 标记为耗尽但实际没到上限（上限被调大过）→ 解封
                ex.discard(acc)
            st["exhausted"] = sorted(ex)
            st["index"] = i
            st["used"] = used_n
            # 遍历：下次还用同一个，直到它满
            st["next_index"] = i
            st["last_account"] = acc
            st["stopped"] = False          # 又能跑了 → 解除停住标记
            save_state(model, st)
            return {"account": acc, "used": used_n,
                    "limit": limit, "exhausted": False, "index": i}

        # 全满：长期模式下不再自动重来，直接停住（除非点游标/重置）
        st["exhausted"] = sorted(ex)
        # 跑完一整轮 → 轮次 +1，但只能加一次：
        # pick() 每个请求都会跑，若不加守卫会疯狂累加。
        # 守卫：之前没标记过「已停住」（stopped），只在第一次停住时加。
        if len(ex) + len(qd) >= len(order) and not st.get("stopped"):
            st["rounds"] = int(st.get("rounds") or 0) + 1
            st["stopped"] = True
        save_state(model, st)
        # 顺带标记「这个模型今天整体用尽」，供 relay 自动切换模型
        try:
            mark_model_exhausted(model, "全部账号达到上限")
        except Exception:
            pass
        return {"account": None, "used": 0, "limit": limit,
                "exhausted": True,
                "reason": "已跑完 %d 轮，全部账号额度/上限已用尽（点游标或重置继续）"
                          % int(st.get("rounds") or 0)}


def record_success(model: str, account: str, cfg: dict | None = None,
                   order: list | None = None) -> dict:
    """记一次成功调用，并把 index 推进到「下一个该用的账号」。"""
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

        # 这一号用满了 → 标记
        if pa[account] >= limit:
            ex.add(account)
            st["exhausted"] = sorted(ex)

        # 找下一个可用位置：从「刚用过的这个」往后找
        try:
            start = order.index(account)
        except ValueError:
            start = int(st.get("index") or 0)
        n = len(order)
        nxt = start
        for step in range(n):
            j = (start + step) % n
            a = order[j]
            if a in qd:                    # 上游额度耗尽
                continue
            if int(pa.get(a) or 0) >= limit:   # 次数满
                ex.add(a)
                continue
            nxt = j
            break
        else:
            # 全都不行：保持原地
            nxt = start

        st["exhausted"] = sorted(ex)
        st["index"] = nxt
        st["next_index"] = nxt
        st["last_account"] = order[nxt] if n and 0 <= nxt < n else account
        st["used"] = int(pa.get(order[nxt]) or 0) if n > 0 else 0

        # 轮次计数统一在 pick() 停住时 +1（带 stopped 守卫），
        # 这里不再单独累加，避免“进一轮就加一次”的多计。
        save_state(model, st)
        return st


def mark_exhausted(model: str, account: str, reason: str = "",
                   cfg: dict | None = None, order: list | None = None) -> dict:
    """上游真正拒绝（额度用尽/429）→ 立刻标记该账号今日不可用并切下一个。

    注意：这是「上游额度」耗尽，与「本地次数上限」是两回事：
    - 本地上限满：exhausted 里的标记（表示达到配置次数）
    - 上游额度尽：记录在 quota_dead，重置前都不再用它
    """
    with _lock:
        cfg = cfg or load_config()
        order = effective_order(cfg, order)
        st = get_state(model, cfg, order)
        ex = set(st.get("exhausted") or [])
        if account:
            ex.add(account)
        st["exhausted"] = sorted(ex)

        # 单独记「上游额度耗尽」，便于区分展示
        qd = st.setdefault("quota_dead", {})
        if account:
            qd[account] = {"reason": str(reason)[:160],
                           "at": int(time.time())}
        st["quota_dead"] = qd

        try:
            idx = order.index(account) + 1
        except ValueError:
            idx = int(st.get("index") or 0) + 1
        st["index"] = idx % len(order) if order else 0
        st["next_index"] = st["index"]
        pa = st.get("per_account") or {}
        st["used"] = int(pa.get(order[idx], 0)) if idx < len(order) else 0
        if order and 0 <= st["index"] < len(order):
            st["last_account"] = order[st["index"]]
        if reason:
            st["last_reason"] = str(reason)[:200]
        save_state(model, st)
        return st


def reset_position(new_order: list, cfg: dict | None = None) -> None:
    """排序后把每个模型的 index 归零（从新顺序的第一个账号开始跑）。

    注意：只重置「轮询位置」，不重置已用次数，也不清空已耗尽的账号。
    这是用户在界面上显式点「应用排序」的动作，意图就是从头跑，
    所以同时把跨日锚点指向新队首，避免明天又静悄悄跳回旧号。
    """
    with _lock:
        day = biz_day()
        doc = _load_all()
        bucket = doc.get(day)
        if not isinstance(bucket, dict):
            return
        changed = False
        for base, st in list(bucket.items()):
            if not isinstance(st, dict):
                continue
            st["index"] = 0
            st["next_index"] = 0
            st["order"] = list(new_order)
            if new_order:
                st["last_account"] = str(new_order[0])
                _anchor_write(doc, base, str(new_order[0]))
            changed = True
        if changed:
            _save_all(doc)


def reindex_after_reorder(new_order: list, cfg: dict | None = None) -> None:
    """排序改变后，把每个模型的 index 重新定位到「原来正在用的账号」。

    例：原顺序 [A,B,C,D]，正在用 C（index=2）。
        新顺序 [D,C,B,A]，C 现在 index=1 → 状态要改成 1。
    这样重启后仍从同一个账号继续，不会乱跳。
    """
    with _lock:
        cfg = cfg or load_config()
        day = biz_day()
        doc = _load_all()
        bucket = doc.get(day)
        if not isinstance(bucket, dict):
            return
        changed = False
        for base, st in list(bucket.items()):
            if not isinstance(st, dict):
                continue
            old_order = [a for a in (st.get("order") or []) if a]
            cur_i = int(st.get("index") or 0)
            cur_acc = old_order[cur_i] if 0 <= cur_i < len(old_order) else ""
            cur_acc = cur_acc or str(st.get("last_account") or "")
            if not cur_acc:
                continue
            try:
                new_i = list(new_order).index(cur_acc)
            except ValueError:
                continue
            if new_i != cur_i or old_order != list(new_order):
                st["index"] = new_i
                st["next_index"] = new_i
                st["used"] = int((st.get("per_account") or {}).get(cur_acc) or 0)
                st["order"] = list(new_order)
                st["last_account"] = cur_acc
                _anchor_write(doc, base, cur_acc)
                changed = True
        if changed:
            _save_all(doc)


def reset(models: list | None = None) -> None:
    """手动重置（界面上点「重置全部」或卡片上的「重置此模型」）。

    - 没传 models：整个桶删掉（所有模型清零、游标回队首）。
    - 传了 models：只删那几个模型的状态（含计数、耗尽、quota_dead、游标）。
    这是长期模式下唯一的清零入口（不再有 08:00 自动重置）。
    """
    with _lock:
        day = biz_day()
        doc = _load_all()
        if not models:
            doc.pop(day, None)
        else:
            b = doc.get(day) or {}
            for m in models:
                base = pool_model_base(m)
                # 直接 pop 掉整份状态：per_account / exhausted / quota_dead /
                # rounds / last_account 全部清掉 → 下次 get_state 重建为全新桶
                b.pop(base, None)
                # 手动重置是显式意图：连同「停在哪个号」的锚点一起清，
                # 否则重置后仍会从旧锚点接着跑，看起来像“没重置”。
                meta = b.get(META_KEY)
                if isinstance(meta, dict):
                    anc = meta.get("day_anchor")
                    if isinstance(anc, dict):
                        anc.pop(base, None)
                    _em = meta.get("exhausted_models")
                    if isinstance(_em, list) and base in _em:
                        _em.remove(base)
            doc[day] = b
        _save_all(doc)


# ------------------------------------------------------------ 模型耗尽标记
def _models_meta(doc: dict | None = None) -> dict:
    """取当日的模型级元数据（记录哪些模型已整体耗尽）。"""
    if doc is None:
        doc = _load_all()
    day = biz_day()
    bucket = doc.get(day)
    if not isinstance(bucket, dict):
        return {}
    return bucket.get("__meta__") or {}


def mark_model_exhausted(model: str, reason: str = "") -> None:
    """记录「这个轮询模型的全部账号今天都用尽了」。

    relay 收到后会自动换下一个可用轮询模型。
    """
    with _lock:
        day = biz_day()
        doc = _load_all()
        bucket = doc.get(day)
        if not isinstance(bucket, dict):
            bucket = {}
            doc[day] = bucket
        meta = bucket.get("__meta__") or {}
        ex = meta.get("exhausted_models") or []
        base = pool_model_base(model)
        if base not in ex:
            ex.append(base)
        meta["exhausted_models"] = ex
        if reason:
            meta["last_reason"] = str(reason)[:200]
        meta["at"] = int(time.time())
        bucket["__meta__"] = meta
        _save_all(doc)


def model_exhausted(model: str) -> bool:
    """这个轮询模型今天是不是已经整体耗尽。"""
    try:
        meta = _models_meta()
        return pool_model_base(model) in (meta.get("exhausted_models") or [])
    except Exception:
        return False


def next_model(cfg: dict | None = None, skip: str = "") -> str:
    """找一个「今天还没耗尽」的轮询模型，用于自动切换。

    按 cfg["models"] 的顺序找，跳过 skip（当前这个）。
    """
    cfg = cfg or load_config()
    models = [str(m) for m in (cfg.get("models") or [])]
    meta = _models_meta()
    ex = set(meta.get("exhausted_models") or [])
    skip_base = pool_model_base(skip) if skip else ""
    for m in models:
        if m == skip_base:
            continue
        if m in ex:
            continue
        return m
    return ""


def model_status(cfg: dict | None = None) -> list:
    """每个轮询模型的整体状态（界面/诊断用）。"""
    cfg = cfg or load_config()
    meta = _models_meta()
    ex = set(meta.get("exhausted_models") or [])
    out = []
    for m in (cfg.get("models") or []):
        out.append({"model": m, "label": display_name(m),
                    "exhausted": m in ex})
    return out


# ------------------------------------------------------------ 概览
def summary(cfg: dict | None = None, order: list | None = None) -> dict:
    """给界面用：每个轮询模型的完整进度。"""
    with _lock:
        cfg = cfg or load_config()
        order = effective_order(cfg, order)
        limit = int(cfg.get("per_account_limit") or 500)
        out = []
        for m in cfg.get("models") or []:
            st = get_state(m, cfg, order)
            ex = set(st.get("exhausted") or [])
            pa = st.get("per_account") or {}
            idx = int(st.get("index") or 0)
            rows = []
            qd = st.get("quota_dead") or {}
            for i, acc in enumerate(order):
                la = str(st.get("last_account") or "")
                rows.append({
                    "account": acc,
                    "used": int(pa.get(acc) or 0),
                    "exhausted": acc in ex,
                    "quota_dead": bool(qd.get(acc)),
                    "quota_reason": (qd.get(acc) or {}).get("reason", ""),
                    "current": (i == idx and acc not in ex and not qd.get(acc)),
                    "cursor": (acc == la) or (not la and i == idx),
                    "round_start": (i == int(st.get("round_start") or 0)),
                })
            out.append({
                "model": m,
                "label": display_name(m),
                "total": int(st.get("total") or 0),
                "limit": limit,
                "rows": rows,
                "rounds": int(st.get("rounds") or 0),
                "cursor": str(st.get("last_account") or "") or (
                    order[idx] if idx < len(order) else ""),
                "all_exhausted": all(r["exhausted"] or r["quota_dead"]
                                     for r in rows) if rows else True,
                "model_exhausted": model_exhausted(m),
            })
        return {
            "enabled": bool(cfg.get("enabled")),
            "limit": limit,
            "order": order,
            "day": biz_day(),
            "auto_reset": False,          # 已取消每日重置
            "seconds_to_reset": seconds_to_reset(),
            "models": out,
        }


def live_accounts() -> list:
    """从 WorkBuddy 账号表读真实账号（命令行/界面/relay 共用）。"""
    try:
        import wb
        return [a for a in wb.account_names() if a]
    except Exception:
        return []


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "show"
    if cmd == "show":
        s = summary(None, live_accounts())
        print("业务日 :", s["day"], "(距 08:00 重置 %d 秒)" % s["seconds_to_reset"])
        print("上限   :", s["limit"], "次/账号")
        print("账号序 :", ", ".join(s["order"]) or "（空）")
        if not s["models"]:
            print("\n（还没有配置轮询模型）")
        for m in s["models"]:
            print("\n【%s】今日 %d 次%s"
                  % (m["label"], m["total"],
                     "  ⚠ 全部耗尽" if m["all_exhausted"] else ""))
            for r in m["rows"]:
                flag = "← 当前" if r["current"] else ("已耗尽" if r["exhausted"] else "")
                print("   %-8s %4d/%-4d %s" % (r["account"], r["used"], m["limit"], flag))
    elif cmd == "reset":
        reset(sys.argv[2:] or None)
        print("已重置")
    else:
        print("用法: python wb_pool.py [show|reset [模型...]]")
