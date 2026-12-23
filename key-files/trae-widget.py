# -*- coding: utf-8 -*-
"""TRAE CN 签到挂件 —— 结构与交互 1:1 对齐 WorkBuddy 的 widget_qt。

对齐依据：反推 widget_qt_orig.bin 得到的真实结构（见 _docs/widget_qt_structure.txt）

Widget 的真实字段 / 方法（全部复刻）：
    _build()            header / title / btn_top / subtitle / list_widget
                        btn_refresh / btn_sign / chk_autostart / btn_more / status_lbl
    _place()            窗口贴右上角（376 宽，右边距 56）
    _build_tray()       托盘：显示挂件 / 退出
    _on_tray_activated  单击 / 双击 → _show_window
    changeEvent         最小化 → 隐藏 + 托盘气泡「已隐藏到托盘，单击托盘图标可恢复」
    _set_busy           忙碌时禁用刷新、按 _busy_kind 提示
    _check_watchdog     操作超时恢复（WATCHDOG_SEC）
    _auto_refresh       定时刷新（AUTO_REFRESH_SEC）
    _auto_sign_check    到点自动签到（AUTO_SIGN_HHMM）
    _sync_sign_button   全部已签 → 「签到完成」/ done；否则「立即签到」/ primary
    _toggle_top         置顶按钮文案在「置顶 / 已置顶」间切换
    _set_autostart_ui   / _on_autostart  开机自启
    _apply_rows         重建卡片列表；空时显示「还没有绑定账号」
    do_switch           切换账号
    _more_menu          9 项菜单
    show_logs / net_check / show_client

Card 的真实字段：
    last4 / name / loading / error / today / is_current / 当前 / 切换 /
    正在查询积分与签到状态… / bal_err / 总积分查询失败：/ 总积分 /
    credits / 「   连签 」/ streak / 「 天   今日 +」/ today_credit / detail
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import threading
import time

from PyQt5.QtCore import QEvent, QSize, Qt, QTimer, pyqtSignal, QObject
from PyQt5.QtGui import QFont, QIcon
from PyQt5.QtWidgets import (QApplication, QCheckBox, QFrame, QHBoxLayout,
                             QLabel, QMenu, QPushButton, QSizePolicy,
                             QStyle, QSystemTrayIcon, QToolButton, QVBoxLayout,
                             QWidget, QMessageBox, QInputDialog, QLineEdit)

BASE = os.path.dirname(os.path.abspath(__file__))
if getattr(sys, "frozen", False):
    BASE = os.path.dirname(sys.executable)
INTERNAL = os.path.join(BASE, "_internal") if os.path.isdir(os.path.join(BASE, "_internal")) else BASE
ROOT = os.path.dirname(INTERNAL)
ACCOUNTS_DIR = os.path.join(ROOT, "accounts")
REGISTRY = os.path.join(ACCOUNTS_DIR, "accounts.json")
LOGS_DIR = os.path.join(ROOT, "logs")


def _log_hook(msg: str) -> None:
    """写一行 hook.log。刷新/同步这类静默流程必须留痕，否则查不到。"""
    try:
        os.makedirs(LOGS_DIR, exist_ok=True)
        with open(os.path.join(LOGS_DIR, "hook.log"), "a",
                  encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass

if not getattr(sys, "frozen", False):
    sys.path.insert(0, INTERNAL)

import trae_api as API  # noqa: E402
import trae_names as N  # noqa: E402

FONT = "Microsoft YaHei UI"
AUTO_REFRESH_SEC = int(os.environ.get("TRAE_GUI_REFRESH_SEC", "300"))
AUTO_SIGN_HHMM = os.environ.get("TRAE_GUI_SIGN_AT", "00:05")
WATCHDOG_SEC = int(os.environ.get("TRAE_GUI_WATCHDOG_SEC", "45"))

# 与 WorkBuddy 同一套 QSS（#f5f7fa 底 / 白卡片 8px 圆角 / #e8ecf0 描边 / 15pt 标题）
from trae_qss import QSS  # WorkBuddy widget_qt 的 QSS 原文



# ---------------------------------------------------------------- 数据
def load_accounts() -> list:
    try:
        with open(REGISTRY, encoding="utf-8") as f:
            doc = json.load(f)
        rows = doc.get("accounts", [])
    except Exception:
        return []
    active = doc.get("active")
    for r in rows:
        r["is_current"] = (r.get("name") == active)
        r["last4"] = N.display_of(r)
    return rows


def fetch_row(name: str) -> dict:
    """查一个账号（对应 WorkBuddy 的 app_core.refresh_rows）。"""
    row = {"name": name, "last4": N.display_of(API.entry(name)),
           "credits": None, "today_credit": 0, "streak": 0,
           "checked": False, "device_checked": False,
           "days_left": -1, "error": "",
           "is_current": name == API.load_registry().get("active")}
    try:
        import trae_signin as S
        doc = S.do_status(name, allow_renew=False) or {}
        data = (doc.get("body") or {}).get("data") or {}
        if doc.get("result") != "OK":
            row["error"] = str(doc.get("report") or "查询失败")[:60]
            return row
        row["credits"] = data.get("balance")
        row["checked"] = bool(data.get("today_checked_in"))
        row["device_checked"] = bool(data.get("device_checked_in"))
        row["today_credit"] = int(data.get("today_credit") or 0)
        row["days_left"] = data.get("days_left") if data.get("days_left") is not None else -1
    except Exception as exc:
        row["error"] = str(exc)[:60]
    # 该账号在 OpenCode 里暴露了几个模型（让"刷新后有没有更新"看得见）
    try:
        import install_opencode as IO
        st = IO.load_state()
        ids = IO.selected_for(name, st)
        row["models"] = len(ids or [])
    except Exception:
        row["models"] = 0
    return row


def app_icon():
    """加载窗口/托盘图标。

    要覆盖三种布局：
      源码运行       -> _internal/assets/
      PyInstaller    -> <exe目录>/_pyi/assets/（contents_directory='_pyi'）
      旧打包布局     -> <exe目录>/_internal/assets/
    以前只查前两种里的第三种，打包后 assets 在 _pyi 下就找不到，
    结果回退成系统默认图标（看起来像 Python 的）。
    """
    root = pathlib.Path(BASE)
    cands = [
        root / "_pyi" / "assets" / "trae-signin.ico",
        root / "_internal" / "assets" / "trae-signin.ico",
        root / "assets" / "trae-signin.ico",
        pathlib.Path(INTERNAL) / "assets" / "trae-signin.ico",
        pathlib.Path(ROOT) / "assets" / "trae-signin.ico",
    ]
    for p in cands:
        try:
            if p.exists():
                ico = QIcon(str(p))
                if not ico.isNull():
                    return ico
        except Exception:
            continue
    return QApplication.style().standardIcon(QStyle.SP_ComputerIcon)


class Signals(QObject):
    rows = pyqtSignal(list)
    status = pyqtSignal(str)
    subtitle = pyqtSignal(str)
    busy = pyqtSignal(bool)
    all_signed = pyqtSignal(bool)
    autostart = pyqtSignal(bool)
    diag = pyqtSignal(str)
    handoff = pyqtSignal(str)
    refresh_req = pyqtSignal()


# ---------------------------------------------------------------- 卡片
class Card(QFrame):
    """单个账号卡片（严格按 widget_qt_orig 反推的 Card.__init__ 实现）。

    真实结构：
        card
        ├ top: label(last4 → name) | tag(签到状态) | cur(当前) | btn(切换, SP_ArrowForward)
        └ detail: 正在查询积分与签到状态… / 总积分查询失败：… /
                  总积分 X   连签 N 天   今日 +M
    """

    switch_clicked = pyqtSignal(str)

    def __init__(self, row: dict):
        super().__init__()
        self.setObjectName("card")
        self._name = row.get("name", "")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 7, 10, 7)
        lay.setSpacing(2)

        top = QHBoxLayout()

        label = row.get("last4") or row.get("name") or "?"
        self.lb_name = QLabel(label)
        self.lb_name.setObjectName("name")
        self.lb_name.setToolTip("user_id: %s\n双击改备注" % (row.get("user_id") or "-"))
        self.lb_name.setCursor(Qt.PointingHandCursor)
        top.addWidget(self.lb_name)
        top.addStretch(1)

        # tag：签到状态（tag_ok / tag_no / tag_err）
        self.lb_tag = QLabel("")
        self.lb_tag.setObjectName("tag_no")
        top.addWidget(self.lb_tag)

        # cur：当前登录标记
        self.lb_cur = QLabel("当前")
        self.lb_cur.setObjectName("tag_cur")
        self.lb_cur.setVisible(bool(row.get("is_current")))
        top.addWidget(self.lb_cur)

        # btn：切换
        self.btn_switch = QPushButton("切换")
        self.btn_switch.setObjectName("switch")
        self.btn_switch.setFixedHeight(22)
        self.btn_switch.setIcon(QApplication.style().standardIcon(QStyle.SP_ArrowForward))
        self.btn_switch.setIconSize(QSize(12, 12))
        self.btn_switch.clicked.connect(
            lambda: self.switch_clicked.emit(self._name))
        top.addWidget(self.btn_switch)
        lay.addLayout(top)

        detail = QLabel("正在查询积分与签到状态…")
        detail.setObjectName("detail")
        detail.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.lb_detail = detail
        lay.addWidget(detail)

        self.apply(row)

    def apply(self, row: dict):
        # 状态标签
        if row.get("error"):
            self.lb_tag.setText("查询失败")
            self.lb_tag.setObjectName("tag_err")
        elif row.get("checked"):
            self.lb_tag.setText("今日已签")
            self.lb_tag.setObjectName("tag_ok")
        else:
            self.lb_tag.setText("今日未签")
            self.lb_tag.setObjectName("tag_no")
        self.lb_tag.style().unpolish(self.lb_tag)
        self.lb_tag.style().polish(self.lb_tag)

        self.lb_cur.setVisible(bool(row.get("is_current")))

        # detail：严格用原文案的三个空格分隔
        if row.get("error"):
            self.lb_detail.setText("总积分查询失败：%s" % str(row["error"])[:40])
            return
        bal = row.get("credits")
        text = "总积分 " + ("—" if bal is None else "%.2f" % float(bal))
        # 连签天数：TRAE 上游不提供，本地按签到日期累进（T+1）。
        # 刷新凭据时归零，表示这个号重新登记。
        try:
            import trae_streak as SK
            n_streak = SK.streak(row.get("name") or "")
        except Exception:
            n_streak = int(row.get("streak") or 0)
        if n_streak:
            text += "   连签 %d 天" % n_streak
        if row.get("today_credit"):
            text += "   今日 +%s" % row["today_credit"]
        left = row.get("days_left", -1)
        if left is not None and left >= 0:
            text += "   凭据 %.1f 天" % left
        if row.get("models"):
            text += "   %d 个模型" % int(row["models"])
        self.lb_detail.setText(text)


# ---------------------------------------------------------------- 主窗口
class Widget(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("TRAE CN 签到")
        self.setWindowIcon(app_icon())
        self.setFixedWidth(376)
        self.setObjectName("root")
        self.sig = Signals()
        self.sig.rows.connect(self._apply_rows)
        self.sig.status.connect(lambda t: self.status_lbl.setText(t))
        self.sig.subtitle.connect(self._on_subtitle)
        self.sig.busy.connect(self._set_busy)
        self.sig.all_signed.connect(self._sync_sign_button)
        self.sig.autostart.connect(lambda v: self._set_autostart_ui(v))
        self.sig.diag.connect(self._show_diag)
        self.sig.handoff.connect(self._apply_handoff)
        self.sig.refresh_req.connect(self.refresh)

        self.busy = False
        self._busy_started = 0.0
        self._busy_kind = ""
        self._last_layout = None
        self._ui_uid = ""
        self._last_auto_sign_date = ""
        self._tray = None
        self._logwin = None
        self._cards = {}
        self._auto_h = 0          # 自动算出的高度（用于区分用户手动拉伸）

        self._build()
        self._place()
        self._build_tray()

        # 定时器间隔严格按反推：watch 360ms / watchdog 2000ms / sign 3000ms? 
        # __init__ 里出现的数字：360, 2000, 3000, 1000, 60000, 20000, 1500, 400, 600

        self.t_watchdog = QTimer(self)
        self.t_watchdog.timeout.connect(self._check_watchdog)
        self.t_watchdog.start(2000)

        self.t_refresh = QTimer(self)
        self.t_refresh.timeout.connect(self._auto_refresh)
        self.t_refresh.start(max(30, AUTO_REFRESH_SEC) * 1000)

        self.t_sign = QTimer(self)
        self.t_sign.timeout.connect(self._auto_sign_check)
        self.t_sign.start(60 * 1000)

        # 位置/尺寸记忆：拖动或拉伸后 0.6 秒落盘一次
        self._geom_timer = QTimer(self)
        self._geom_timer.setSingleShot(True)
        self._geom_timer.timeout.connect(self._save_geom)

        # 启动：先用上次的快照**立即**把卡片画出来（毫秒级），
        # 再去联网查询。这样窗口一出现就有内容，不用干等几秒。
        QTimer.singleShot(0, self._paint_cached)
        QTimer.singleShot(300, self.refresh)
        QTimer.singleShot(1800, self._renew_all_on_start)

    def _paint_cached(self):
        """用上次查询结果先渲染一遍，秒开。"""
        try:
            import trae_lastrows as LR
            rows, at = LR.load()
            if not rows:
                return
            # 状态按当前时间估算：缓存里的"已签"到第二天就不该还显示已签，
            # 所以用缓存的日期和今天比对，跨天了就标成未签。
            today = time.strftime("%Y-%m-%d")
            cache_day = (at or "")[:10]
            for r in rows:
                if cache_day and cache_day != today:
                    r["checked"] = False
                    r["today_credit"] = 0
            self._apply_rows(rows)
            if getattr(self, "_hub_offline", False):
                # 离线缓存模式启动刷新会被面板包装器拦掉不联网，
                # 状态不能写"正在更新"，否则永远卡在那句
                self.status_lbl.setText("离线缓存 · 今日已签到")
            else:
                self.status_lbl.setText(
                    "上次状态 %s · 正在更新…" % (at[11:16] if len(at) > 16 else "刚刚"))
        except Exception:
            pass

    # ---------- 启动自动续期
    def _renew_all_on_start(self):
        """启动后把所有账号凭据自动续期一遍（后台，不挡界面）。"""
        self._bg(self._renew_all_worker)

    def _renew_all_worker(self):
        """启动检查：只给「已到该账号随机阈值」的账号续期。

        刚续过的账号（剩余 > 阈值）会跳过，避免每次开挂件都打一次续期。
        """
        import traceback
        try:
            names = API.account_names()
        except Exception as exc:
            _log_hook("启动续期：读账号失败 %s" % exc)
            return
        if not names:
            _log_hook("启动续期：没有账号，跳过")
            return
        ok_n, skip_n, fail_n = 0, 0, 0
        for n in names:
            try:
                import trae_refresh as R
                r = R.ensure_fresh(n) or {}
                if r.get("action") == "skip":
                    skip_n += 1
                    _log_hook("启动续期 %s 跳过（剩 %.1f 天 > 阈值 %.1f）"
                              % (n, r.get("days_left") or 0,
                                 r.get("threshold") or 0))
                elif r.get("exp"):
                    ok_n += 1
                    _log_hook("启动续期 %s 成功：%s 剩 %.1f 天"
                              % (n, r.get("via") or "ok", r.get("days_left") or 0))
                else:
                    fail_n += 1
                    _log_hook("启动续期 %s 失败：%s"
                              % (n, str(r.get("refresh_error")
                                        or r.get("error") or "未知")[:120]))
            except Exception as exc:
                fail_n += 1
                _log_hook("启动续期 %s 异常：%s" % (n, str(exc)[:120]))
                try:
                    traceback.print_exc()
                except Exception:
                    pass
        msg = "启动续期：%d 成功 / %d 跳过 / %d 失败" % (ok_n, skip_n, fail_n)
        _log_hook(msg)
        if ok_n:
            try:
                self.sig.status.emit(msg)
            except Exception:
                pass
            QTimer.singleShot(200, self.refresh)

    # ---------- 界面（严格按反推的 _build：直接 QVBoxLayout(self)，不套外层）
    def _build(self):
        self.setStyleSheet(QSS % FONT)

        lay = QVBoxLayout(self)          # 原版直接给 self 设布局
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)

        header = QWidget()
        header.setObjectName("header")
        hl = QVBoxLayout(header)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(2)

        title_row = QHBoxLayout()
        title = QLabel("TRAE CN 签到")
        title.setObjectName("title")
        title_row.addWidget(title)
        title_row.addStretch(1)

        self.btn_top = QToolButton()
        self.btn_top.setObjectName("top")
        self.btn_top.setText("置顶")
        self.btn_top.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.btn_top.setCheckable(True)
        self.btn_top.setChecked(True)
        self.btn_top.setText("已置顶")
        self.btn_top.setIcon(QApplication.style().standardIcon(QStyle.SP_ArrowUp))
        self.btn_top.setIconSize(QSize(12, 12))
        self.btn_top.toggled.connect(self._toggle_top)
        title_row.addWidget(self.btn_top)
        hl.addLayout(title_row)

        self.status_lbl = QLabel("正在加载账号…")
        self.status_lbl.setObjectName("subtitle")
        self.status_lbl.setWordWrap(True)
        hl.addWidget(self.status_lbl)
        lay.addWidget(header)

        # 卡片容器：普通 QWidget + setLayout（原版没有 QScrollArea）
        self.list_widget = QWidget()
        self.list_lay = QVBoxLayout(self.list_widget)
        self.list_lay.setContentsMargins(0, 0, 0, 0)
        self.list_lay.setSpacing(7)
        lay.addWidget(self.list_widget)

        btns = QHBoxLayout()
        btns.setSpacing(6)
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setIcon(QApplication.style().standardIcon(QStyle.SP_BrowserReload))
        self.btn_refresh.clicked.connect(self.refresh)
        btns.addWidget(self.btn_refresh)

        self.btn_sign = QPushButton("立即签到")
        self.btn_sign.setObjectName("primary")
        self.btn_sign.setIcon(QApplication.style().standardIcon(QStyle.SP_DialogApplyButton))
        self.btn_sign.clicked.connect(self.sign_all)
        btns.addWidget(self.btn_sign)

        self.chk_autostart = QCheckBox("开机自启动")
        self.chk_autostart.setFixedHeight(22)
        self.chk_autostart.stateChanged.connect(self._on_autostart)
        btns.addWidget(self.chk_autostart)

        self.btn_more = QPushButton("···")
        self.btn_more.setIcon(
            QApplication.style().standardIcon(QStyle.SP_ToolBarHorizontalExtensionButton))
        self.btn_more.clicked.connect(self._more_menu)
        btns.addWidget(self.btn_more)
        lay.addLayout(btns)

        self.status_bar = QLabel("就绪")
        self.status_bar.setObjectName("subtitle")
        self.status_bar.setWordWrap(True)
        lay.addWidget(self.status_bar)

    # ---------- 窗口位置 / 尺寸记忆
    def _geom_path(self):
        return API.ROOT / "data" / "widget_geometry.json"

    def _load_geom(self) -> dict:
        """读上次的窗口位置/宽度/是否用户手动改过高度。"""
        try:
            return json.loads(self._geom_path().read_text(encoding="utf-8")) or {}
        except Exception:
            return {}

    def _save_geom(self):
        """记住窗口位置与宽度（拖动/改变大小后立即保存）。"""
        try:
            g = self.geometry()
            old = self._load_geom()
            old.update({
                "x": int(g.x()), "y": int(g.y()),
                "w": int(g.width()),
                # 用户手动拉过高度就记住，否则保持按账号数自适应
                "h_user": int(g.height()) if old.get("h_manual") else 0,
                "h_manual": bool(old.get("h_manual")),
                "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            })
            self._geom_path().parent.mkdir(parents=True, exist_ok=True)
            self._geom_path().write_text(
                json.dumps(old, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass

    def moveEvent(self, ev):
        super().moveEvent(ev)
        # 拖动结束才写盘，避免拖动过程中疯狂写文件
        try:
            if hasattr(self, "_geom_timer") and self._geom_timer:
                self._geom_timer.start(600)
        except Exception:
            pass

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        try:
            # 用户手动拖着边缘改高度（和"自动算出的高度"不同）才记为手动
            if self._auto_h and abs(ev.size().height() - self._auto_h) > 4:
                g = self._load_geom()
                if not g.get("h_manual"):
                    g["h_manual"] = True
                    try:
                        self._geom_path().write_text(
                            json.dumps(g, ensure_ascii=False, indent=1),
                            encoding="utf-8")
                    except Exception:
                        pass
            if hasattr(self, "_geom_timer") and self._geom_timer:
                self._geom_timer.start(600)
        except Exception:
            pass

    # ---------- 窗口位置（首次贴右上角，之后用记忆值）
    def _place(self):
        saved = self._load_geom()
        self.setFixedWidth(int(saved.get("w") or 376))
        self.adjustSize()
        # 有记忆就还原到上次位置；没有才贴右上角
        if saved.get("x") is not None and saved.get("y") is not None:
            try:
                self.move(int(saved["x"]), int(saved["y"]))
                return
            except Exception:
                pass
        try:
            from PyQt5.QtWidgets import QDesktopWidget
            desk = QDesktopWidget().availableGeometry()
            self.move(max(0, desk.width() - 376 - 56), 56)
        except Exception:
            pass

    def _apply_auto_height(self):
        """按账号数量控制高度：新增/删除账号时自动变高变矮。

        关键：必须先 activate 布局再 adjustSize。
        Qt 的 adjustSize() 读的是**已计算好的** sizeHint，
        刚增删卡片时布局还没重算，直接调会把高度算成旧值
        （表现就是"加账号后窗口不变高"）。

        用户手动拉过高度（h_manual）就尊重他的手，不再自动改。
        """
        try:
            saved = self._load_geom()
            lay = self.layout()
            if lay is not None:
                lay.activate()                    # 先让布局重算
            if self.list_widget is not None:
                self.list_widget.adjustSize()
            self.adjustSize()
            self._auto_h = self.height()
            if saved.get("h_manual") and saved.get("h_user"):
                self.resize(self.width(), int(saved["h_user"]))
        except Exception:
            pass

    # ---------- 托盘（对应 _build_tray）
    def _build_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon = app_icon()
        self._tray = QSystemTrayIcon(icon, self)
        self._tray.setToolTip("TRAE CN 签到")
        menu = QMenu()
        act_show = menu.addAction(
            QApplication.style().standardIcon(QStyle.SP_ComputerIcon), "显示挂件")
        act_show.triggered.connect(self._show_window)
        menu.addSeparator()
        act_quit = menu.addAction(
            QApplication.style().standardIcon(QStyle.SP_DialogCloseButton), "退出")
        act_quit.triggered.connect(self._quit_app)
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(self._on_tray_activated)
        self._tray.show()

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self._show_window()

    def _show_window(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _quit_app(self):
        try:
            if self._tray:
                self._tray.hide()
        except Exception:
            pass
        QApplication.quit()

    def closeEvent(self, event):
        self._quit_app()
        event.accept()

    def changeEvent(self, event):
        if event.type() == QEvent.WindowStateChange and self.isMinimized():
            if self._tray:
                self.hide()
                self._tray.showMessage(
                    "TRAE CN 签到", "已隐藏到托盘，单击托盘图标可恢复",
                    QSystemTrayIcon.Information, 2000)
        super().changeEvent(event)

    # ---------- 忙 / 看门狗
    def _set_busy(self, busy: bool):
        self.busy = bool(busy)
        if busy:
            self._busy_started = time.monotonic()
        self.btn_refresh.setDisabled(busy)
        self._sync_sign_button(None)

    def _check_watchdog(self):
        if not self.busy:
            return
        if time.monotonic() - self._busy_started < WATCHDOG_SEC:
            return
        self.sig.busy.emit(False)
        self.sig.subtitle.emit("查询超时 · 点击刷新重试")

    def _auto_refresh(self):
        """定时刷新：顺带把该续期的凭据续掉（不需要客户端在线）。

        每个账号有自己的随机阈值（10~14 天），剩到阈值以下才续。
        """
        if self.busy:
            return
        # 续期是网络活，绝不在 UI 线程同步跑（会冻住界面成"正在更新"）
        self._bg(self._auto_refresh_worker)

    def _auto_refresh_worker(self):
        try:
            import trae_refresh as R
            for n in API.account_names():
                res = R.ensure_fresh(n)
                if res.get("action") != "skip":
                    _log_hook("定时续期 %s：%s"
                              % (n, res.get("via") or res.get("error") or "ok"))
        except Exception as exc:
            _log_hook("定时续期失败：%s" % str(exc)[:120])
        self.sig.refresh_req.emit()

    # ---------- 自动签到
    def _auto_sign_check(self):
        """到点自动签到一次；当天已全部签过就完全不碰接口。"""
        try:
            today = time.strftime("%Y-%m-%d")
            if self._last_auto_sign_date == today:
                return
            hh, mm = AUTO_SIGN_HHMM.split(":")
            now = time.localtime()
            if (now.tm_hour, now.tm_min) < (int(hh), int(mm)):
                return
            # 已经全部签过就不再触发（避免白打接口）
            if getattr(self, "all_signed", False):
                self._last_auto_sign_date = today
                return
            self._last_auto_sign_date = today
            self.sign_all()
        except Exception:
            pass

    # ---------- 按钮状态
    def _set_all_signed(self, val: bool):
        self.all_signed = bool(val)
        self._sync_sign_button()

    def _sync_sign_button(self, all_signed: bool | None = None):
        if all_signed is None:
            all_signed = getattr(self, "all_signed", False)
        if self.busy:
            self.btn_sign.setText("处理中…")
            self.btn_sign.setObjectName("done")
            self.btn_sign.setDisabled(True)
        elif all_signed:
            self.btn_sign.setText("签到完成")
            self.btn_sign.setObjectName("done")
            self.btn_sign.setDisabled(True)
        else:
            self.btn_sign.setText("立即签到")
            self.btn_sign.setObjectName("primary")
            self.btn_sign.setDisabled(False)
        self.btn_sign.style().unpolish(self.btn_sign)
        self.btn_sign.style().polish(self.btn_sign)

    def _toggle_top(self, on):
        self.btn_top.setText("已置顶" if on else "置顶")
        flags = self.windowFlags()
        if on:
            flags |= Qt.WindowStaysOnTopHint
        else:
            flags &= ~Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.show()

    # ---------- 开机自启
    def _startup_bat(self) -> str:
        startup = os.path.join(os.environ.get("APPDATA", ""),
                               r"Microsoft\Windows\Start Menu\Programs\Startup")
        return os.path.join(startup, "TRAE签到挂件.bat")

    def _repair_startup(self):
        """启动时校验自启项是否与当前路径一致，不一致就重写（对应 _repair_startup）。"""
        target = self._startup_bat()
        try:
            exists = os.path.exists(target)
            matches = False
            if exists:
                try:
                    with open(target, encoding="gbk", errors="replace") as f:
                        txt = f.read()
                    want = (sys.executable if getattr(sys, "frozen", False)
                            else os.path.abspath(__file__))
                    matches = want.lower() in txt.lower()
                except Exception:
                    matches = False
            if exists and not matches:
                self._autostart_worker(True)
            self.sig.autostart.emit(os.path.exists(target))
        except Exception:
            pass

    def _autostart_worker(self, enable: bool):
        target = self._startup_bat()
        try:
            if enable:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                if getattr(sys, "frozen", False):
                    cmd = '"%s"' % sys.executable
                else:
                    cmd = '"%s" "%s"' % (sys.executable.replace(".exe", "w.exe"),
                                         os.path.abspath(__file__))
                with open(target, "w", encoding="gbk") as f:
                    f.write('@echo off\r\nstart "" %s\r\n' % cmd)
            else:
                if os.path.exists(target):
                    os.remove(target)
        except Exception:
            pass
        self.sig.autostart.emit(os.path.exists(target))

    # ---------- 会话交接（对应 carry_session / _carry_worker / _apply_handoff）
    def carry_session(self):
        """把「当前账号正在做什么」整理成一段文本并复制到剪贴板，切号后粘到新对话。"""
        self.status_lbl.setText("正在整理当前会话…")
        self._bg(self._carry_worker)

    def _carry_worker(self):
        try:
            rows = load_accounts()
            cur = next((r for r in rows if r.get("is_current")), None)
            lines = ["【TRAE 会话交接】"]
            if cur:
                row = fetch_row(cur.get("name", ""))
                lines.append("当前账号：%s" % (row.get("last4") or cur.get("name")))
                lines.append("总积分：%s" % (row.get("credits") if row.get("credits") is not None else "—"))
                lines.append("今日：%s" % ("已签 +%s" % row["today_credit"]
                                        if row.get("checked") else "未签"))
                lines.append("凭据剩余：%.1f 天" % (row.get("days_left") or -1))
            lines.append("")
            lines.append("（切号后把这段贴到新对话开头，可让 AI 接着干）")
            self.sig.handoff.emit("\n".join(lines))
        except Exception as exc:
            self.sig.handoff.emit("")
            self.sig.status.emit("整理失败：%s" % exc)

    def _apply_handoff(self, text: str):
        if not text:
            return
        try:
            QApplication.clipboard().setText(text)
            self.status_lbl.setText("已复制会话交接文本，切号后粘贴到新对话即可")
        except Exception:
            pass

    # ---------- 富文本（对应 _html_lines，弹窗用）
    def _html_lines(self, lines):
        esc = [str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
               for s in lines]
        return ("<div style='font-family:%s;font-size:10pt;line-height:1.6;'>%s</div>"
                % (FONT, "<br>".join(esc)))

    # ---------- 手动指定客户端（对应 set_runtime）
    def set_runtime(self):
        path, ok = QInputDialog.getText(
            self, "手动指定客户端", "TRAE CN.exe 完整路径：", QLineEdit.Normal,
            API.TRAE_EXE)
        if not ok:
            return
        path = (path or "").strip().strip('"')
        if not path:
            return
        if not os.path.isfile(path):
            QMessageBox.warning(self, "错误", "文件不存在：%s" % path)
            return
        API.TRAE_EXE = path
        QMessageBox.information(self, "已设置",
                                "客户端路径已设为：%s（本次运行期间有效）" % path)

    def _set_autostart_ui(self, val):
        self.chk_autostart.blockSignals(True)
        self.chk_autostart.setChecked(bool(val))
        self.chk_autostart.blockSignals(False)

    def _on_autostart(self, state):
        target = self._startup_bat()
        try:
            if state:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                if getattr(sys, "frozen", False):
                    cmd = '"%s"' % sys.executable
                else:
                    cmd = '"%s" "%s"' % (sys.executable.replace(".exe", "w.exe"),
                                         os.path.abspath(__file__))
                with open(target, "w", encoding="gbk") as f:
                    f.write('@echo off\r\nstart "" %s\r\n' % cmd)
            else:
                if os.path.exists(target):
                    os.remove(target)
        except Exception as exc:
            QMessageBox.warning(self, "开机自启动", str(exc))
        self.sig.autostart.emit(os.path.exists(target))

    # ---------- 刷新（对应 _refresh_worker）
    def refresh(self):
        _log_hook("刷新入口 busy=%s kind=%s" % (self.busy, self._busy_kind))
        if self.busy:
            return
        self.sig.busy.emit(True)
        self._busy_kind = "refresh"
        self.status_lbl.setText("正在查询…")

        self._bg(self._refresh_worker)

    # ---------- 卡片渲染（严格按 _apply_rows）
    def _apply_rows(self, rows: list):
        # 清空所有旧卡片（不假设有 stretch，逐个删掉所有 widget）
        while self.list_lay.count() > 0:
            item = self.list_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._cards = {}

        if not rows:
            lb = QLabel("还没有绑定账号")
            lb.setObjectName("detail")
            self.list_lay.insertWidget(0, lb)
            self.status_lbl.setText(
                "还没有绑定账号：先在 TRAE 登录，再 ≫ → 刷新当前账号凭据")
            self._set_all_signed(False)
            self.adjustSize()
            return

        # 当前登录的账号排最前（原版用 sorted(key=get("is_current"))，但用户要置顶）
        rows = sorted(rows, key=lambda r: (not r.get("is_current"),
                                           r.get("last4") or ""))

        idx = 0
        for row in rows:
            card = Card(row)
            card.switch_clicked.connect(self.do_switch)
            # 双击名字改备注
            card.lb_name.mouseDoubleClickEvent = (
                lambda ev, x=row.get("name", ""): self.edit_remark(x))
            self.list_lay.insertWidget(idx, card)
            self._cards[row.get("name", "")] = card
            idx += 1

        total = sum(float(r["credits"]) for r in rows if r.get("credits") is not None)
        checked = sum(1 for r in rows if r.get("checked"))
        self.status_lbl.setText("%d 个账号 · 总积分 %.2f · %d 个今日已签"
                                % (len(rows), total, checked))
        self._set_all_signed(checked == len(rows))
        self._last_layout = [r.get("name") for r in rows]
        self.adjustSize()
        # 卡片数量变了就按新数量调整高度（尊重用户手动拉过的高度）
        self._apply_auto_height()

    def _on_subtitle(self, text: str):
        self.status_lbl.setText(text)
    # ---------- 通用后台执行（对应 _bg）
    def _bg(self, fn, *args):
        threading.Thread(target=fn, args=args, daemon=True).start()

    def sign_all(self):
        if self.busy:
            return
        self.sig.busy.emit(True)
        self._busy_kind = "sign"
        self.status_lbl.setText("正在签到…")

        self._bg(self._sign_worker)

    # ---------- 切换
    def do_switch(self, name):
        if not name:
            return
        disp = N.display_of(API.entry(name))
        if QMessageBox.question(
                self, "切换账号",
                "把客户端切到「%s」？\n\n客户端会退出并重启，当前对话中断。\n"
                "凭据会被还原，设备码也一起还原。" % disp,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.sig.busy.emit(True)
        self.status_lbl.setText("正在切换…")

        self._bg(self._switch_worker, name)

    # ---------- ≫ 菜单（对应 _more_menu，9 项）
    def _more_menu(self):
        menu = QMenu(self)

        def add(text, fn):
            menu.addAction(text).triggered.connect(lambda _=False: fn())

        add("刷新当前账号凭据", self.update_cred)
        add("删除账号", self.remove_account)
        menu.addSeparator()
        add("额度查询", self.open_quota)
        add("客户端探测", self.show_client)
        add("签到日志", self.show_logs)
        menu.addSeparator()
        add("配置模型", self.config_models)
        add("破甲管理", self.open_poja)
        add("网络自检", self.net_check)
        menu.addSeparator()
        add("本地清除凭据（不吊销，换机器码）", self.clear_local_cred)
        btn = self.sender()
        try:
            pos = (btn.mapToGlobal(btn.rect().bottomLeft()) if btn
                   else self.mapToGlobal(self.rect().bottomLeft()))
        except Exception:
            pos = None
        if pos is not None:
            menu.exec_(pos)

    # ---------- 账号管理
    def update_cred(self):
        """刷新当前账号凭据：真正续期 token，并同步快照到挂件。

        已不再需要「添加账号」：这一项本身就按 uid 自动识别，
        已存在就续期 + 覆盖快照，不存在就把它加进来并按手机号命名。
        """
        uid = N.uid_from_live()
        if not uid:
            QMessageBox.warning(self, "刷新凭据",
                                "没读到客户端当前登录账号，先在 TRAE 登录。")
            return
        self.sig.busy.emit(True)
        self.status_lbl.setText("正在刷新凭据…")
        self._bg(lambda: self._update_cred_worker(uid))

    def _update_cred_worker(self, uid: str):
        """后台：识别 → 收快照 → 续期 → 采集设备指纹 → 回填状态。

        「刷新当前账号凭据」要把整套数据存下来：token、过期时间、
        设备指纹（x-device-* / x-os-version / x-machine-id …）、资料。
        agent 通道靠这些头识别设备，缺一个就可能 4011。

        整套流程必须秒级完成。之前因为走了 CDP 抓包要 130 秒，
        界面上就卡成"一直正在刷新凭证"，所以现在只用本地数据。
        """
        t0 = time.time()
        try:
            # 1) 识别账号：挂件里已有就先删干净，再按客户端当前状态重建；
            #    没有就正常新增。用覆盖式 bind 会留下上一次的残留文件
            #    （device_fp / device_identity / renew_policy …），
            #    表现就是「刷新了但挂件里还是旧数据」。
            existed = bool(N.find_by_uid(uid))
            name, replaced = N.replace_account(uid)
            if replaced:
                _log_hook("%s 已在挂件中，已删除旧快照并重新添加" % name)

            # 2) 一次保存所有必需数据（续期 / 设备指纹 / 请求头 /
            #    资料 / 续期阈值 / 模型信息 / 连签归零），避免"刷新成功
            #    但某个数据没存到，后面签到或 OpenCode 就出问题"。
            via, err, hdrs = "", "", 0
            extended = None
            audit = {}
            try:
                import trae_snapshot as SN
                r = SN.save_all(name, refresh=True) or {}
                via = str(r.get("via") or "")
                hdrs = int(r.get("headers") or 0)
                audit = r.get("audit") or {}
                if r.get("exp"):
                    extended = True
                elif r.get("refresh_error"):
                    err = str(r.get("refresh_error"))[:120]
                    extended = False
            except Exception as exc:
                err = str(exc)[:120]

            # 3) 重读客户端真实信息（倍率/上下文/档位）并落盘
            sync_msg = ""
            try:
                import trae_modelinfo as MI
                MI.save()
            except Exception as exc:
                sync_msg = "模型信息读取失败"

            # 4) 立刻把最新配置同步进 OpenCode —— 这是关键一步，
            #    以前刷新完只刷新了卡片，没同步 OpenCode，
            #    所以用户会觉得"刷新了凭证但挂件/模型没更新"。
            try:
                import install_opencode as IO
                rep = IO.install(8480)
                acts = [t.get("action") for t in rep.get("targets") or []]
                if "written" in acts:
                    sync_msg = "OpenCode 已更新"
                elif "schema 校验失败" in str(rep.get("targets")):
                    sync_msg = "OpenCode 配置校验未通过"
                else:
                    sync_msg = "OpenCode 已是最新"
            except Exception as exc:
                sync_msg = "同步 OpenCode 失败：%s" % str(exc)[:60]

            left = 0.0
            try:
                left = API.days_left(name)
            except Exception:
                pass
            disp = N.display_of(API.entry(name))
            cost = time.time() - t0
            # 数据完整度：直接把还缺什么说出来，不让用户猜
            ok_all = bool(audit.get("ok"))
            miss = []
            if audit.get("missing_files"):
                miss.append("文件缺 " + ",".join(audit["missing_files"]))
            if audit.get("headers_missing"):
                miss.append("请求头缺 " + ",".join(audit["headers_missing"]))
            if err:
                self.sig.status.emit("%s 凭据刷新失败：%s" % (disp, err))
            else:
                if extended is True:
                    tag = "已续期"
                elif extended is False:
                    tag = "已刷新（有效期未变）"
                elif replaced:
                    tag = "已重建（删除旧数据后重新添加）"
                elif existed:
                    tag = "已刷新"
                else:
                    tag = "已添加"
                extra = "数据完整" if ok_all else ("；".join(miss) or "部分数据缺失")
                self.sig.subtitle.emit(
                    "%s %s，剩余 %.1f 天 · %s"
                    % (disp, tag, left, extra))
                self.sig.status.emit(
                    "凭据已刷新（%s，%.1fs）· %d 头 / %d 模型 · %s"
                    % (via or "ok", cost, hdrs,
                       int(audit.get("models") or 0) or 0, sync_msg))
            _log_hook("%s 刷新凭据完成 %.1fs（%s，续期=%s，重建=%s，完整=%s）%s"
                      % (disp, cost, via or err or "ok", extended, replaced,
                         ok_all, ("；缺失：" + "，".join(miss)) if miss else ""))
        except Exception as exc:
            self.sig.status.emit("刷新凭据失败：%s" % str(exc)[:100])
        finally:
            # 无论成功失败都要放开按钮，否则界面永远停在"处理中"
            self.sig.busy.emit(False)
            QTimer.singleShot(300, self.refresh)

    def remove_account(self):
        names = API.account_names()
        if not names:
            QMessageBox.information(self, "删除账号", "没有账号。")
            return
        items = [N.display_of(API.entry(n)) for n in names]
        pick, ok = QInputDialog.getItem(self, "删除账号",
                                        "选择要删除的账号（全部本地凭证删干净，不保留）:",
                                        items, 0, False)
        if not ok or not pick:
            return
        name = names[items.index(pick)]
        if QMessageBox.question(self, "确认删除", "删除「%s」？" % pick,
                                QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            import trae_accounts as A
            A.delete_account(name)
            try:
                import install_opencode as IO
                IO.install(8480, per_account=True)
            except Exception:
                pass
            self.status_lbl.setText("已删除 %s" % pick)
            self.refresh()
        except Exception as exc:
            QMessageBox.warning(self, "删除失败", str(exc))

    # ---------- 额度 / 日志 / 配置 / 探测 / 自检
    def open_quota(self):
        try:
            import trae_quota_ui
            trae_quota_ui.open_quota(self)
        except Exception as exc:
            QMessageBox.warning(self, "额度查询", str(exc))

    def show_logs(self):
        try:
            import trae_log_ui
            if self._logwin is not None and self._logwin.isVisible():
                self._logwin.raise_()
                self._logwin.reload()
                return
            self._logwin = trae_log_ui.LogWindow()
            self._logwin.show()
        except Exception as exc:
            QMessageBox.warning(self, "签到日志", str(exc))

    def config_models(self):
        try:
            import trae_models_ui
            trae_models_ui.ModelsDialog(8480, self).exec_()
        except Exception as exc:
            QMessageBox.warning(self, "配置模型", str(exc))

    def open_poja(self):
        try:
            import trae_poja_ui
            trae_poja_ui.open_poja(self)
        except Exception as exc:
            QMessageBox.warning(self, "破甲管理", str(exc))

    def show_client(self):
        """客户端探测（对应反推的 show_client：InfoDialog + 手动指定按钮）。"""
        try:
            import trae_info_ui as IU
            IU.show_client(self, set_runtime_fn=self.set_runtime)
        except Exception as exc:
            QMessageBox.warning(self, "客户端探测", str(exc))

    # ---------- 后台线程体（与 WorkBuddy 的 * worker 方法一一对应）
    def _refresh_worker(self):
        """查询所有账号（对应 _refresh_worker）。

        只查询清单里已有账号；不自动识别、不自动添加客户端账号，添加走手动刷新凭据。
        """
        t0 = time.time()
        out = []
        try:
            rows = load_accounts()
            names = [r.get("name", "") for r in rows]
            if len(names) > 1:
                from concurrent.futures import ThreadPoolExecutor
                with ThreadPoolExecutor(max_workers=min(4, len(names))) as ex:
                    out = list(ex.map(fetch_row, names))
            else:
                out = [fetch_row(n) for n in names]
            try:
                import trae_lastrows as LR
                LR.save(out)
            except Exception:
                pass
            _log_hook("刷新查询完成 %d 账号 %.1fs" % (len(out), time.time() - t0))
        except Exception as exc:
            _log_hook("刷新查询失败 %.1fs：%s" % (time.time() - t0, str(exc)[:160]))
            self.sig.subtitle.emit("查询失败：%s" % str(exc)[:60])
        finally:
            # 无论成败都放开 busy，否则界面永远卡"正在更新/处理中"
            self.sig.busy.emit(False)
            if out:
                self.sig.rows.emit(out)
            try:
                self.sig.autostart.emit(os.path.exists(self._startup_bat()))
            except Exception:
                pass

    def _sign_worker(self):
        """全部账号签到（对应 _sign_worker）。"""
        try:
            import trae_signin as S
            out = S.do_auto()
            ok = all((r or {}).get("result") == "OK" for r in (out or []))
            self.sig.status.emit("签到" + ("完成" if ok else "完成（有账号跳过）"))
        except Exception as exc:
            self.sig.status.emit("签到失败：%s" % exc)
        self.sig.busy.emit(False)
        QTimer.singleShot(300, self.refresh)

    def _add_auto_worker(self, uid: str):
        """把客户端当前登录账号加入清单（对应 _add_auto_worker）。"""
        try:
            name, created = N.bind_or_update(uid)
            N.sync_profile(name)
            self.sig.subtitle.emit(
                ("已添加 %s" if created else "该账号已存在，已刷新：%s")
                % N.display_of(API.entry(name)))
        except Exception as exc:
            self.sig.subtitle.emit("添加失败：%s" % exc)
        self.sig.busy.emit(False)
        QTimer.singleShot(300, self.refresh)

    def _update_current_worker(self, uid: str):
        """刷新当前登录账号的凭据（对应 _update_current_worker）。"""
        self._add_auto_worker(uid)

    def _unbind_worker(self, name: str):
        """删除账号快照（对应 _unbind_worker）。"""
        try:
            import trae_accounts as A
            A.delete_account(name)
            try:
                import install_opencode as IO
                IO.install(8480, per_account=True)
            except Exception:
                pass
            self.sig.subtitle.emit("已删除 %s（凭证全删）" % name)
        except Exception as exc:
            self.sig.subtitle.emit("删除失败：%s" % exc)
        self.sig.busy.emit(False)
        QTimer.singleShot(300, self.refresh)

    def _switch_worker(self, name: str):
        """切换账号（对应 _switch_worker）。"""
        disp = N.display_of(API.entry(name))
        try:
            import trae_accounts as A
            r = A.use(name)
            ok = bool((r or {}).get("ok"))
            err = (r or {}).get("error") or ""
        except Exception as exc:
            ok, err = False, str(exc)
        self.sig.busy.emit(False)
        if ok:
            self.sig.subtitle.emit("已切换到 %s，客户端已重启" % disp)
            QTimer.singleShot(500, self.refresh)
        else:
            self.sig.subtitle.emit("切换失败：%s" % str(err)[:40])

    def edit_remark(self, name):
        """双击卡片名字 → 改备注（空则回落手机 5 位）。"""
        if not name:
            return
        cur = API.entry(name).get("remark") or ""
        text, ok = QInputDialog.getText(
            self, "修改备注", "备注（留空则显示手机号 5 位）：",
            QLineEdit.Normal, cur)
        if not ok:
            return
        try:
            N.set_remark(name, text)
            try:
                import install_opencode as IO
                IO.install(8480, per_account=True)
            except Exception:
                pass
            self.refresh()
            self.status_lbl.setText("备注已保存")
        except Exception as exc:
            QMessageBox.warning(self, "保存失败", str(exc))

    def _diag_worker(self):
        """网络自检 / 客户端探测（WorkBuddy 同款 _diag_worker）。"""
        import trae_probe
        try:
            report = trae_probe.probe_report()
        except Exception as exc:
            report = "自检失败：%s" % exc
        self.sig.busy.emit(False)
        self.sig.diag.emit(report)

    def _clear_local_worker(self):
        """清除本地登录态并换设备码+机器码（对应 clear_local_cred 的后台体）。"""
        try:
            import trae_accounts as A
            r = A.clear_local()
            msg = (r or {}).get("note") or (r or {}).get("error") or "完成"
        except Exception as exc:
            msg = str(exc)
        self.sig.busy.emit(False)
        self.sig.subtitle.emit(msg)

    def net_check(self):
        """网络自检（对应反推：状态「正在自检网络…」→ 后台 → InfoDialog）。"""
        self.status_lbl.setText("正在自检网络…")
        self.sig.busy.emit(True)
        self._bg(self._diag_worker)

    def _show_diag(self, text: str):
        """网络自检报告（对应反推的 _show_diag：InfoDialog + 复制报告 + 更新于）。"""
        try:
            import trae_info_ui as IU
            IU.show_diag(self, text)
        except Exception:
            QMessageBox.information(self, "网络自检", text)

    def _relay_ok(self) -> bool:
        import urllib.request
        try:
            op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with op.open("http://127.0.0.1:8480/healthz", timeout=3) as r:
                return r.status == 200
        except Exception:
            return False

    def net_check(self):
        self.sig.busy.emit(True)
        self.status_lbl.setText("正在自检…")

        self._bg(self._diag_worker)

    def clear_local_cred(self):
        if QMessageBox.question(
                self, "清除本地登录凭据",
                "只清本地登录态，不吊销服务端 refreshToken；\n"
                "同时随机更换设备码和机器码。客户端会重启到登录页。\n\n继续？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self.sig.busy.emit(True)

        self._bg(self._clear_local_worker)


def main():
    try:
        import trae_hook
        trae_hook.on_widget_start()
    except Exception:
        pass
    try:
        import trae_sync_watch
        trae_sync_watch.start()
    except Exception:
        pass
    app = QApplication(sys.argv)
    app.setFont(QFont(FONT, 10))
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)
    w = Widget()
    w.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
