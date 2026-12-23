# -*- coding: utf-8 -*-
"""TRAE CN 挂件适配：原样复用 apps\\trae 的 Widget，去掉独立窗口/托盘。"""
import os
import subprocess
import sys
import threading

from PyQt5.QtCore import Qt

from hub import manual, paths, theme

ROOT = paths.TRAE
INTERNAL = paths.TRAE_INTERNAL
ACCOUNTS = os.path.join(ROOT, "accounts")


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
    _orig_renew = cls._renew_all_on_start
    _orig_sign = cls._auto_sign_check

    def refresh(self):
        if _MANUAL["on"]:
            _MANUAL["on"] = False
            return _orig_refresh(self)
        if getattr(self, "_hub_offline", False):
            self._hub_offline = False
            try:
                self.status_lbl.setText("离线缓存 · 今日已签到")
            except Exception:
                pass
            return
        # _OFFLINE 是模块级全局标志：以前 create() 赋完就永不复位，
        # 一旦启动跑了缓存秒开，之后 daily 跨日心跳调的刷新/签到全被这里
        # 拦死（睡眠唤醒后不自动做任务就是这个）。改成“用过即清”。
        if _OFFLINE["on"]:
            _OFFLINE["on"] = False
            try:
                self.status_lbl.setText("离线缓存 · 今日已签到")
            except Exception:
                pass
            return
        return _orig_refresh(self)

    def renew(self):
        # 续期是“修复账号掉线”的关键动作，绝不能因为启动时用了缓存
        # 就永久跳过——否则重新登录后挂件还是显示失败，必须重启才行。
        return _orig_renew(self)

    def sign_check(self):
        # 每分钟一次的自动签到检查同样不能被缓存标志永久拦住：
        # 掉线账号重新登录后，靠的就是它自己把状态纠正过来。
        return _orig_sign(self)

    cls.refresh = refresh
    cls._renew_all_on_start = renew
    cls._auto_sign_check = sign_check
    cls._place = lambda self: None          # 不再贴屏幕右上角
    cls._build_tray = lambda self: None     # 托盘由合集统一提供
    cls._quit_app = lambda self: None       # 面板的"退出"不再退掉整个合集
    cls._save_geom = lambda self: None      # 位置尺寸由合集布局管理
    cls.moveEvent = lambda self, e: None
    cls.resizeEvent = lambda self, e: None
    cls.closeEvent = lambda self, e: e.ignore()
    # ★ 开机自启重定向到“签到中心.bat → main.pyw”，而不是拉起独立的
    # TRAE签到.exe / trae_widget.py（2026-12-14 用户反馈这是 bug）。
    cls._startup_bat = staticmethod(paths.hub_startup_bat)
    cls._repair_startup = lambda self: (
        self.sig.autostart.emit(paths.hub_autostart_enabled())
        if getattr(self, "sig", None) else None)

    def _hub_set_autostart(self, on):
        ok = paths.hub_autostart_set(bool(on))
        try:
            self.chk_autostart.blockSignals(True)
            self.chk_autostart.setChecked(paths.hub_autostart_enabled())
            self.chk_autostart.blockSignals(False)
        except Exception:
            pass
        if not ok:
            from PyQt5.QtWidgets import QMessageBox
            QMessageBox.warning(self, "开机自启动", "写启动项失败")

    cls._on_autostart = _hub_set_autostart
    cls._autostart_worker = lambda self, enable: paths.hub_autostart_set(bool(enable))
    cls._hub_patched = True


def create(offline=False):
    ensure_path()
    import trae_widget as TW
    _OFFLINE["on"] = bool(offline)
    _patch(TW.Widget)
    w = TW.Widget()
    w._hub_offline = bool(offline)
    w.setWindowFlags(Qt.Widget)
    # 不再 setFixedWidth：固定宽度会把 min=max 锁死，splitter 横向拖不动、
    # 窗口也缩不下去（2026-12-14 用户反馈“3 个标签横向都锁死”）。
    # 只给一个起始宽度，上下限交给合集 _prep_panel / QSplitter 管理。
    w.setMinimumWidth(380)
    w.setMaximumWidth(16777215)
    w.resize(400, w.height() or 620)
    # 只调布局节奏（边距/间距），不碰任何信号与数据读写
    theme.normalize(w, root_spacing=theme.METRICS["root_spacing"],
                    card_spacing=theme.METRICS["card_spacing"])
    # 手动点「刷新」= 一定联网，不受今日缓存影响
    manual.install(w, lambda: _MANUAL.__setitem__("on", True))
    _watch_credentials(w)
    return w


def _cred_sig():
    """所有账号凭据文件的 (mtime,size) 签名。"""
    out = []
    try:
        for name in sorted(os.listdir(ACCOUNTS)):
            p = os.path.join(ACCOUNTS, name)
            # 只盯账号子目录的凭据 cloudide.json。accounts.json/model_*.json
            # 等根目录文件会被查询链路反复回写(2026-12-23 实测每4秒3次),
            # 把它们算进签名会自触发刷新死循环:刷新->回写->再刷新。
            if not os.path.isdir(p):
                continue
            f = os.path.join(p, "cloudide.json")
            try:
                st = os.stat(f)
                out.append((f, st.st_mtime, st.st_size))
            except OSError:
                pass
    except OSError:
        pass
    return tuple(out)


def _watch_credentials(w):
    """凭据文件一变（重新登录/掉线后恢复）就自动重查。

    2026-12-14 用户反馈：「traecn 有账号掉了 启动客户端 刷新凭证 挂件 还是
    显示失败 还要重新启动挂件才显示正常」。

    根因是挂件只在自己觉得“没签”时才去查，而账号掉线后在界面上就是
    error 行，不会自己再来一次。这里直接盯凭据文件的 mtime：客户端
    重新登录会把 cloudide.json 重写，一写我们就刷新，不用重启挂件。
    """
    from PyQt5.QtCore import QTimer

    state = {"sig": _cred_sig(), "armed": False, "last": 0.0}
    timer = QTimer(w)
    timer.setInterval(4000)

    def _tick():
        try:
            cur = _cred_sig()
            if cur != state["sig"]:
                had = bool(state["sig"])
                state["sig"] = cur
                # 首次运行只记基线，不当成“变化”，避免启动就多跑一次
                if not had:
                    return
                # 冷却30秒:凭据文件被连续重写时最多30秒刷一次,不连环刷
                import time as _t
                if _t.monotonic() - state["last"] < 30:
                    return
                state["last"] = _t.monotonic()
                # 凭据变了 → 强制联网重查（手动标志绕过离线判断）
                _MANUAL["on"] = True
                w._hub_offline = False
                try:
                    w.refresh()
                except Exception:
                    pass
        except Exception:
            pass

    timer.timeout.connect(_tick)
    timer.start()
    w._hub_cred_timer = timer   # 挂住引用，避免被回收


def attach_cache(w):
    try:
        from hub import cache

        def rec(rows):
            try:
                ok = bool(rows) and all(r.get("checked") for r in rows) \
                    and not any(r.get("error") for r in rows)
            except Exception:
                ok = False
            cache.save("trae", rows, ok)

        w.sig.rows.connect(rec)
    except Exception:
        pass


def apply_cached(w, rows):
    try:
        w._hub_offline = True
        w.sig.rows.emit(rows)
        w.status_lbl.setText("离线缓存 · 今日已签到")
    except Exception:
        pass


# ---------------------------------------------------------------- 启动
def boot():
    """后台：清旧挂件 → 挂件钩子 → 保证中转在线。"""
    t = threading.Thread(target=_boot_worker, name="hub-trae-boot", daemon=True)
    t.start()


def _boot_worker():
    ensure_path()
    try:
        import trae_singleton as SG
        SG.kill_old_widgets()
    except Exception:
        pass
    try:
        import trae_hook
        trae_hook.on_widget_start()
    except Exception:
        pass
    # 模型自动更新：model_state.json / 客户端模型信息一变就同步进 Cherry Studio
    try:
        import trae_sync_watch
        trae_sync_watch.start()
    except Exception:
        pass
    _ensure_relay()


def _ensure_relay():
    try:
        import trae_relay_hook as RH
        if RH.alive(1.5):
            return
    except Exception:
        pass
    exe = os.path.join(ROOT, "TRAE签到.exe")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        if os.path.isfile(exe):
            # 用现成 exe 里的中转（依赖齐全，与独立挂件同一份代码）
            subprocess.Popen([exe, "--cli-relay"], cwd=ROOT,
                             creationflags=flags,
                             stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            return
    except Exception:
        pass
    try:
        import trae_relay_hook as RH
        RH.start()
    except Exception:
        pass
