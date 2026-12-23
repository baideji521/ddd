# -*- coding: utf-8 -*-
"""InfoDialog + 客户端探测 + 网络自检（严格按 widget_qt_orig 反推实现）。

InfoDialog（反推行 156）：
  通用只读信息弹窗；QTextBrowser + 底部「关闭」按钮；set_html / set_text；尺寸 560x380

show_client（反推行 747）：
  标题「客户端探测」
  客户端路径：%s   (runtime / 未找到)
  客户端状态：%s   (✅ 已找到 / ⚠️ 未找到)
  凭据文件：%s     (auth_file)
  当前 UID：%s     (auth_uid / -)
  底部两个按钮：手动指定客户端(set_runtime) / 关闭

net_check / _diag_worker / _show_diag（反推行 796-807）：
  status「正在自检网络…」→ 后台 _diag_worker 调 C.net_diag
  弹窗标题「网络自检」+「复制报告」按钮 +「更新于 %H:%M:%S」
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import time

from PyQt5.QtCore import QEvent, Qt, QTimer, pyqtSignal, QObject
from PyQt5.QtGui import QFont, QIcon
from PyQt5.QtWidgets import (QApplication, QFileDialog, QHBoxLayout,
                             QInputDialog, QLabel, QLineEdit, QMessageBox,
                             QPushButton, QStyle, QTextBrowser,
                             QVBoxLayout, QWidget, QDialog)

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(HERE))

import trae_api as API  # noqa: E402
import trae_names as N  # noqa: E402
import trae_probe as P  # noqa: E402

FONT = "Microsoft YaHei UI"


def app_icon():
    for p in (pathlib.Path(HERE) / "assets" / "trae-signin.ico",
              pathlib.Path(HERE).parent / "assets" / "trae-signin.ico"):
        if p.exists():
            ico = QIcon(str(p))
            if not ico.isNull():
                return ico
    return QApplication.style().standardIcon(QStyle.SP_ComputerIcon)


def html_lines(lines) -> str:
    esc = [str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
           for s in lines]
    return ("<div style='font-family:%s;font-size:10pt;line-height:1.6;'>%s</div>"
            % (FONT, "<br>".join(esc)))


class InfoDialog(QDialog):
    """通用只读信息弹窗（560x380，QTextBrowser + 关闭按钮）。"""

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowIcon(app_icon())
        self.setMinimumSize(560, 380)
        lay = QVBoxLayout(self)
        self.browser = QTextBrowser()
        self.browser.setReadOnly(True)
        lay.addWidget(self.browser)
        row = QHBoxLayout()
        row.addStretch(1)
        close = QPushButton("关闭")
        close.clicked.connect(self.close)
        row.addWidget(close)
        lay.addLayout(row)

    def set_html(self, html):
        self.browser.setHtml(html)

    def set_text(self, text):
        self.browser.setPlainText(text)

    def add_button(self, text, fn):
        """在底部加一个按钮（如「手动指定客户端」「复制报告」）。"""
        row = self.layout().itemAt(1).layout()
        btn = QPushButton(text)
        btn.clicked.connect(fn)
        row.insertWidget(row.count() - 1, btn)
        return btn


# ------------------------------------------------------------------ 客户端探测
def client_info() -> dict:
    trae, _oc = P.detect_client_paths()
    runtime = trae[0] if trae else ""
    # 凭据文件
    auth_file = str(API.ACCOUNTS / (API.load_registry().get("active") or "")
                    / "cloudide.json")
    try:
        uid = N.uid_from_live()
    except Exception:
        uid = ""
    return {"runtime": runtime,
            "runtime_ok": bool(runtime and pathlib.Path(runtime).exists()),
            "auth_file": auth_file if pathlib.Path(auth_file).exists() else "",
            "auth_uid": uid or "-"}


def _client_lines() -> list:
    """探测对话框的正文（刷新时重算，不动对话框本身）。"""
    info = client_info()
    lines = [
        "【TRAE 客户端】",
        "路径：%s" % (info.get("runtime") or "未找到"),
        "状态：%s" % ("✅ 已找到" if info.get("runtime_ok") else "⚠️ 未找到"),
        "凭据文件：%s" % (info.get("auth_file") or "未找到"),
        "当前 UID：%s" % (info.get("auth_uid") or "-"),
    ]
    # Cherry Studio：模型现在的落点，探测必须覆盖它
    cexe = P.cherry_exe()
    hint = (P._load_hints().get("cherry") or "").strip()
    lines.append("")
    lines.append("【Cherry Studio】")
    if cexe:
        src = ("手动指定" if (hint and os.path.normcase(hint) == os.path.normcase(cexe))
               else "自动探测")
        lines.append("路径：%s（%s）" % (cexe, src))
        for c in (os.path.join(os.path.dirname(cexe), "data"),
                  os.path.join(os.environ.get("APPDATA") or "",
                               "CherryStudio", "Data")):
            if c and os.path.isdir(c):
                lines.append("数据目录：%s" % c)
                break
        db = P.cherry_db()
        lines.append("数据库：%s" % ("✅ 已找到" if os.path.isfile(db) else "⚠️ 未找到"))
    else:
        lines.append("路径：未找到")
        lines.append("（点「指定 Cherry Studio」选一次 exe，以后自动记住）")
    return lines


def show_client(parent=None, set_runtime_fn=None):
    d = InfoDialog("客户端探测", parent)

    def refresh():
        d.set_html(html_lines(_client_lines()))

    def pick_cherry():
        path, ok = QFileDialog.getOpenFileName(
            d, "指定 Cherry Studio 可执行文件", os.path.dirname(P.cherry_exe()) or "D:\\",
            "可执行文件 (*.exe);;所有文件 (*)")
        if not ok or not path:
            # 允许手输：文件选择器在某些精简系统上没有
            path, ok = QInputDialog.getText(
                d, "指定 Cherry Studio", "Cherry Studio.exe 完整路径：",
                QLineEdit.Normal, P.cherry_exe())
        if not ok:
            return
        path = (path or "").strip().strip('"')
        if not path:
            return
        if not os.path.isfile(path):
            QMessageBox.warning(d, "错误", "文件不存在：%s" % path)
            return
        P.save_hint("cherry", path)
        refresh()

    refresh()
    if set_runtime_fn:
        d.add_button("指定 TRAE 客户端", set_runtime_fn)
    d.add_button("指定 Cherry Studio", pick_cherry)
    d.add_button("重新探测", refresh)
    d.exec_()
    return d


# ------------------------------------------------------------------ 网络自检
def net_diag() -> str:
    """后台自检：TRAE 协议连通性 + 中转 + 各账号（纯读取，不签到）。"""
    return P.probe_report()


def show_diag(parent=None, text=""):
    d = InfoDialog("网络自检", parent)
    d.set_text(text)
    t = QLabel("更新于 " + time.strftime("%H:%M:%S"))
    t.setStyleSheet("color:#8a9099;font-size:9pt;")
    d.layout().insertWidget(1, t)

    def copy():
        QApplication.clipboard().setText(d.browser.toPlainText())

    d.add_button("复制报告", copy)
    d.exec_()
    return d


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setFont(QFont(FONT, 10))
    if "--client" in sys.argv:
        show_client()
    else:
        show_diag(text=net_diag())
