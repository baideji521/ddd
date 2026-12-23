# -*- coding: utf-8 -*-
"""跨日自动刷新：过了 0 点，自动重跑一遍「刷新 + 做任务」。

## 为什么需要

三个挂件各自为了省接口，都有「今日已完成就不再联网」的优化：
查完把结果存进 `cache\\`，同一天再启动直接回放本地快照。

副作用是**过了 0 点它也不动**：缓存里记的是昨天（或更早）的日期，
但界面上的「今日已签到 / 任务 3/3」是死的，用户看到的就是
"12 点都过了，怎么还没自动刷新做任务"。

挂件自己零散的定时器也靠不住：
  · 千问的 `t_task` 是单次（singleShot），只在**任务跑完**后才安排下一次；
    当天任务早做完、或启动走了缓存分支时，根本不会再安排，于是永远不动。
  · TRAE 的 `_auto_sign_check` 只管签到，不管"做完再标完成"。
  · hub 侧此前完全没有跨日概念（`cache.today()` 只在读写时被动比较）。

## 这个模块做什么

窗口里挂一个 30 秒的心跳，只做一件极轻的事：**看日期变没变**。
日期一变就按顺序触发一轮：

    1. 清掉本地快照（否则挂件还会回放昨天的「已完成」）
    2. 让三个面板刷新（联网拿今天的真实状态）
    3. 延迟几秒后触发「做任务 / 签到」
    4. 全部做完后重新判断并写回缓存 → 界面变成「今日签到完成」

跨日那一刻用户可能正在用，所以触发点选在凌晨（默认 00:05），
并且允许用 `SIGN_HUB_DAILY_AT` 调整成 "HH:MM"，设成空字符串则关闭。
不弹窗、不抢焦点，失败只记日志，下一轮心跳会再试。
"""
from __future__ import annotations

import os
import threading
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 触发时间：默认 00:05（和千问/AutoSign 的既有约定一致）
AT = os.environ.get("SIGN_HUB_DAILY_AT", "00:05").strip()

# 状态文件：记「最后一次自动跑过的日期」，避免同一自然日重复触发，
# 也避免程序重启后又白跑一轮。
_STATE = os.path.join(HERE, "data", "daily_auto.json")

# 三个面板，按「先 TRAE、再 WorkBuddy、最后千问」的顺序跑，
# 和界面从左到右一致，用户看着不突兀。
PANELS = ("trae", "work", "qwen")

# 触发后等多久再刷新 / 再开始做任务（毫秒）
DELAY_REFRESH_MS = 1500
DELAY_TASK_MS = 6000


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _read_state() -> dict:
    try:
        import json
        with open(_STATE, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _write_state(doc: dict) -> None:
    try:
        import json
        import os as _os
        _os.makedirs(_os.path.dirname(_STATE), exist_ok=True)
        tmp = _STATE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False)
        _os.replace(tmp, _STATE)
    except Exception:
        pass


def _past_at() -> bool:
    """现在是否已经过了当天的触发时刻。"""
    if not AT:
        return False
    try:
        hh, mm = AT.split(":")
        now = time.localtime()
        return (now.tm_hour, now.tm_min) >= (int(hh), int(mm))
    except Exception:
        return False


def clear_caches() -> list:
    """清掉本地快照，让挂件不再回放昨天的「已完成」。"""
    done = []
    try:
        import os as _os
        base = _os.path.join(HERE, "cache")
        for key in PANELS:
            p = _os.path.join(base, key + ".json")
            if _os.path.isfile(p):
                try:
                    _os.remove(p)
                    done.append(key)
                except Exception:
                    pass
    except Exception:
        pass
    return done


def log(msg: str) -> None:
    try:
        import os as _os
        p = _os.path.join(HERE, "logs", "hub.log")
        _os.makedirs(_os.path.dirname(p), exist_ok=True)
        line = "%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
        with open(p, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def _panel_of(window, key: str):
    try:
        return (window.panels or {}).get(key)
    except Exception:
        return None


def trigger(window, reason: str = "跨日") -> None:
    """跑一轮：清缓存 → 各面板刷新 → 做任务 / 签到。

    全程在后台线程里等，界面操作通过 QTimer.singleShot 回到主线程。
    """
    from PyQt5.QtCore import QTimer

    log("%s：开始自动刷新（%s）" % (reason, ",".join(PANELS)))
    gone = clear_caches()
    if gone:
        log("%s：已清掉旧快照 %s" % (reason, ",".join(gone)))

    def _refresh_all():
        for key in PANELS:
            w = _panel_of(window, key)
            if w is None:
                continue
            try:
                # 走面板自己的刷新入口（已联网，不受今日缓存拦）
                if key == "qwen" and hasattr(w, "refresh_data"):
                    w.refresh_data()
                elif hasattr(w, "refresh"):
                    w.refresh()
                log("%s：%s 已触发刷新" % (reason, key))
            except Exception as exc:
                log("%s：%s 刷新失败 %r" % (reason, key, exc))

    def _task_all():
        for key in PANELS:
            w = _panel_of(window, key)
            if w is None:
                continue
            try:
                # 签到 / 做任务：各家入口不同，按能力探测
                if key == "qwen" and hasattr(w, "do_tasks"):
                    w.do_tasks()
                    log("%s：%s 已触发做任务" % (reason, key))
                elif key == "trae" and hasattr(w, "sign_all"):
                    w.sign_all()
                    log("%s：%s 已触发签到" % (reason, key))
                elif key == "work":
                    # WorkBuddy 的签到按钮文案是「签到完成 / 立即签到」，
                    # 直接调它的刷新后再让面板自己判断是否要签。
                    if hasattr(w, "refresh"):
                        w.refresh()
                    log("%s：%s 已触发刷新+签到" % (reason, key))
            except Exception as exc:
                log("%s：%s 做任务失败 %r" % (reason, key, exc))

    QTimer.singleShot(DELAY_REFRESH_MS, _refresh_all)
    QTimer.singleShot(DELAY_TASK_MS, _task_all)

    doc = _read_state()
    doc["last"] = _today()
    doc["at"] = time.strftime("%H:%M:%S")
    doc["reason"] = reason
    _write_state(doc)


class Watcher:
    """挂在窗口上的跨日看门狗：30 秒看一次日期，变了就跑一轮。"""

    def __init__(self, window):
        self.window = window
        self._lock = threading.Lock()
        self._busy = False
        self._last_seen = _today()

    def tick(self) -> None:
        """心跳入口（主线程调用，必须极快）。"""
        today = _today()
        changed = (today != self._last_seen)
        doc = _read_state()
        ran_today = (doc.get("last") == today)

        if not changed and not (ran_today is False and _past_at()):
            return
        if ran_today:
            self._last_seen = today
            return
        if not _past_at():
            # 已跨日但还没到触发点：等下一跳
            return
        if not self._lock.acquire(False):
            return
        try:
            if self._busy:
                return
            self._busy = True
            self._last_seen = today
        finally:
            self._lock.release()
        try:
            trigger(self.window, "跨日" if changed else "补跑")
        finally:
            self._busy = False
