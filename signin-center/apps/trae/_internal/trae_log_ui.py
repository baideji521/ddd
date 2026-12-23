# -*- coding: utf-8 -*-
"""签到日志窗口（对应 WorkBuddy 的 show_logs / _install_log_panel）。

来源：签到日志 / 启动日志 / 中转日志（按天）/ 请求记录（按天）。
可刷新、可切换日期（最近 3 天）、可用记事本打开。
"""
from __future__ import annotations

import os
import sys
import time

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QPlainTextEdit,
                             QPushButton, QVBoxLayout, QWidget)


def _today() -> str:
    return time.strftime("%Y-%m-%d")

BASE = os.path.dirname(os.path.abspath(__file__))
if getattr(sys, "frozen", False):
    BASE = os.path.dirname(sys.executable)
ROOT = os.path.dirname(BASE)
LOGS_DIR = os.path.join(ROOT, "logs")

FILES = {"签到日志": "signin.log", "启动日志": "hook.log"}
# 中转日志按天分文件（relay-YYYY-MM-DD.log / req-YYYY-MM-DD.jsonl），
# 保留 3 天。这里列出来让用户能翻看前几天的记录。
DAILY_STEMS = {"中转日志": ("relay", ".log"),
               "请求记录": ("req", ".jsonl")}


class LogWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("签到日志 · TRAE CN")
        self.resize(760, 470)
        self.setStyleSheet(
            "QWidget{background:#f5f7fa;color:#1f2329;font-size:10pt;}"
            "QPushButton{background:#fff;border:1px solid #e0e4ea;border-radius:6px;"
            "padding:5px 12px;}"
            "QPushButton:hover{background:#eef3ff;border-color:#b9cdf5;}"
            "QComboBox{background:#fff;border:1px solid #e0e4ea;border-radius:6px;"
            "padding:4px 8px;}"
            "QPlainTextEdit{background:#fff;border:1px solid #e8ecf0;border-radius:8px;}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(7)

        bar = QHBoxLayout()
        self.cb = QComboBox()
        self.cb.addItems(list(FILES) + list(DAILY_STEMS))
        self.cb_day = QComboBox()
        self.btn_reload = QPushButton("刷新")
        self.btn_open = QPushButton("用记事本打开")
        bar.addWidget(self.cb)
        bar.addWidget(self.cb_day)
        bar.addWidget(self.btn_reload)
        bar.addWidget(self.btn_open)
        bar.addStretch(1)
        self.lb = QLabel("")
        self.lb.setStyleSheet("color:#8a9099;font-size:9pt;")
        bar.addWidget(self.lb)
        lay.addLayout(bar)

        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setFont(QFont("Consolas", 9))
        lay.addWidget(self.text, 1)

        self.btn_reload.clicked.connect(self.reload)
        self.btn_open.clicked.connect(self.open_external)
        self.cb.currentTextChanged.connect(self._on_source_changed)
        self.cb_day.currentTextChanged.connect(self.reload)
        self._refresh_days()
        self.reload()

    def _on_source_changed(self, _name: str = ""):
        """切换日志来源：先更新日期下拉，再重载。"""
        self._refresh_days()
        self.reload()

    def path(self) -> str:
        name = self.cb.currentText()
        if name in DAILY_STEMS:
            stem, ext = DAILY_STEMS[name]
            day = self.cb_day.currentText() or _today()
            return os.path.join(LOGS_DIR, "%s-%s%s" % (stem, day, ext))
        return os.path.join(LOGS_DIR, FILES.get(name, "signin.log"))

    def _refresh_days(self):
        """列出最近的按天日志文件日期（新的在前）。"""
        name = self.cb.currentText()
        self.cb_day.blockSignals(True)
        self.cb_day.clear()
        if name in DAILY_STEMS:
            stem, ext = DAILY_STEMS[name]
            days = []
            try:
                for f in os.listdir(LOGS_DIR):
                    if f.startswith(stem + "-") and f.endswith(ext):
                        days.append(f[len(stem) + 1:-len(ext)])
            except Exception:
                pass
            self.cb_day.addItems(sorted(days, reverse=True) or [_today()])
            self.cb_day.setVisible(True)
        else:
            self.cb_day.setVisible(False)
        self.cb_day.blockSignals(False)

    def reload(self):
        p = self.path()
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()[-500:]
            self.text.setPlainText("".join(lines) or "(空)")
            self.lb.setText("%s · 最后 500 行" % os.path.basename(p))
            sb = self.text.verticalScrollBar()
            sb.setValue(sb.maximum())
        except FileNotFoundError:
            self.text.setPlainText("(还没有这个日志)")
            self.lb.setText(os.path.basename(p))
        except Exception as exc:
            self.text.setPlainText("读取失败：%s" % exc)

    def open_external(self):
        p = self.path()
        if os.path.exists(p):
            os.startfile(p)


if __name__ == "__main__":
    from PyQt5.QtWidgets import QApplication
    app = QApplication(sys.argv)
    app.setFont(QFont("Microsoft YaHei UI", 10))
    w = LogWindow()
    w.show()
    sys.exit(app.exec_())
