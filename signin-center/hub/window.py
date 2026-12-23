# -*- coding: utf-8 -*-
"""签到中心 · 合集窗口。

顶部四个 Tab：
  全部  —— 三列等宽等高；列宽可以用鼠标拖动分割线调整
  TRAE / Work / 千问 —— 单列，占满窗口

窗口本身可以拖边缘放大缩小。三个挂件仍是各自项目里原来的 Widget，
功能完全独立。
"""
import os
import subprocess
import webbrowser
import sys
import time

from PyQt5.QtCore import QEvent, Qt, QTimer, pyqtSlot
from PyQt5.QtGui import QColor, QFont, QIcon, QPainter, QPixmap, QBrush
from PyQt5.QtWidgets import (QApplication, QButtonGroup, QFrame, QHBoxLayout,
                             QLabel, QMenu, QPushButton, QSizePolicy,
                             QSplitter, QSystemTrayIcon, QVBoxLayout, QWidget)

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (HERE,):
    if _p not in sys.path:
        sys.path.insert(0, _p)
_shim = os.path.join(HERE, "_shim")
if _shim not in sys.path:
    sys.path.insert(0, _shim)

from panels import qwen as qwen_panel   # noqa: E402
from panels import trae as trae_panel   # noqa: E402
from panels import work as work_panel   # noqa: E402
from panels import muse as muse_panel   # noqa: E402
from hub import cache                   # noqa: E402
from hub import geom                    # noqa: E402
from hub import paths                   # noqa: E402
from hub import theme                   # noqa: E402

ACCENT = "#2f6fed"       # 与三个挂件的主色一致（原来是 #1668dc）
TITLE_FG = theme.T["ink"]        # 标题墨色：取自 hub/theme.py
BG = theme.T["canvas"]           # 窗口底色：与挂件 #root 同一族，交界处不再有色差
CARD_LINE = theme.T["line"]
COL_W = 400          # 初始列宽（与挂件原本的设计宽度一致）
COL_MIN = 220        # 拖动时最小列宽：2026-12-14 用户要能拉小（原 380 卡死）
RADIUS = theme.T["r_md"]         # 外框统一圆角（与卡片同级）
TABS = [("全部", "all"), ("TRAE", "trae"), ("Work", "work"), ("千问", "qwen"), ("Muse", "muse")]


_ROUNDED = {"done": False}


def apply_round_corners(win):
    """Win11 原生圆角。

    用 DWM 的 DWMWA_WINDOW_CORNER_PREFERENCE，不需要改成无边框窗口，
    所以拖动/边缘缩放/贴边吸附/双击最大化全部照常。
    Win10 或系统关了圆角时调用无效，但不会报错。
    """
    if os.name != "nt" or _ROUNDED["done"]:
        return
    try:
        import ctypes
        hwnd = int(win.winId())
        if not hwnd:
            return
        dwm = ctypes.WinDLL("dwmapi")
        val = ctypes.c_int(2)                 # DWMWCP_ROUND（3 = ROUNDSMALL）
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), ctypes.c_uint(33),
                                  ctypes.byref(val), ctypes.sizeof(val))
        _ROUNDED["done"] = True
    except Exception:
        pass


def make_icon(size=64):
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QBrush(QColor(ACCENT)))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(2, 2, size - 4, size - 4, size * 0.24, size * 0.24)
    p.setPen(QColor("white"))
    f = QFont("Microsoft YaHei UI")
    f.setPixelSize(int(size * 0.56))
    f.setBold(True)
    p.setFont(f)
    p.drawText(pm.rect(), Qt.AlignCenter, "签")
    p.end()
    return QIcon(pm)


class Placeholder(QFrame):
    """WorkBuddy 启动较慢（要先清场），先占位。"""

    def __init__(self, text):
        super().__init__()
        self.setMinimumWidth(COL_MIN)
        self.setMinimumHeight(150)
        self.setObjectName("placeholder")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 18, 18, 18)
        self.lab = QLabel(text)
        self.lab.setObjectName("placeholder_text")
        self.lab.setWordWrap(True)
        self.lab.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.lab)

    def set_text(self, t):
        self.lab.setText(t)


class HubWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("签到中心")
        self.setWindowIcon(make_icon())
        self.setObjectName("hub")
        self.setMinimumSize(300, 200)
        # 样式全部来自 hub/theme.py 的 HUB_QSS（设计令牌单一来源），
        # 这里只负责挂上，不再内联写颜色。
        self.setStyleSheet(theme.HUB_QSS)

        self.panels = {}
        self.slot_index = {"trae": 0, "work": 1, "qwen": 2, "muse": 3}
        self._tray = None
        self._tray_tip_shown = False

        # 窗口记忆：每个 Tab 各自一份位置/尺寸
        self._geo = geom.load()
        # 一次性迁移：以前 TRAE/Work/千问 各记各的尺寸，现在合并为共享的
        # "single"（优先取上次停留的那个标签的记忆），避免升级后丢手动调好的尺寸。
        try:
            _gmap = self._geo.get("geo") or {}
            if "single" not in _gmap:
                _last = self._geo.get("last")
                _pick = None
                for _k in ([_last] + ["trae", "work", "qwen", "muse"]):
                    if _k in ("trae", "work", "qwen", "muse") and _gmap.get(_k):
                        _pick = _gmap[_k]
                        break
                if _pick:
                    _gmap["single"] = _pick
                    geom.save(self._geo)
        except Exception:
            pass
        self._frozen = set(self._geo.get("geo", {}).keys())
        self._cols = list(self._geo.get("cols") or [])   # 上次拖好的三列宽度
        self._geom_key = None
        self._fit_at = 0.0
        self._user_sized_at = 0.0     # 上次真人拖动尺寸的时间（冷却用）
        self._geom_busy = 0
        self._geom_ready = False
        self._geom_timer = QTimer(self)
        self._geom_timer.setSingleShot(True)
        self._geom_timer.timeout.connect(self._store_geo_now)

        self._build()
        self._tray_build()
        # 先让窗口画出来再建三个面板，避免刚打开那一刻白屏假死
        QTimer.singleShot(120, self._startup)
        self._fit_timer = QTimer(self)
        self._fit_timer.timeout.connect(self._sync)
        self._fit_timer.start(900)
        self._relay_timer = QTimer(self)
        self._relay_timer.timeout.connect(qwen_panel.ensure_alive)
        self._relay_timer.start(5000)
        # 中转保活挂在本挂件心跳名下（_relay_heartbeat），不用独立看门狗

        # 内置 inbox 执行器：绿灯亮时直接执行 shell/file/program 写 outbox，
        # 不经过本地 AI 轮询；type=ai 的任务留给 AI，执行器跳过。
        from hub import relay_exec
        self._relay_exec = relay_exec
        self._relay_busy = False
        self._relay_checking = False
        self._hb_busy = False
        self._relay_tick = QTimer(self)
        self._relay_tick.timeout.connect(self._relay_poll)
        self._relay_tick.start(250)
        self._relay_last_receipt = None
        self._hb_tick = QTimer(self)
        self._hb_tick.timeout.connect(self._relay_heartbeat)
        self._hb_tick.start(10000)

        # 跨日自动刷新：过了 0 点自动重跑「刷新 + 做任务」，
        # 不再出现「12 点都过了却没自动更新」的假象。
        try:
            from hub import daily as _daily
            self._daily = _daily.Watcher(self)
            self._daily_timer = QTimer(self)
            self._daily_timer.timeout.connect(self._daily.tick)
            self._daily_timer.start(30000)
            # 启动后先检查一次：如果今天已经过了触发点且没跑过，马上补跑
            QTimer.singleShot(8000, self._daily.tick)
        except Exception:
            self._daily = None

    # ------------------------------------------------------------ UI
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 14)
        root.setSpacing(10)

        # 标题与 Tab 同一行：不再用 21pt 大标题占掉一整条高度
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(14)

        self.title = QLabel("签到中心")
        self.title.setObjectName("hub_title")
        head.addWidget(self.title)

        # MCP 绿灯指示：实时反映签到中心 relay 的 /healthz 状态
        self.green_dot = QLabel("●")
        self.green_dot.setObjectName("green_dot")
        self.green_dot.setToolTip("MCP relay 绿灯状态")
        self.green_dot.setFixedWidth(16)
        self.green_dot.setStyleSheet("color:#9aa0a6;")
        head.addWidget(self.green_dot)

        bar = QFrame()
        bar.setObjectName("tabbar")
        self.tabbar = bar
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(3, 3, 3, 3)
        bl.setSpacing(3)
        self.btn_group = QButtonGroup(self)
        self.btn_group.setExclusive(True)
        self.buttons = []
        for i, (text, _key) in enumerate(TABS):
            b = QPushButton(text)
            b.setObjectName("tab")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(30)
            b.setMinimumWidth(64)
            b.clicked.connect(lambda _=False, i=i: self.select(i))
            self.btn_group.addButton(b, i)
            bl.addWidget(b)
            self.buttons.append(b)
        bl.addStretch(1)        # 按钮靠左，右侧留白（白条仍铺满整行）
        head.addWidget(bar, 0)  # 分段控件按内容宽，不再整行铺满
        root.addLayout(head)

        # 三列放在 QSplitter 里：默认等宽等高，分割线可以手动拖
        self.split = QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(12)
        self.split.setOpaqueResize(True)
        self.split.splitterMoved.connect(self._on_split_moved)
        root.addWidget(self.split, 1)

        # 列宽改动防抖保存（拖一下只会写一次）
        self._cols_timer = QTimer(self)
        self._cols_timer.setSingleShot(True)
        self._cols_timer.timeout.connect(self._save_cols)

        self.park = QWidget(self)
        self.park_lay = QVBoxLayout(self.park)
        self.park_lay.setContentsMargins(0, 0, 0, 0)
        self.park.hide()

        self.select(0, fit=False)

    def _col_sizes(self, n):
        """三列宽度：优先用上次拖好的，数量对不上就用默认等宽。"""
        if len(self._cols) == n:
            return [max(COL_MIN, int(x)) for x in self._cols]
        return [COL_W] * n

    def _on_split_moved(self, _pos, _index):
        """用户拖了列宽：先记到内存，停手 400ms 后再写盘。"""
        try:
            self._cols = [int(x) for x in self.split.sizes()]
        except Exception:
            return
        self._cols_timer.start(400)

    def _save_cols(self):
        try:
            sizes = [int(x) for x in self.split.sizes()]
        except Exception:
            return
        if len(sizes) < 2 or any(s <= 0 for s in sizes):
            return
        if self._cols == sizes and self._geo.get("cols") == sizes:
            return
        self._cols = sizes
        self._geo["cols"] = sizes
        geom.save(self._geo)

    def _tray_build(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self._tray = QSystemTrayIcon(make_icon(32), self)
        self._tray.setToolTip("签到中心")
        m = QMenu()
        m.addAction("显示签到中心").triggered.connect(self._show_from_tray)
        self._top_act = m.addAction("窗口置顶")
        self._top_act.setCheckable(True)
        self._top_act.setChecked(False)
        self._top_act.toggled.connect(self._set_on_top)
        self._auto_act = m.addAction("开机自启")
        self._auto_act.setCheckable(True)
        self._auto_act.setChecked(os.path.isfile(self._autostart_path()))
        self._auto_act.toggled.connect(self._toggle_autostart)
        m.addAction("后台编号智能体配置").triggered.connect(lambda: webbrowser.open("http://127.0.0.1:8488/"))
        m.addSeparator()
        m.addAction("退出").triggered.connect(self._quit)
        self._tray.setContextMenu(m)
        self._tray.activated.connect(
            lambda r: self._show_from_tray()
            if r in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick) else None)
        self._tray.show()

    def _set_on_top(self, on):
        self.setWindowFlag(Qt.WindowStaysOnTopHint, bool(on))
        self.show()

    @staticmethod
    def _autostart_path():
        return os.path.join(os.environ.get("APPDATA", ""),
                            r"Microsoft\Windows\Start Menu\Programs\Startup",
                            "签到中心.bat")

    def _toggle_autostart(self, on):
        target = self._autostart_path()
        try:
            if on:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                pyw = paths.pythonw()
                with open(target, "w", encoding="gbk") as f:
                    f.write('@echo off\r\nstart "" "%s" "%s"\r\n'
                            % (pyw, os.path.join(HERE, "main.pyw")))
            elif os.path.isfile(target):
                os.remove(target)
        except OSError:
            pass

    # ------------------------------------------------------------ 内置 inbox 执行器
    def _relay_poll(self):
        """绿灯检查 + 后台执行 inbox 任务，不能阻塞 GUI 线程。

        green_light() 是同步 HTTP（超时 3 秒），以前直接在 GUI 线程每秒跑，
        中转刚启动/忙的时候界面就一卡一卡。改到后台线程查，结果回 GUI 更新。
        """
        ex = getattr(self, "_relay_exec", None)
        if ex is None or getattr(self, "_relay_checking", False):
            return
        self._relay_checking = True

        def _check():
            import time as _time
            _now = _time.time()
            _cache = getattr(self, "_green_cache", None)
            if _cache and _now - _cache[0] < 2.0:
                green, detail = _cache[1], _cache[2]
            else:
                try:
                    green, detail = ex.green_light()
                except Exception:
                    green, detail = False, ""
                self._green_cache = (_now, green, detail)
            pending = False
            if green:
                try:
                    d = os.path.join(ex.RELAY_ROOT, "inbox")
                    pending = any(f.lower().endswith(".json")
                                  for f in os.listdir(d))
                except Exception:
                    pending = False
            self._relay_check_result = (green, detail, pending)
            from PyQt5.QtCore import QMetaObject
            QMetaObject.invokeMethod(self, "_relay_poll_done",
                                     Qt.QueuedConnection)

        import threading
        threading.Thread(target=_check, daemon=True).start()

    @pyqtSlot()
    def _relay_poll_done(self):
        self._relay_checking = False
        ex = getattr(self, "_relay_exec", None)
        green, detail, pending = getattr(
            self, "_relay_check_result", (False, "", False))
        self.green_dot.setStyleSheet(
            "color:#2e7d32;" if green else "color:#c62828;")
        self.green_dot.setToolTip(
            "MCP relay 绿灯：%s" % ("就绪" if green else "离线 " + detail))
        if ex is None or not green or not pending:
            return
        if getattr(self, "_relay_busy", False):
            return
        # 有任意待处理任务就启动 worker：shell/file/program 直执，ai 分流到助手队列。
        self._relay_busy = True

        def _work():
            try:
                out = ex.process_once(max_tasks=20, green=True)
                if out and out.get("processed"):
                    self._relay_last_receipt = out["processed"][-1].get("relayAt")
            except Exception:
                pass
            finally:
                # 回到 GUI 线程清标志，避免与轮询竞争
                from PyQt5.QtCore import QMetaObject
                QMetaObject.invokeMethod(self, "_relay_done", Qt.QueuedConnection)

        import threading
        threading.Thread(target=_work, daemon=True).start()

    @pyqtSlot()
    def _relay_done(self):
        self._relay_busy = False

    def _relay_heartbeat(self):
        """心跳也放后台：ensure_muse 查绿灯（3 秒超时）+ write_heartbeat
        里同步跑 node 回收任务（最长 30 秒），以前每 10 秒在 GUI 线程跑，
        是界面周期性卡顿的主因之一。"""
        ex = getattr(self, "_relay_exec", None)
        if ex is None or getattr(self, "_hb_busy", False):
            return
        self._hb_busy = True

        def _beat():
            try:
                ex.ensure_relay_services()
            except Exception:
                pass
            try:
                green, started = ex.ensure_muse()
                ex.write_heartbeat(
                    green=green, last_receipt=self._relay_last_receipt,
                    muse_started=bool(started))
            except Exception:
                pass
            finally:
                from PyQt5.QtCore import QMetaObject
                QMetaObject.invokeMethod(self, "_relay_heartbeat_done",
                                         Qt.QueuedConnection)

        import threading
        threading.Thread(target=_beat, daemon=True).start()

    @pyqtSlot()
    def _relay_heartbeat_done(self):
        self._hb_busy = False

    # ------------------------------------------------------------ 启动
    def _startup(self):
        # 不用独立看门狗：中转保活挂在本挂件心跳名下，启动先跑一轮。
        try:
            qf = os.path.join(HERE, "data", "intent_quit.json")
            if os.path.isfile(qf):
                os.remove(qf)
        except Exception:
            pass
        self._relay_heartbeat()
        self.select(0, fit=False)

        for key, mod in (("trae", trae_panel), ("qwen", qwen_panel), ("muse", muse_panel)):
            try:
                doc = cache.load(key) if key != "muse" else None
                offline = bool(doc and doc.get("complete"))
                w = mod.create(offline=offline)
                mod.attach_cache(w)
                self._install_panel(key, w)
                if offline:
                    mod.apply_cached(w, (doc or {}).get("data") or ({} if key == "qwen" else []))
                mod.boot()
            except Exception:
                import traceback
                ph = Placeholder("%s 启动失败：\n%s" % (key, traceback.format_exc()))
                self._install_panel(key, ph)

        self._work_doc = cache.load("work")
        ph = Placeholder("正在启动 WorkBuddy 挂件…\n（会先关闭旧挂件与旧客户端）")
        self._install_panel("work", ph)
        work_panel.prepare()
        self._wait_work = QTimer(self)
        self._wait_work.timeout.connect(self._poll_work)
        self._wait_work.start(300)

        idx = 0
        want = self._geo.get("last") or "all"
        for i, (_text, key) in enumerate(TABS):
            if key == want:
                idx = i
                break
        self.select(idx)

    def _install_panel(self, key, w):
        self.panels[key] = w
        self._prep_panel(w)
        self.split.insertWidget(self.slot_index[key], w)
        w.setMinimumWidth(COL_MIN)
        w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    @staticmethod
    def _prep_panel(w):
        w._hub_minh = w.minimumHeight()
        w._hub_maxh = w.maximumHeight()
        # 挂件自己 setFixedWidth 过，这里放开，交给分割线调整
        w.setMinimumWidth(COL_MIN)
        w.setMaximumWidth(16777215)
        # 高度下限也放开：qwen widget 自带 setMinimumSize(300,420)，
        # 不降下来窗口纵向就拉不小（2026-12-14 用户反馈）。给个小下限。
        w.setMinimumHeight(min(w._hub_minh, 160) if w._hub_minh else 160)
        w.setMaximumHeight(w._hub_maxh)
        w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        lay = w.layout()
        if lay is not None and not getattr(w, "_hub_stretch", False):
            lay.addStretch(1)      # 多余高度沉到底部，卡片不被拉开
            w._hub_stretch = True

    def _poll_work(self):
        if not work_panel.ready():
            return
        self._wait_work.stop()
        old = self.panels.get("work")
        doc = getattr(self, "_work_doc", None)
        offline = bool(doc and doc.get("complete"))
        try:
            w = work_panel.create(offline=offline)
        except Exception as exc:
            if isinstance(old, Placeholder):
                old.set_text("WorkBuddy 挂件启动失败：\n%s" % exc)
            return
        if old is not None:
            old.setParent(None)
            old.deleteLater()
        self.panels["work"] = w
        try:
            work_panel.attach_cache(w)
            if offline:
                work_panel.apply_cached(w, (doc or {}).get("data") or [])
        except Exception:
            pass
        self._prep_panel(w)
        self.split.insertWidget(self.slot_index["work"], w)
        w.setMinimumWidth(COL_MIN)
        w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.select(self.btn_group.checkedId())
        self._sync()

    def _current_key(self):
        i = self.btn_group.checkedId()
        return TABS[i][1] if 0 <= i < len(TABS) else "all"

    # ------------------------------------------------------------ Tab 切换
    @staticmethod
    def _geom_key_of(key):
        """窗口尺寸归一键：TRAE/Work/千问 三个单标签共用一份尺寸，
        切标签时不再各记各的（“点一个样”）；“全部”仍独立。
        手动拖拽/缩放会写进这个共享键，下次无论哪个单标签都是那个尺寸。"""
        return "single" if key in ("trae", "work", "qwen", "muse") else (key or "all")

    def select(self, index, fit=True):
        if not (0 <= index < len(TABS)):
            index = 0
        key = TABS[index][1]

        prev = self._geom_key
        if prev is not None and prev != key:
            self._store_geo(prev)

        self.btn_group.button(index).setChecked(True)
        order = ["trae", "work", "qwen", "muse"]

        # 先把所有面板摘出 splitter
        for k in order:
            p = self.panels.get(k)
            if p is None:
                continue
            p.hide()
            self.park_lay.removeWidget(p)
            p.setParent(self.park)

        if key == "all":
            for k in order:
                p = self.panels.get(k)
                if p is None:
                    continue
                self.split.addWidget(p)
                p.show()
            n = len([k for k in order if k in self.panels]) or 3
            self.split.setSizes(self._col_sizes(n))
        else:
            p = self.panels.get(key)
            if p is not None:
                self.split.addWidget(p)
                p.show()
                self.split.setSizes([max(COL_MIN, self.width() - 60)])

        self._update_min_width()
        self._tidy_work_corner()
        if fit:
            self._geom_key = key
            self._geom_ready = True
            gk = self._geom_key_of(key)
            if gk in self._geo["geo"]:
                self._restore_geo(gk)
            else:
                self._fit_window()
            self._save_last()

    # ------------------------------------------------------------ 窗口记忆
    def _save_last(self):
        try:
            if self._geo.get("last") != self._current_key():
                self._geo["last"] = self._current_key()
                geom.save(self._geo)
        except Exception:
            pass

    def _schedule_geo(self):
        try:
            self._geom_timer.start(600)
        except Exception:
            pass

    def _snapshot_geo(self):
        if self.isMaximized() or self.isMinimized() or self.isFullScreen():
            g = self.normalGeometry()
        else:
            g = self.geometry()
        return [int(g.x()), int(g.y()), int(g.width()), int(g.height()),
                1 if self.isMaximized() else 0]

    def _store_geo(self, key=None, save=True):
        if key is None:
            key = self._geom_key or self._current_key()
        key = self._geom_key_of(key)
        if not self.isVisible():
            return
        rec = self._snapshot_geo()
        if rec[2] < 360 or rec[3] < 240:
            return
        if rec[4] == 0 and self.isMinimized():
            return
        if self._geo["geo"].get(key) == rec:
            return
        self._geo["geo"][key] = rec
        self._geo["last"] = self._current_key()
        if save:
            geom.save(self._geo)

    def _store_geo_now(self):
        if not self._geom_ready:
            return
        self._store_geo()

    def _note_user_geom(self, force=False):
        if not self.isVisible() or self._geom_busy:
            return
        # 只把“真人拖动”记成用户尺寸；程序自己改大小不算
        self._user_sized_at = time.monotonic()
        if force or (time.monotonic() - self._fit_at > 2.0):
            self._frozen.add(self._geom_key_of(self._current_key()))
        self._schedule_geo()

    def _restore_geo(self, key):
        rec = self._geo["geo"].get(key)
        if not rec:
            self._fit_window()
            return
        self._frozen.add(key)
        self._fit_at = time.monotonic()
        self._geom_busy += 1
        try:
            x, y, w, h, maxed = rec
            scr = self.screen().availableGeometry()
            w = max(360, min(int(w), scr.width()))
            h = max(240, min(int(h), scr.height()))
            x = min(max(int(x), scr.left()), max(scr.left(), scr.right() - w))
            y = min(max(int(y), scr.top()), max(scr.top(), scr.bottom() - h))
            if maxed:
                self.showMaximized()
            else:
                if self.isMaximized() or self.isFullScreen():
                    self.showNormal()
                self.setGeometry(x, y, w, h)
        finally:
            self._geom_busy -= 1

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._note_user_geom()

    def moveEvent(self, ev):
        super().moveEvent(ev)
        self._note_user_geom()

    def showEvent(self, ev):
        super().showEvent(ev)
        apply_round_corners(self)

    def changeEvent(self, ev):
        super().changeEvent(ev)
        if ev.type() == QEvent.WindowStateChange:
            self._note_user_geom(force=True)

    def _update_min_width(self):
        m = self.layout().contentsMargins()
        extra = m.left() + m.right() + max(0, self.frameGeometry().width() - self.width())
        if self._current_key() == "all":
            n = max(1, len(self.panels))
            need = COL_MIN * n + 10 * (n - 1) + extra + 8
        else:
            need = COL_MIN + extra + 8
        self.setMinimumWidth(max(220, need))

    # ------------------------------------------------------------ 尺寸
    def _tidy_work_corner(self):
        """隐藏 WorkBuddy 补丁里与"已置顶"重叠的「≡」额度按钮。

        以前 _sync() 每 900ms 都遍历整个面板的全部 QPushButton，
        面板有几十个卡片按钮时就是持续的主线程开销（卡 GUI）。
        现在只在面板就绪/切换 Tab 时调用，不再放进定时 _sync()；
        面板不可见时直接返回，不做任何处理。
        """
        w = self.panels.get("work")
        # 面板不在当前 Tab 上时 isVisible() 必然是 False，
        # 此时不要扫描也不要打标，否则「≡」按钮以后永远不会被隐藏。
        if w is None or not w.isVisible():
            return
        try:
            from PyQt5.QtWidgets import QPushButton
            for b in w.findChildren(QPushButton):
                if b.text().strip() in ("≡", "⋮") and b.width() <= 30 and b.isVisibleTo(w):
                    b.hide()
        except Exception:
            pass

    def _sync(self):
        if not self.panels:
            return
        # _tidy_work_corner 已从每 900ms 的 _sync 中移除：
        # 它只在面板就绪(_poll_work)和切 Tab(select)时各跑一次即可。
        # 最大化/全屏时绝不能动尺寸，否则会把最大化取消
        if self.isMaximized() or self.isFullScreen():
            return
        # 用户刚亲手拖过尺寸/位置：3 秒内不插手，免得抢鼠标
        if time.monotonic() - self._user_sized_at < 3.0:
            return
        tw, th = self._target_size()
        need_bigger = tw > self.width() + 2 or th > self.height() + 2
        # 用户手动拖过尺寸的标签页：只许变大、不许缩回去
        # （2026-12-21 用户反馈：往下拉大 Muse 挂件看第二个账号，900ms 后自己弹回原样）
        user_fixed = self._geom_key_of(self._current_key()) in self._frozen
        too_tall = (not user_fixed) and self.height() - th > 40
        if need_bigger or too_tall:
            self._fit_window()

    def _content_size(self):
        ps = [p for p in self.panels.values() if p is not None and p.isVisible()]
        if not ps:
            return (COL_W, 300)
        if self._current_key() == "all":
            w = COL_W * len(ps) + 10 * (len(ps) - 1)
            h = max(p.sizeHint().height() for p in ps)
        else:
            w = COL_W
            h = ps[0].sizeHint().height()
        return (w, h)

    def _target_size(self):
        cw, ch = self._content_size()
        m = self.layout().contentsMargins()
        frame_w = max(0, self.frameGeometry().width() - self.width())
        frame_h = max(0, self.frameGeometry().height() - self.height())
        extra_w = m.left() + m.right() + frame_w
        # 标题与 Tab 现在在同一行，高度取两者较大值，不能相加
        head_h = max(self.title.height(), self.title.sizeHint().height(),
                     self.tabbar.height(), self.tabbar.sizeHint().height())
        extra_h = (m.top() + m.bottom() + frame_h + head_h
                   + self.layout().spacing())
        scr = self.screen().availableGeometry()
        return (max(420, min(cw + extra_w + 6, scr.width() - 60)),
                max(300, min(ch + extra_h + 6, scr.height() - 80)))

    def _fit_window(self):
        self._fit_at = time.monotonic()
        self._geom_busy += 1
        try:
            w, h = self._target_size()
            self.resize(w, h)
            scr = self.screen().availableGeometry()
            fw = max(self.frameGeometry().width(), w)
            fh = max(self.frameGeometry().height(), h)
            x = min(max(self.x(), scr.left()), max(scr.left(), scr.right() - fw))
            y = min(max(self.y(), scr.top()), max(scr.top(), scr.bottom() - fh))
            self.move(x, y)
        finally:
            self._geom_busy -= 1

    # ------------------------------------------------------------ 托盘 / 关闭
    def _show_from_tray(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, ev):
        self._store_geo(save=True)
        self._save_cols()
        if self._tray is not None:
            ev.ignore()
            self.hide()
            if not self._tray_tip_shown:
                self._tray_tip_shown = True
                self._tray.showMessage("签到中心", "已缩小到托盘，双击图标可重新打开。",
                                       QSystemTrayIcon.Information, 2500)
        else:
            self._quit()

    def _quit(self):
        self._store_geo(save=True)
        self._save_cols()
        # 主动退出：停中转桥（保活在本挂件名下，退出即停）
        try:
            ex = getattr(self, "_relay_exec", None)
            if ex is not None:
                ex.stop_relay_bridge()
        except Exception:
            pass
        if self._tray is not None:
            self._tray.hide()
        QApplication.quit()