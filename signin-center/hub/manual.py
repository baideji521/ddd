# -*- coding: utf-8 -*-
"""手动刷新 = 一定联网。

背景：三个挂件每天第一次查完会把结果存进 `cache\\`，同一天再启动就直接回放
本地快照、不联网（这是“今日完成就不再联网”的优化）。但副作用是：当天已经
签完/做完之后，用户点「刷新」也会被离线判断拦掉，看起来像按钮坏了。

这里的做法：把面板上所有「刷新」按钮的 `pressed` 信号接到 `on_manual()`，
而三个面板的 refresh 包装器都认一个 `_MANUAL["on"]` 标志——

    手动点刷新 → 标志置位 → 这一次刷新无条件走原方法（联网）
    自动/启动刷新 → 标志未置位 → 维持原来的离线判断（不联网）

`pressed` 比 `clicked` 先发，所以标志一定在挂件自己的刷新处理之前生效。
"""
from PyQt5.QtWidgets import QLabel, QPushButton

# 判为「手动操作按钮」的文字特征：点它们一律联网
_MANUAL_WORDS = ("刷新", "⟳", "重试", "做任务")


def _clear_offline_hint(w):
    """把「离线缓存 · 今日已签到」这类提示换成正在刷新。"""
    try:
        for lab in w.findChildren(QLabel):
            txt = lab.text() or ""
            if "离线缓存" in txt:
                lab.setText("正在刷新…")
    except Exception:
        pass


def install(w, on_manual):
    """把挂件里的刷新 / 做任务按钮都标成“手动操作”。

    返回接上的按钮数量，便于自检时确认真的找到了按钮。
    """
    def _press():
        _clear_offline_hint(w)
        try:
            on_manual()
        except Exception:
            pass

    n = 0
    try:
        for b in w.findChildren(QPushButton):
            txt = (b.text() or "").strip()
            if not txt:
                continue
            if any(word in txt for word in _MANUAL_WORDS):
                b.pressed.connect(_press)
                n += 1
    except Exception:
        pass
    return n


def manual_flag():
    """给面板用的标志容器，语义见模块开头的说明。"""
    return {"on": False}