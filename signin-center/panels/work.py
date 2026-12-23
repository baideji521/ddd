# -*- coding: utf-8 -*-
"""WorkBuddy 挂件适配。

WorkBuddy 的界面是编译后的 widget_qt_orig.bin（Python 3.13 字节码），
入口包装 widget_qt_patched.py 已改成可 import：bootstrap() 负责清场/拉中转，
load_widget_class() 只解包类定义、不启动 main。
"""
import os
import sys
import threading

from PyQt5.QtCore import Qt

from hub import manual, paths, theme

ROOT = paths.WORK
INTERNAL = paths.WORK_INTERNAL

_state = {"ready": False, "Widget": None, "error": ""}


def ensure_path():
    if INTERNAL not in sys.path:
        sys.path.append(INTERNAL)


_OFFLINE = {"on": False}
# 手动点刷新时置位：这一次刷新无条件联网（见 hub/manual.py）
_MANUAL = manual.manual_flag()


def _patch(cls):
    if getattr(cls, "_hub_patched", False):
        return
    _orig_refresh = cls.refresh

    def refresh(self):
        if _MANUAL["on"]:
            _MANUAL["on"] = False
            return _orig_refresh(self)
        # _hub_offline 的真正用途：启动时先用缓存画面秒开，跳过*那一次*
        # 自动刷新。以前它是个永久开关——一旦为 True 就再也不联网，
        # 于是账号凭据刚恢复、用户点刷新也永远不生效，只能重启挂件。
        # 现在只跳过一次，之后恢复正常联网。
        if getattr(self, "_hub_offline", False):
            self._hub_offline = False
            return
        if _OFFLINE["on"]:
            # 模块级全局标志以前永不复位 → daily 跨日心跳的刷新被永久拦死。
            # 改成用过即清（与 _hub_offline 一致）。
            _OFFLINE["on"] = False
            return
        return _orig_refresh(self)

    cls.refresh = refresh
    cls._place = lambda self: None
    cls._build_tray = lambda self: None
    cls._quit_app = lambda self: None
    cls.closeEvent = lambda self, e: e.ignore()
    cls.moveEvent = lambda self, e: None
    cls.resizeEvent = lambda self, e: None
    cls._hub_patched = True


def prepare():
    """后台线程：清场 → 挂件钩子 → 解包 Widget 类 → 打补丁。"""
    threading.Thread(target=_prepare_worker, name="hub-work-boot", daemon=True).start()


def _prepare_worker():
    try:
        ensure_path()
        _install_app_core()
        import widget_qt_patched as WP
        WP.bootstrap()
        W = WP.load_widget_class()
        WP.start_patcher()
        _patch(W)
        _apply_theme(W)
        _state["Widget"] = W
        _state["ready"] = True
    except Exception:
        import traceback
        _state["error"] = traceback.format_exc()
        _state["ready"] = True


def _install_app_core():
    """把 app_core 的 __file__ 伪装成项目根目录，修正 DATA_DIR。

    app_core 未打包时用 dirname(__file__) 当 DATA_DIR，
    源码里 __file__ 在 _internal/，会把账号目录算成 _internal\\accounts（空的）。
    真实账号在 D:\\WorkBuddy签到v18\\accounts，所以这里按"根目录"源码方式加载。
    """
    if "app_core" in sys.modules:
        return
    import marshal
    import types
    path = os.path.join(INTERNAL, "app_core.pyc")
    with open(path, "rb") as f:
        code = marshal.loads(f.read()[16:])   # 跳过 pyc 头
    mod = types.ModuleType("app_core")
    mod.__file__ = os.path.join(ROOT, "app_core.pyc")
    mod.__package__ = ""
    sys.modules["app_core"] = mod
    exec(code, mod.__dict__)


def ready():
    return _state["ready"]


def error():
    return _state["error"]


def _apply_theme(cls):
    """把 WorkBuddy 挂件的样式表换成 hub/theme.py 那一套。

    WorkBuddy 的界面代码是 widget_qt_orig.bin（Python 3.13 字节码），
    它的 QSS 是模块级常量，_build() 运行时才取用。所以这里改的是
    那个模块字典里的 QSS 变量，不动字节码本身：
      1. 先换全局 QSS（保留 '%s' 字体占位，_build 里仍是 QSS % FONT）
      2. 再在实例上覆盖一次，防哪条路径又调回旧样式
    只改外观，不碰信号、线程、数据读写。
    """
    try:
        for fn in ("_build", "refresh", "_set_all_signed", "_sync_sign_button"):
            f = getattr(cls, fn, None)
            g = getattr(f, "__globals__", None)
            if g is not None and isinstance(g.get("QSS"), str):
                g["QSS"] = theme.WIDGET_QSS
                break
    except Exception:
        pass


def create(offline=False):
    W = _state.get("Widget")
    if W is None:
        raise RuntimeError(_state.get("error") or "WorkBuddy 挂件未就绪")
    _OFFLINE["on"] = bool(offline)
    w = W()
    w._hub_offline = bool(offline)
    w.setWindowFlags(Qt.Widget)
    # 不再 setFixedWidth：固定宽度会把 min=max 锁死，splitter 横向拖不动、
    # 窗口也缩不下去（2026-12-14 用户反馈“3 个标签横向都锁死”）。
    w.setMinimumWidth(380)
    w.setMaximumWidth(16777215)
    w.resize(400, w.height() or 620)
    # 样式 + 布局节奏（纯外观）
    try:
        w.setStyleSheet(theme.widget_qss())
    except Exception:
        pass
    theme.normalize(w, root_spacing=theme.METRICS["root_spacing"],
                    card_spacing=theme.METRICS["card_spacing"])
    # 手动点「刷新」= 一定联网，不受今日缓存影响
    manual.install(w, lambda: _MANUAL.__setitem__("on", True))
    return w


def attach_cache(w):
    try:
        from hub import cache

        def rec(rows):
            try:
                ok = bool(rows) and all(r.get("today") for r in rows) \
                    and not any(r.get("error") for r in rows)
            except Exception:
                ok = False
            cache.save("work", rows, ok)

        w.sig.rows.connect(rec)
    except Exception:
        pass


def apply_cached(w, rows):
    try:
        w._hub_offline = True
        w.sig.rows.emit(rows)
        w.status_lbl.setText("离线缓存 · 今日已签到")
        # 关键：回放缓存时把「已全部签到」状态也同步给挂件，
        # 否则卡片全显示「今日已签」，按钮却还停在「立即签到」——
        # 2026-12-14 用户截图反馈的正是这个不一致。
        try:
            done = bool(rows) and all(r.get("today") for r in rows) \
                and not any(r.get("error") for r in rows)
            if done:
                if hasattr(w, "_set_all_signed"):
                    w._set_all_signed(True)
                elif hasattr(w, "_sync_sign_button"):
                    w.all_signed = True
                    w._sync_sign_button()
        except Exception:
            pass
        # 顶部副标题也换成离线提示（卡片里的“加载中”不动）
        from PyQt5.QtWidgets import QLabel
        for lab in w.findChildren(QLabel):
            if lab.objectName() != "subtitle":
                continue
            par = lab.parentWidget()
            if par is not None and type(par).__name__ == "Card":
                continue
            if "加载" in lab.text() or "查询" in lab.text():
                lab.setText("离线缓存 · 今日已签到")
    except Exception:
        pass
