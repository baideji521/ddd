# -*- coding: utf-8 -*-
"""WorkBuddy 签到挂件（原版版式 + 每账号「开 / 关」）

卡片保持原版两行：
  第一行：账号名 … 今日已签 / 当前 · 切换 · ○状态 · 开/关
  第二行：总积分 · 连签 · 今日 +N

开/关直接调 D:\\WorkBuddy-多开\\duokai.py；状态每 4 秒按 run.pid + 进程存活刷新。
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

TEXT = "#1B2431"
MUTED = "#8C96A8"
GREEN = "#11B76A"
BLUE = "#2E6BE6"
BLUE_BG = "#EBF1FE"
GREY_BG = "#F1F3F7"
BORDER = "#E7EBF3"
RED = "#E04B4B"


def _env():
    env = dict(os.environ)
    env["WORKBUDDY_ACCOUNTS_DIR"] = ACCOUNTS_DIR
    env.pop("ELECTRON_RUN_AS_NODE", None)
    return env


def live_uid():
    """客户端当前真正登录的 uid —— 以本地凭据文件为准，账号库的 active 字段会过期。"""
    path = os.path.join(os.environ.get("LOCALAPPDATA", ""), "CodeBuddyExtension",
                        "Data", "Public", "auth", "workbuddy-desktop.info")
    doc = read_text(path)
    m = re.search(r'"uid"\s*:\s*"([0-9a-f-]{8,36})"', doc)
    if m:
        return m.group(1)
    try:
        return (json.loads(doc).get("uid") or "") or None
    except ValueError:
        return None


def load_accounts():
    try:
        with open(os.path.join(ACCOUNTS_DIR, "accounts.json"), encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return [], None
    return doc.get("accounts", []), doc.get("active")


def cli_json(script, args, timeout=45):
    try:
        p = subprocess.run([PY, script] + args, cwd=BASE, env=_env(),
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


def fetch_balance(name):
    doc = cli_json(BALANCE, [name])
    if not doc or doc.get("result") != "BALANCE":
        return None
    try:
        return float(str(doc.get("total_credits", "0")).replace(",", ""))
    except ValueError:
        return None


def fetch_status(name):
    doc = cli_json(SIGNIN, ["status", "--account", name])
    data = ((doc or {}).get("body") or {}).get("data")
    if not isinstance(data, dict):
        return None
    return {"checked": bool(data.get("today_checked_in")),
            "streak": int(data.get("streak_days") or 0),
            "today": data.get("today_credit") or 0}


def read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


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


def end_state(name):
    d = os.path.join(DUOKAI_DIR, "端-" + name)
    built = os.path.isdir(d)
    pid = 0
    raw = read_text(os.path.join(d, "run.pid")).strip()
    if raw.isdigit():
        pid = int(raw)
    inst = read_text(os.path.join(d, ".instance")).strip()
    inst = int(inst) if inst.isdigit() else None
    return built, pid_alive(pid), pid, inst


def run_detached(cmd, cwd):
    try:
        subprocess.Popen(cmd, cwd=cwd, env=_env(),
                         creationflags=0x00000008 | 0x01000000 | 0x00000200,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True)
        return True
    except OSError:
        return False


class FetchSignals(QtCore.QObject):
    done = QtCore.pyqtSignal(str, object, object)


class FetchTask(QtCore.QRunnable):
    def __init__(self, name, signals):
        super().__init__()
        self.name, self.signals = name, signals

    def run(self):
        self.signals.done.emit(self.name, fetch_balance(self.name), fetch_status(self.name))


class Card(QtWidgets.QFrame):
    def __init__(self, name, parent=None):
        super().__init__(parent)
        self.name = name
        self.balance = None
        self.status = None
        self.setObjectName("card")
        self.setStyleSheet("#card{background:#FFFFFF;border:1px solid %s;border-radius:10px;}" % BORDER)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(11, 6, 9, 6)
        lay.setSpacing(2)

        top = QtWidgets.QHBoxLayout()
        top.setSpacing(6)
        self.lb_name = QtWidgets.QLabel(name)
        f = QtGui.QFont(); f.setPointSize(10); f.setBold(True)
        self.lb_name.setFont(f)
        self.lb_name.setStyleSheet("color:%s;" % TEXT)
        top.addWidget(self.lb_name)
        top.addStretch(1)

        self.lb_checked = QtWidgets.QLabel("—")
        self.lb_checked.setStyleSheet("color:%s;font-size:11px;" % MUTED)
        top.addWidget(self.lb_checked)

        self.lb_cur = QtWidgets.QLabel("当前")
        self.lb_cur.setStyleSheet("color:%s;font-size:11px;" % BLUE)
        self.lb_cur.setVisible(False)
        top.addWidget(self.lb_cur)

        self.btn_switch = self.pill("⟳ 切换", BLUE, BLUE_BG)
        top.addWidget(self.btn_switch)
        lay.addLayout(top)

        self.lb_end = QtWidgets.QLabel("○ 未开")
        self.lb_end.setStyleSheet("color:%s;font-size:10px;" % MUTED)
        self.btn_toggle = self.pill("开", GREEN, "#E9F8F0")

        mid = QtWidgets.QHBoxLayout()
        mid.setSpacing(9)
        self.lb_pts = QtWidgets.QLabel("总积分 —")
        self.lb_streak = QtWidgets.QLabel("连签 —")
        self.lb_today = QtWidgets.QLabel("")
        for lb in (self.lb_pts, self.lb_streak, self.lb_today):
            lb.setStyleSheet("color:%s;font-size:11px;" % MUTED)
            mid.addWidget(lb)
        mid.addStretch(1)
        mid.addWidget(self.lb_end)
        mid.addWidget(self.btn_toggle)
        lay.addLayout(mid)

    def pill(self, text, fg, bg):
        b = QtWidgets.QPushButton(text)
        b.setCursor(QtCore.Qt.PointingHandCursor)
        b.setFixedHeight(21)
        b.setStyleSheet(
            "QPushButton{color:%s;background:%s;border:none;border-radius:10px;"
            "font-size:11px;padding:1px 9px;}"
            "QPushButton:hover{background:%s;}"
            "QPushButton:disabled{color:%s;background:%s;}" % (fg, bg, BLUE_BG, MUTED, GREY_BG))
        return b

    def set_balance(self, bal):
        self.balance = bal
        self.lb_pts.setText("总积分 " + ("—" if bal is None else "{:,.2f}".format(bal)))

    def set_status(self, st):
        self.status = st
        if st is None:
            self.lb_checked.setText("查询失败")
            self.lb_checked.setStyleSheet("color:%s;font-size:11px;" % RED)
            return
        self.lb_checked.setText("今日已签" if st["checked"] else "今日未签")
        self.lb_checked.setStyleSheet("color:%s;font-size:11px;font-weight:600;" %
                                      (GREEN if st["checked"] else MUTED))
        self.lb_streak.setText("连签 %d 天" % st["streak"])
        self.lb_today.setText("今日 +%s" % st["today"] if st.get("today") else "")

    def set_active(self, on):
        self.lb_cur.setVisible(bool(on))

    def refresh_end(self):
        built, alive, pid, inst = end_state(self.name)
        if alive:
            self.lb_end.setText("● 运行中" + ((" [%d]" % inst) if inst else ""))
            self.lb_end.setStyleSheet("color:%s;font-size:10px;" % GREEN)
            self.btn_toggle.setText("关")
            self.btn_toggle.setStyleSheet(
                "QPushButton{color:%s;background:#FDECEC;border:none;border-radius:10px;"
                "font-size:11px;padding:1px 9px;}QPushButton:hover{background:#FBDCDC;}" % RED)
            self.btn_toggle.setEnabled(True)
        else:
            self.lb_end.setText("○ 未开" + ((" [%d]" % inst) if (built and inst) else ""))
            self.lb_end.setStyleSheet("color:%s;font-size:10px;" % MUTED)
            self.btn_toggle.setText("开")
            self.btn_toggle.setStyleSheet(
                "QPushButton{color:%s;background:#E9F8F0;border:none;border-radius:10px;"
                "font-size:11px;padding:1px 9px;}QPushButton:hover{background:#DCF4E7;}" % GREEN)
            self.btn_toggle.setEnabled(True)


class Widget(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("WorkBuddy 签到")
        self.setFixedSize(392, 648)
        self.setStyleSheet("QWidget{background:#FFFFFF;color:%s;font-size:12px;}" % TEXT)
        self.cards, self.accounts, self.active = {}, [], None
        self.signals = FetchSignals()
        self.signals.done.connect(self.on_fetched)
        self.pool = QtCore.QThreadPool(); self.pool.setMaxThreadCount(6)
        self._build()
        self.reload_accounts()
        self.refresh_data()
        self.t1 = QtCore.QTimer(self); self.t1.timeout.connect(self.refresh_ends); self.t1.start(4000)
        self.t2 = QtCore.QTimer(self); self.t2.timeout.connect(self.refresh_data); self.t2.start(300000)

    def _build(self):
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(13, 10, 13, 10)
        root.setSpacing(7)

        head = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("WorkBuddy 签到")
        f = QtGui.QFont(); f.setPointSize(14); f.setBold(True)
        title.setFont(f)
        title.setStyleSheet("color:%s;" % TEXT)
        head.addWidget(title)
        head.addStretch(1)
        self.btn_pin = QtWidgets.QPushButton("📌 已置顶")
        self.btn_pin.setCheckable(True)
        self.btn_pin.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_pin.setStyleSheet(
            "QPushButton{background:#FFFFFF;color:%s;border:1px solid %s;border-radius:13px;"
            "padding:3px 10px;font-size:11px;}"
            "QPushButton:checked{background:%s;color:#fff;border-color:%s;}" % (MUTED, BORDER, BLUE, BLUE))
        self.btn_pin.toggled.connect(self.toggle_pin)
        head.addWidget(self.btn_pin)
        root.addLayout(head)

        self.lb_sum = QtWidgets.QLabel("读取中…")
        self.lb_sum.setStyleSheet("color:%s;font-size:11px;" % MUTED)
        root.addWidget(self.lb_sum)

        self.area = QtWidgets.QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setFrameShape(QtWidgets.QFrame.NoFrame)
        holder = QtWidgets.QWidget(); holder.setStyleSheet("background:#FFFFFF;")
        self.list_lay = QtWidgets.QVBoxLayout(holder)
        self.list_lay.setContentsMargins(0, 0, 2, 0)
        self.list_lay.setSpacing(7)
        self.list_lay.addStretch(1)
        self.area.setWidget(holder)
        root.addWidget(self.area, 1)

        foot = QtWidgets.QHBoxLayout()
        foot.setSpacing(6)
        self.btn_refresh = self.foot("⟳ 刷新", BLUE, BLUE_BG)
        self.btn_checkin = self.foot("✓ 签到完成", TEXT, GREY_BG)
        self.btn_auto = self.foot("开机自启", TEXT, GREY_BG, checkable=True)
        self.btn_more = self.foot("≫", TEXT, GREY_BG, width=42)
        for b in (self.btn_refresh, self.btn_checkin, self.btn_auto, self.btn_more):
            foot.addWidget(b)
        root.addLayout(foot)

        self.lb_foot = QtWidgets.QLabel("更新于 —")
        self.lb_foot.setStyleSheet("color:%s;font-size:10px;" % MUTED)
        root.addWidget(self.lb_foot)

        self.btn_refresh.clicked.connect(self.refresh_data)
        self.btn_checkin.clicked.connect(self.run_checkin)
        self.btn_auto.clicked.connect(self.toggle_autostart)
        self.btn_more.clicked.connect(
            lambda: os.startfile(DUOKAI_DIR) if os.path.isdir(DUOKAI_DIR) else None)

    def foot(self, text, fg, bg, checkable=False, width=None):
        b = QtWidgets.QPushButton(text)
        b.setCheckable(checkable)
        b.setCursor(QtCore.Qt.PointingHandCursor)
        b.setFixedHeight(30)
        if width:
            b.setFixedWidth(width)
        b.setStyleSheet(
            "QPushButton{background:%s;color:%s;border:1px solid %s;border-radius:9px;"
            "font-size:12px;padding:2px 10px;}"
            "QPushButton:hover{border-color:%s;}"
            "QPushButton:checked{background:%s;color:#fff;border-color:%s;}" % (bg, fg, BORDER, BLUE, BLUE, BLUE))
        return b

    def reload_accounts(self):
        self.accounts, self.active = load_accounts()
        uid = live_uid()
        if uid:
            self.active = next((a.get("name") for a in self.accounts if a.get("uid") == uid),
                               self.active)
        for c in list(self.cards.values()):
            c.setParent(None); c.deleteLater()
        self.cards.clear()
        idx = self.list_lay.count() - 1
        for a in self.accounts:
            n = a.get("name", "")
            c = Card(n)
            c.btn_switch.clicked.connect(lambda _=False, x=n: self.switch(x))
            c.btn_toggle.clicked.connect(lambda _=False, x=n: self.toggle_end(x))
            self.list_lay.insertWidget(idx, c); idx += 1
            self.cards[n] = c
        self.refresh_ends()
        self.update_summary()
        QtCore.QTimer.singleShot(0, lambda: self.area.verticalScrollBar().setValue(0))

    def refresh_data(self):
        self.lb_foot.setText("更新中…")
        for a in self.accounts:
            self.pool.start(FetchTask(a.get("name", ""), self.signals))

    def on_fetched(self, name, bal, st):
        c = self.cards.get(name)
        if not c:
            return
        c.set_balance(bal); c.set_status(st); self.update_summary()

    def update_summary(self):
        total = sum(c.balance for c in self.cards.values() if c.balance is not None)
        checked = sum(1 for c in self.cards.values() if c.status and c.status.get("checked"))
        self.lb_sum.setText("%d 个账号 · 总积分 %s · %d 个今日已签" %
                            (len(self.cards), "{:,.2f}".format(total), checked))
        for n, c in self.cards.items():
            c.set_active(n == self.active)
        self.lb_foot.setText("更新于 " + time.strftime("%H:%M:%S"))

    def refresh_ends(self):
        for c in self.cards.values():
            c.refresh_end()

    def switch(self, name):
        doc = cli_json(SIGNIN, ["use", name], timeout=45) or {}
        if doc.get("result") == "ERROR":
            QtWidgets.QMessageBox.warning(self, "切换失败", str(doc.get("report") or "见 signin.log"))
            return
        uid = live_uid()
        self.active = next((a.get("name") for a in self.accounts if a.get("uid") == uid), name)
        self.update_summary()

    def toggle_end(self, name):
        built, alive, pid, inst = end_state(name)
        if alive:
            subprocess.run([PY, DUOKAI, "close", name], cwd=DUOKAI_DIR, env=_env(),
                           capture_output=True, creationflags=NO_WIN, timeout=40)
        else:
            run_detached([PY, DUOKAI, "open", name], DUOKAI_DIR)
        QtCore.QTimer.singleShot(1500, self.refresh_ends)
        QtCore.QTimer.singleShot(6000, self.refresh_ends)

    def run_checkin(self):
        self.btn_checkin.setEnabled(False); self.btn_checkin.setText("签到中…")
        sig = QtCore.QObject()
        sig.done = QtCore.pyqtSignal()
        sig.done.connect(self._checkin_done)

        class Task(QtCore.QRunnable):
            def run(self):
                try:
                    subprocess.run([PY, SIGNIN, "auto"], cwd=BASE, env=_env(),
                                   capture_output=True, creationflags=NO_WIN, timeout=1800)
                except Exception:
                    pass
                sig.done.emit()

        self.pool.start(Task())

    def _checkin_done(self):
        self.btn_checkin.setEnabled(True); self.btn_checkin.setText("✓ 签到完成")
        self.refresh_data()

    def toggle_pin(self, on):
        self.setWindowFlag(QtCore.Qt.WindowStaysOnTopHint, on); self.show()

    def toggle_autostart(self):
        startup = os.path.join(os.environ.get("APPDATA", ""),
                               r"Microsoft\Windows\Start Menu\Programs\Startup")
        target = os.path.join(startup, "WorkBuddy签到挂件.bat")
        if self.btn_auto.isChecked():
            try:
                os.makedirs(startup, exist_ok=True)
                with open(target, "w", encoding="gbk") as f:
                    f.write('@echo off\r\nstart "" "%s" "%s"\r\n' %
                            (PY.replace(".exe", "w.exe"), os.path.abspath(__file__)))
            except OSError as e:
                self.btn_auto.setChecked(False)
                QtWidgets.QMessageBox.warning(self, "设置失败", str(e))
        else:
            try:
                if os.path.exists(target):
                    os.remove(target)
            except OSError:
                pass


def main():
    if "--selftest" in sys.argv:
        accs, active = load_accounts()
        print(json.dumps({"active": active, "n": len(accs)}, ensure_ascii=False))
        if accs:
            n = accs[0]["name"]
            print(fetch_balance(n), fetch_status(n), end_state(n))
        return
    app = QtWidgets.QApplication(sys.argv)
    w = Widget(); w.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
