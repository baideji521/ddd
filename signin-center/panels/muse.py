# -*- coding: utf-8 -*-
"""Muse 账号切换挂件适配（合集窗口用）。

Muse 是 Store 打包应用（单实例、固定数据目录），没法像 WorkBuddy 那样多开。
这个面板照千问的「切换账号」思路提供：绑定当前账号 / 逐号切换 / 回读校验。
挂件本身在 apps\\muse\\muse_widget.py，这里只负责导入与外观归一。
"""
import os
import sys

from PyQt5.QtCore import Qt

from hub import paths, theme

ROOT = os.path.join(paths.APPS, "muse")

_state = {"Widget": None, "error": "", "tried": False}


def ensure_path():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    if paths.HERE not in sys.path:
        sys.path.insert(0, paths.HERE)


def _load():
    ensure_path()
    import muse_widget as MW
    return MW


def create(offline=False):
    """建挂件。offline 参数保持与其它面板同签名（Muse 没有离线缓存）。"""
    try:
        MW = _load()
        w = MW.MuseWidget()
    except Exception:
        _state["error"] = __import__("traceback").format_exc()
        raise
    w.setWindowFlags(Qt.Widget)
    w.setMinimumWidth(380)
    w.setMaximumWidth(16777215)
    w.resize(400, w.height() or 620)
    try:
        w.setStyleSheet(theme.widget_qss())
    except Exception:
        pass
    theme.normalize(w, root_spacing=theme.METRICS["root_spacing"],
                    card_spacing=theme.METRICS["card_spacing"])
    return w


def boot():
    """后台预热（读一次状态，不杀客户端）；失败不影响界面。"""
    try:
        _load()
    except Exception:
        pass


def ready():
    return True


def error():
    return _state["error"]


# 合集里的通用入口约定：有些地方会调 attach_cache / apply_cached
def attach_cache(w):
    return None


def apply_cached(w, data=None):
    try:
        w.reload()
    except Exception:
        pass
