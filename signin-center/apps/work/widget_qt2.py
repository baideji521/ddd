# -*- coding: utf-8 -*-
"""WorkBuddy 签到挂件（原版复刻 + 每个账号「开 / 关」）

版式、配色、字号全部按原版 widget_qt 的 QSS 还原：
    #f5f7fa 背景 / 白卡片 8px 圆角 / #e8ecf0 描边 / 15pt 标题 / 9pt 细节
新增：卡片第一行多一个「开 / 关」按钮，第二行右侧显示该端的运行状态（● 运行中 / ○ 未开）。

数据：账号与积分/签到状态仍走原后端（balance.py / signin.py），
     开 / 关走 D:\\WorkBuddy-多开\\duokai.py。
"""

import json
import os
import re
import subprocess
import sys
import time

from PyQt5 import QtCore, QtGui, QtWidgets

BASE = os.path.dirname(os.path.abspath(__file__))
INTERNAL = os.path.join(BASE, "_internal")
ACCOUNTS_DIR = os.path.join(BASE, "accounts")
DUOKAI_DIR = r"D:\WorkBuddy-多开"
DUOKAI = os.path.join(DUOKAI_DIR, "duokai.py")
SIGNIN = os.path.join(INTERNAL, "signin.py")
BALANCE = os.path.join(INTERNAL, "balance.py")

PY = sys.executable
NO_WIN = 0x08000000

DISPLAY_NAMES = {"main": "6309", "483": "2483"}

QSS = """
QWidget { font-family: '%s'; font-size: 10pt; color: #1f2329; }
#root { background: #f5f7fa; }
#header { background: #f5f7fa; }
#title { font-size: 15pt; font-weight: bold; color: #1f2329; }
#subtitle { color: #8a9099; font-size: 9pt; }
#card { background: #ffffff; border: 1px solid #e8ecf0; border-radius: 8px; }
#name { font-weight: bold; font-size: 10pt; }
#detail { color: #8a9099; font-size: 9pt; }
#tag_ok { color: #18a058; font-weight: bold; font-size: 9pt; }
#tag_no { color: #e37318; font-weight: bold; font-size: 9pt; }
#tag_err { color: #d03050; font-weight: bold; font-size: 9pt; }
#tag_cur { color: #2f6fed; font-weight: bold; font-size: 9pt; }
#end_ok { color: #18a058; font-size: 9pt; }
#end_no { color: #9aa1ab; font-size: 9pt; }
QPushButton { background: #ffffff; border: 1px solid #e0e4ea; border-radius: 6px;
              padding: 5px 10px; color: #1f2329; }
QPushButton:hover { background: #eef3ff; border-color: #b9cdf5; }
QPushButton#primary { background: #2f6fed; color: white; border: none; font-weight: bold; }
QPushButton#primary:hover { background: #1c5fd6; }
QPushButton#done { background: #e9edf2; color: #9aa1ab; border: none; font-weight: normal; }
QPushButton#switch { background: #eef3ff; color: #2f6fed; border: none;
                     border-radius: 5px; padding: 1px 2px; font-size: 8.5pt; }
QPushButton#switch:hover { background: #dbe7ff; }
QPushButton#end_open { background: #e8f7ef; color: #18a058; border: none;
                       border-radius: 5px; padding: 1px 2px; font-size: 8.5pt; }
QPushButton#end_open:hover { background: #d6f2e3; }
QPushButton#end_close { background: #fdecea; color: #d03050; border: none;
                        border-radius: 5px; padding: 1px 2px; font-size: 8.5pt; }
QPushButton#end_close:hover { background: #fbd9d5; }
QPushButton:disabled { color: #b0b6bf; background: #f2f4f7; border-color: #eef0f3; }
QToolButton { background: #ffffff; border: 1px solid #e0e4ea; border-radius: 6px;
              padding: 4px 8px; }
QToolButton:hover { background: #eef3ff; }
QToolButton#top { padding: 3px 9px; font-size: 9pt; color: #4a5058; }
QToolButton#top:checked { background: #2f6fed; color: #ffffff; border-color: #2f6fed; }
QCheckBox { font-size: 9pt; color: #4a5058; }
QCheckBox::indicator { width: 13px; height: 13px; }
QScrollArea { border: none; background: #f5f7fa; }
QScrollBar:vertical { width: 8px; background: transparent; margin: 2px; }
QScrollBar::handle:vertical { background: #d8dde5; border-radius: 4px; min-height: 24px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; }
"""

FONT = "Microsoft YaHei UI"


def env():
    e = dict(os.environ)
    e["WORKBUDDY_ACCOUNTS_DIR"] = ACCOUNTS_DIR
    e.pop("ELECTRON_RUN_AS_NODE", None)
    return e


def read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def load_accounts():
    try:
        doc = json.loads(read_text(os.path.join(ACCOUNTS_DIR, "accounts.json")))
    except ValueError:
        return []
    return doc.get("accounts", [])


def live_uid():
    auth = os.path.join(os.environ.get("LOCALAPPDATA", ""), "CodeBuddyExtension",
                        "Data", "Public", "auth", "workbuddy-desktop.info")
    doc = read_text(auth)
    m = re.search(r'"uid"\s*:\s*"([0-9a-f-]{8,36})"', doc)
    if m:
        return m.group(1)
    try:
        return json.loads(doc).get("uid") or None
    except ValueError:
        return None


def display_name(raw):
    return DISPLAY_NAMES.get(raw, raw)


def cli_json(script, args, timeout=45):
    try:
        p = subprocess.run([PY, script] + args, cwd=BASE, env=env(),
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", creationflags=NO_WIN, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in reversed((p.stdout or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                return json.loads(line)
            except ValueError:
                continue
    return None


def fetch_balance(raw):
    doc = cli_json(BALANCE, [raw]) or {}
    if doc.get("result") != "BALANCE":
        return None
    try:
        return float(str(doc.get("total_credits", "0")).replace(",", ""))
    except ValueError:
        return None


def fetch_status(raw):
    doc = cli_json(SIGNIN, ["status", "--account", raw]) or {}
    data = (doc.get("body") or {}).get("data")
    if not isinstance(data, dict):
        return None
    return {"checked": bool(data.get("today_checked_in")),
            "streak": int(data.get("streak_days") or 0),
            "today": data.get("today_credit") or 0}


def pid_alive(pid):
    if not pid:
        return False
    try:
        out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                             capture_output=True, text=True, encoding="utf-8",
                             errors="replace", creationflags=NO_WIN, timeout=15)
        return str(pid) in (out.stdout or "")
    except (OSError, subprocess.TimeoutExpired):
        return False


def end_state(raw):
    d = os.path.join(DUOKAI_DIR, "端-" + raw)
    built = os.path.isdir(d)
    raw_pid = read_text(os.path.join(d, "run.pid")).strip()
    pid = int(raw_pid) if raw_pid.isdigit() else 0
    inst = read_text(os.path.join(d, ".instance")).strip()
    return built, pid_alive(pid), pid, (int(inst) if inst.isdigit() else None)


class Signals(QtCore.QObject):
    done = QtCore.pyqtSignal(str, object, object)


class Task(QtCore.QRunnable):
    def __init__(self, raw, sig):
        super().__init__()
        self.raw, self.sig = raw, sig

    def run(self):
        self.sig.done.emit(self.raw, fetch_balance(self.raw), fetch_status(self.raw))


class Card(QtWidgets.QFrame):
    def __init__(self, raw, parent=None):
        super().__init__(parent)
        self.raw = raw
        self.balance = None
        self.status = None
        self.setObjectName("card")
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(11, 8, 9, 8)
        outer.setSpacing(3)

        top = QtWidgets.QHBoxLayout()
        top.setSpacing(5)
        self.lb_name = QtWidgets.QLabel(display_name(raw))
        self.lb_name.setObjectName("name")
        top.addWidget(self.lb_name)
        top.addStretch(1)

        self.lb_state = QtWidgets.QLabel("…")
        self.lb_state.setObjectName("tag_ok")
        top.addWidget(self.lb_state)

        self.lb_cur = QtWidgets.QLabel("当前")
        self.lb_cur.setObjectName("tag_cur")
        self.lb_cur.setFixedWidth(24)
        self.lb_cur.hide()
        top.addWidget(self.lb_cur)

        self.btn_switch = QtWidgets.QPushButton("切换")
        self.btn_switch.setObjectName("switch")
        self.btn_switch.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_switch.setFixedSize(46, 20)
        top.addWidget(self.btn_switch)

        self.lb_end = QtWidgets.QLabel("○ 未开")
        self.lb_end.setObjectName("end_no")
        self.lb_end.setFixedWidth(46)
        top.addWidget(self.lb_end)

        self.btn_end = QtWidgets.QPushButton("开")
        self.btn_end.setObjectName("end_open")
        self.btn_end.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_end.setFixedSize(34, 20)
        top.addWidget(self.btn_end)
        outer.addLayout(top)

        bottom = QtWidgets.QHBoxLayout()
        self.lb_detail = QtWidgets.QLabel("总积分 —")
        self.lb_detail.setObjectName("detail")
        bottom.addWidget(self.lb_detail)
        outer.addLayout(bottom)

    def set_balance(self, bal):
        self.balance = bal
        self.lb_detail.setText(("总积分 {:,.2f}" if bal is not None else "总积分 —").format(bal)
                               if bal is not None else "总积分 —")

    def set_status(self, st):
        self.status = st
        if st is None:
            self.lb_state.setText("查询失败")
            self.lb_state.setObjectName("tag_err")
        else:
            self.lb_state.setText("今日已签" if st["checked"] else "今日未签")
            self.lb_state.setObjectName("tag_ok" if st["checked"] else "tag_no")
            tail = "   连签 %d 天   今日 +%s" % (st["streak"], st["today"]) if st.get("today") else \
                   "   连签 %d 天" % st["streak"]
            base = self.lb_detail.text().split("   连签")[0]
            self.lb_detail.setText(base + tail)
        self.lb_state.style().unpolish(self.lb_state)
        self.lb_state.style().polish(self.lb_state)

    def set_active(self, on):
        self.lb_cur.setVisible(bool(on))

    def refresh_end(self):
        built, alive, pid, inst = end_state(self.raw)
        if alive:
            self.lb_end.setText("● 运行中" + ((" [%d]" % inst) if inst else ""))
            self.lb_end.setObjectName("end_ok")
            self.btn_end.setText("关")
            self.btn_end.setObjectName("end_close")
        else:
            self.lb_end.setText("○ 未开" + ((" [%d]" % inst) if (built and inst) else ""))
            self.lb_end.setObjectName("end_no")
            self.btn_end.setText("开")
            self.btn_end.setObjectName("end_open")
        self.lb_end.style().unpolish(self.lb_end)
        self.lb_end.style().polish(self.lb_end)
        self.btn_end.style().unpolish(self.btn_end)
        self.btn_end.style().polish(self.btn_end)


class Widget(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("WorkBuddy 签到")
        self.setFixedSize(380, 640)
        self.cards = {}
        self.accounts = []
        self.active_raw = None
        self.sig = Signals()
        self.sig.done.connect(self.on_fetched)
        self.pool = QtCore.QThreadPool()
        self.pool.setMaxThreadCount(6)
        self._build()
        self.reload()
        self.refresh_data()
        self.t_end = QtCore.QTimer(self); self.t_end.timeout.connect(self.refresh_ends); self.t_end.start(4000)
        self.t_data = QtCore.QTimer(self); self.t_data.timeout.connect(self.refresh_data); self.t_data.start(300000)

    def _build(self):
        root = QtWidgets.QWidget(self)
        root.setObjectName("root")
        lay = QtWidgets.QVBoxLayout(root)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)

        head = QtWidgets.QHBoxLayout()
        head.setSpacing(6)
        title = QtWidgets.QLabel("WorkBuddy 签到")
        title.setObjectName("title")
        head.addWidget(title)
        head.addStretch(1)
        self.btn_pin = QtWidgets.QToolButton()
        self.btn_pin.setObjectName("top")
        self.btn_pin.setText("📌 置顶")
        self.btn_pin.setCheckable(True)
        self.btn_pin.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_pin.toggled.connect(self.toggle_pin)
        head.addWidget(self.btn_pin)
        lay.addLayout(head)

        self.lb_sub = QtWidgets.QLabel("正在加载账号…")
        self.lb_sub.setObjectName("subtitle")
        lay.addWidget(self.lb_sub)

        self.area = QtWidgets.QScrollArea()
        self.area.setWidgetResizable(True)
        holder = QtWidgets.QWidget()
        holder.setStyleSheet("background: transparent;")
        self.cards_lay = QtWidgets.QVBoxLayout(holder)
        self.cards_lay.setContentsMargins(0, 0, 2, 0)
        self.cards_lay.setSpacing(7)
        self.cards_lay.addStretch(1)
        self.area.setWidget(holder)
        lay.addWidget(self.area, 1)

        foot = QtWidgets.QHBoxLayout()
        foot.setSpacing(6)
        self.btn_refresh = QtWidgets.QPushButton("⟳ 刷新")
        self.btn_refresh.setObjectName("primary")
        self.btn_checkin = QtWidgets.QPushButton("✓ 签到完成")
        self.btn_checkin.setObjectName("done")
        self.chk_auto = QtWidgets.QCheckBox("开机自启")
        self.btn_more = QtWidgets.QPushButton("≫")
        self.btn_more.setFixedWidth(40)
        for w in (self.btn_refresh, self.btn_checkin, self.chk_auto, self.btn_more):
            foot.addWidget(w)
        lay.addLayout(foot)

        self.lb_foot = QtWidgets.QLabel("更新于 —")
        self.lb_foot.setObjectName("subtitle")
        lay.addWidget(self.lb_foot)

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)

        self.setStyleSheet(QSS % FONT)
        self.btn_refresh.clicked.connect(self.refresh_data)
        self.btn_checkin.clicked.connect(self.do_checkin)
        self.chk_auto.toggled.connect(self.toggle_autostart)
        self.btn_more.clicked.connect(self.open_folder)
        self.sync_autostart_button()

    def reload(self):
        self.accounts = load_accounts()
        for c in self.cards.values():
            c.setParent(None); c.deleteLater()
        self.cards.clear()
        idx = self.cards_lay.count() - 1
        for a in self.accounts:
            raw = a.get("name", "")
            card = Card(raw)
            card.btn_switch.clicked.connect(lambda _=False, r=raw: self.switch(r))
            card.btn_end.clicked.connect(lambda _=False, r=raw: self.toggle_end(r))
            self.cards_lay.insertWidget(idx, card); idx += 1
            self.cards[raw] = card
        uid = live_uid()
        self.active_raw = next((a.get("name") for a in self.accounts if a.get("uid") == uid), None)
        self.refresh_ends()
        self.update_summary()
        QtCore.QTimer.singleShot(0, lambda: self.area.verticalScrollBar().setValue(0))

    def refresh_data(self):
        self.lb_foot.setText("正在查询各账号积分与任务…")
        for a in self.accounts:
            self.pool.start(Task(a.get("name", ""), self.sig))

    def on_fetched(self, raw, bal, st):
        c = self.cards.get(raw)
        if not c:
            return
        c.set_balance(bal); c.set_status(st)
        self.update_summary()

    def update_summary(self):
        total = sum(c.balance for c in self.cards.values() if c.balance is not None)
        checked = sum(1 for c in self.cards.values() if c.status and c.status.get("checked"))
        self.lb_sub.setText("%d 个账号 · 总积分 %s · %d 个今日已签" %
                            (len(self.cards), "{:,.2f}".format(total), checked))
        for raw, c in self.cards.items():
            c.set_active(raw == self.active_raw)
        self.lb_foot.setText("更新于 " + time.strftime("%H:%M:%S"))

    def refresh_ends(self):
        for c in self.cards.values():
            c.refresh_end()

    def switch(self, raw):
        name = display_name(raw)
        ok = QtWidgets.QMessageBox.question(
            self, "切换账号",
            "把 WorkBuddy 客户端切到「%s」？\n\n客户端会退出并重启，当前对话中断；签到任务不受影响。" % name,
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No)
        if ok != QtWidgets.QMessageBox.Yes:
            return
        doc = cli_json(SIGNIN, ["use", raw], timeout=60) or {}
        if doc.get("result") == "ERROR":
            QtWidgets.QMessageBox.warning(self, "切换未完成", str(doc.get("report") or "见 signin.log"))
            return
        self.reload()

    def toggle_end(self, raw):
        built, alive, pid, inst = end_state(raw)
        if alive:
            subprocess.run([PY, DUOKAI, "close", raw], cwd=DUOKAI_DIR, env=env(),
                           capture_output=True, creationflags=NO_WIN, timeout=40)
        else:
            try:
                subprocess.Popen([PY, DUOKAI, "open", raw], cwd=DUOKAI_DIR, env=env(),
                                 creationflags=0x00000008 | 0x01000000 | 0x00000200,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, close_fds=True)
            except OSError as e:
                QtWidgets.QMessageBox.warning(self, "启动失败", str(e))
        QtCore.QTimer.singleShot(1500, self.refresh_ends)
        QtCore.QTimer.singleShot(6500, self.refresh_ends)

    def do_checkin(self):
        self.btn_checkin.setEnabled(False); self.btn_checkin.setText("正在签到…")
        sig = QtCore.QObject()
        sig.done = QtCore.pyqtSignal()
        sig.done.connect(self.checkin_done)

        class T(QtCore.QRunnable):
            def run(self):
                try:
                    subprocess.run([PY, SIGNIN, "auto"], cwd=BASE, env=env(),
                                   capture_output=True, creationflags=NO_WIN, timeout=3600)
                except Exception:
                    pass
                sig.done.emit()

        self.pool.start(T())

    def checkin_done(self):
        self.btn_checkin.setEnabled(True); self.btn_checkin.setText("✓ 签到完成")
        self.refresh_data()

    def toggle_pin(self, on):
        self.setWindowFlag(QtCore.Qt.WindowStaysOnTopHint, on)
        self.show()

    def open_folder(self):
        if os.path.isdir(DUOKAI_DIR):
            os.startfile(DUOKAI_DIR)

    def sync_autostart_button(self):
        startup = os.path.join(os.environ.get("APPDATA", ""),
                               r"Microsoft\Windows\Start Menu\Programs\Startup")
        exists = os.path.exists(os.path.join(startup, "WorkBuddy签到挂件.bat"))
        self.chk_auto.blockSignals(True)
        self.chk_auto.setChecked(exists)
        self.chk_auto.blockSignals(False)

    def toggle_autostart(self, on):
        startup = os.path.join(os.environ.get("APPDATA", ""),
                               r"Microsoft\Windows\Start Menu\Programs\Startup")
        target = os.path.join(startup, "WorkBuddy签到挂件.bat")
        try:
            if on:
                os.makedirs(startup, exist_ok=True)
                with open(target, "w", encoding="gbk") as f:
                    f.write('@echo off\r\nstart "" "%s" "%s"\r\n' %
                            (PY.replace(".exe", "w.exe"), os.path.abspath(__file__)))
            elif os.path.exists(target):
                os.remove(target)
        except OSError as e:
            QtWidgets.QMessageBox.warning(self, "开机自启动设置失败", str(e))
            self.sync_autostart_button()


def main():
    if "--selftest" in sys.argv:
        print(inspect_state())
        return
    app = QtWidgets.QApplication(sys.argv)
    app.setFont(QtGui.QFont(FONT, 10))
    w = Widget(); w.show()
    sys.exit(app.exec_())


def inspect_state():
    accs = load_accounts()
    out = {"n": len(accs), "live": live_uid(),
           "names": [display_name(a.get("name", "")) for a in accs],
           "ends": {a["name"]: end_state(a["name"])[1] for a in accs}}
    if accs:
        r = accs[0]["name"]
        out["sample"] = {"balance": fetch_balance(r), "status": fetch_status(r)}
    return json.dumps(out, ensure_ascii=False)


if __name__ == "__main__":
    main()
