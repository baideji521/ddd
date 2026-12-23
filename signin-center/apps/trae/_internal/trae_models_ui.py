# -*- coding: utf-8 -*-
"""「配置模型」对话框（1:1 对齐 WorkBuddy 的 wb_models_ui.py）。

表格列：模型 / ID / 标签 / 上下文 / 输出 / 倍率
按账号勾选要暴露给 Cherry Studio 的模型，可设上下文长度、应用到所有账号、恢复默认。
保存后：写 accounts/opencode_models.json + accounts/model_state.json，并同步 Cherry Studio。
"""
from __future__ import annotations

import json
import pathlib
import sys

from PyQt5 import QtCore, QtGui, QtWidgets

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(HERE))

import trae_api as API  # noqa: E402
import trae_models as M  # noqa: E402
import install_opencode as IO  # noqa: E402

STATE_PATH = API.ACCOUNTS / "model_state.json"
DEFAULT_IDS = ["Kuka-T", "deepseek-v4.1-flash"]
DEFAULT_CTX = 1000000


# ------------------------------------------------------------------ 状态
def load_state() -> dict:
    try:
        d = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            d.setdefault("accounts", {})
            return d
    except Exception:
        pass
    return {"version": 1, "accounts": {}}


def save_state(st: dict) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(STATE_PATH)


def apply_account(acc: str, ids: list, ctx: int, st: dict | None = None) -> int:
    """记录某账号的选择（写 model_state.json）。"""
    st = st if st is not None else load_state()
    st.setdefault("accounts", {})[acc] = {"models": list(ids), "context": int(ctx)}
    save_state(st)
    return len(ids)


def sync_to_opencode(port: int = 8480) -> dict:
    """按每账号勾选写进 Cherry Studio（一个账号一个 provider）。"""
    return IO.install(port)


# ------------------------------------------------------------------ 对话框
class ModelsDialog(QtWidgets.QDialog):
    def __init__(self, port: int = 8480, parent=None):
        super().__init__(parent)
        self.port = port
        self.setWindowTitle("配置模型 · TRAE CN")
        self.resize(880, 640)
        self.setWindowFlag(QtCore.Qt.WindowContextHelpButtonHint, False)

        self.accounts = API.account_names() or ["default"]
        self.catalog = M.MODELS
        # 2026-12-14：配置模型时先检测客户端真实模型配置（state.vscdb），
        # 能读到就用客户端的 ctx/倍率/免费覆盖快照表；读不到保持原行为。
        self._live_n = 0
        try:
            import trae_modelinfo as MI
            info = MI.read() or {}
        except Exception:
            info = {}
        if info:
            merged = []
            for m in self.catalog:
                li = info.get(m["id"]) or {}
                mm = dict(m)
                hit = False
                if li.get("ctx"):
                    mm["ctx"] = int(li["ctx"]); hit = True
                if li.get("out"):
                    mm["out"] = int(li["out"]); hit = True
                if li.get("rate") is not None:
                    mm["rate"] = li["rate"]; hit = True
                if "free" in li:
                    mm["free"] = bool(li["free"]); hit = True
                if li.get("name"):
                    mm["name"] = li["name"]; hit = True
                if hit:
                    self._live_n += 1
                merged.append(mm)
            self.catalog = merged
        self.state = load_state()

        # 2026-12-15：改成两页标签（按账号配置 / 轮询模型），
        # 跟 WorkBuddy、千问两个挂件的「配置模型」一致。
        outer = QtWidgets.QVBoxLayout(self)
        self.tabs = QtWidgets.QTabWidget()
        self.tab_acc = QtWidgets.QWidget()
        self.tab_pool = QtWidgets.QWidget()
        self.tabs.addTab(self.tab_acc, "按账号配置")
        self.tabs.addTab(self.tab_pool, "轮询模型")
        outer.addWidget(self.tabs, 1)
        root = QtWidgets.QVBoxLayout(self.tab_acc)

        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("账号"))
        self.cb_acc = QtWidgets.QComboBox()
        self.cb_acc.addItems(self.accounts)
        self.cb_acc.currentTextChanged.connect(self._load_account)
        top.addWidget(self.cb_acc, 1)
        top.addSpacing(12)
        top.addWidget(QtWidgets.QLabel("上下文"))
        self.sp_ctx = QtWidgets.QSpinBox()
        self.sp_ctx.setRange(32000, 2000000)
        self.sp_ctx.setSingleStep(10000)
        self.sp_ctx.setSuffix(" tokens")
        self.sp_ctx.setValue(DEFAULT_CTX)
        top.addWidget(self.sp_ctx)
        root.addLayout(top)

        hint = QtWidgets.QLabel(
            "勾选要暴露给 Cherry Studio 的模型；倍率越低越省额度，「限时免费」不扣分。"
            "每个账号写一个独立 provider（trae<账号>），选几个就写几个，改完自动同步。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#666;")
        root.addWidget(hint)

        self.list = QtWidgets.QTreeWidget()
        self.list.setHeaderLabels(["模型", "ID", "标签", "上下文", "输出", "倍率"])
        self.list.setRootIsDecorated(False)
        self.list.setAlternatingRowColors(True)
        self.list.setUniformRowHeights(True)
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.list.setAllColumnsShowFocus(True)
        hdr = self.list.header()
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QtWidgets.QHeaderView.Interactive)
        hdr.setSectionResizeMode(1, QtWidgets.QHeaderView.Interactive)
        for c, w in ((0, 240), (1, 220), (2, 90), (3, 80), (4, 80), (5, 70)):
            self.list.setColumnWidth(c, w)
        self._fill()
        root.addWidget(self.list, 1)

        bar = QtWidgets.QHBoxLayout()
        b_def = QtWidgets.QPushButton("恢复默认两个模型")
        b_def.clicked.connect(self._select_default)
        b_all = QtWidgets.QPushButton("应用到所有账号")
        b_all.clicked.connect(self._apply_all)
        b_free = QtWidgets.QPushButton("只选免费")
        b_free.clicked.connect(self._select_free)
        for b in (b_def, b_all, b_free):
            bar.addWidget(b)
        bar.addStretch(1)
        b_cancel = QtWidgets.QPushButton("取消")
        b_cancel.clicked.connect(self.reject)
        b_save = QtWidgets.QPushButton("保存并同步")
        b_save.setDefault(True)
        b_save.setStyleSheet(
            "QPushButton{background:#2E6BE6;color:#fff;border:none;font-weight:bold;"
            "border-radius:8px;padding:6px 16px;}")
        b_save.clicked.connect(self._save)
        bar.addWidget(b_cancel)
        bar.addWidget(b_save)
        root.addLayout(bar)

        self.status = QtWidgets.QLabel("")
        self.status.setStyleSheet("color:#0a7a3d;")
        root.addWidget(self.status)

        if self.accounts:
            self._load_account(self.accounts[0])

        # 轮询模型页
        self._build_pool_tab()

    # ---------- 轮询模型标签页
    def _build_pool_tab(self):
        try:
            import trae_pool_ui as POOLUI
            names = list(self.accounts or [])
            self.pool_panel = POOLUI.PoolPanel(self.tab_pool, names)
            pl = QtWidgets.QVBoxLayout(self.tab_pool)
            pl.setContentsMargins(0, 0, 0, 0)
            pl.addWidget(self.pool_panel)
        except Exception as _e:
            pl = QtWidgets.QVBoxLayout(self.tab_pool)
            pl.addWidget(QtWidgets.QLabel("轮询模型页载入失败：%r" % (_e,)))

    # ---------- 表格
    def _fill(self):
        for m in self.catalog:
            rate = m.get("rate")
            if rate is None:
                tag, rate_txt = "自动", "—"
            elif m.get("free") or rate == 0:
                tag, rate_txt = "限时免费", "0.00x"
            else:
                tag, rate_txt = "", "%.2fx" % rate
            it = QtWidgets.QTreeWidgetItem([
                m["name"], m["id"], tag,
                "%dK" % ((m.get("ctx") or 0) // 1000),
                "64K", rate_txt])
            it.setData(0, QtCore.Qt.UserRole, m["id"])
            it.setFlags(it.flags() | QtCore.Qt.ItemIsUserCheckable)
            it.setCheckState(0, QtCore.Qt.Unchecked)
            for c in (3, 4, 5):
                it.setTextAlignment(c, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            if tag == "限时免费":
                it.setForeground(2, QtGui.QBrush(QtGui.QColor("#11B76A")))
            else:
                it.setForeground(2, QtGui.QBrush(QtGui.QColor("#c0c0c0")))
            self.list.addTopLevelItem(it)

    def _checked(self) -> list:
        out = []
        for i in range(self.list.topLevelItemCount()):
            it = self.list.topLevelItem(i)
            if it.checkState(0) == QtCore.Qt.Checked:
                out.append(it.data(0, QtCore.Qt.UserRole))
        return out

    def _set_checked(self, ids, ctx=None):
        ids = set(ids or [])
        for i in range(self.list.topLevelItemCount()):
            it = self.list.topLevelItem(i)
            ok = it.data(0, QtCore.Qt.UserRole) in ids
            it.setCheckState(0, QtCore.Qt.Checked if ok else QtCore.Qt.Unchecked)
        if ctx:
            self.sp_ctx.setValue(int(ctx))

    # ---------- 账号切换
    def _load_account(self, acc):
        if not acc:
            return
        val = (self.state.get("accounts") or {}).get(acc)
        if val:
            self._set_checked(val.get("models") or [], val.get("context"))
            return
        self._set_checked([m for m in DEFAULT_IDS if M.by_id(m)], DEFAULT_CTX)

    def _select_default(self):
        self._set_checked(DEFAULT_IDS, DEFAULT_CTX)

    def _select_free(self):
        free = [m["id"] for m in self.catalog
                if m.get("free") or m.get("rate") == 0]
        self._set_checked(free)
        self.status.setText("已选中 %d 个免费模型" % len(free))

    def _apply_all(self):
        ids = self._checked()
        ctx = self.sp_ctx.value()
        if not ids:
            QtWidgets.QMessageBox.warning(self, "配置模型", "至少要勾选一个模型。")
            return
        for acc in self.accounts:
            apply_account(acc, ids, ctx, self.state)
        self.status.setText("已应用到 %d 个账号，每个 %d 个模型，上下文 %dK"
                            % (len(self.accounts), len(ids), ctx // 1000))
        try:
            sync_to_opencode(self.port)
        except Exception as exc:
            self.status.setText("已应用，但同步 CherryStudio 失败：%s" % exc)

    def _open_pool(self):
        """打开轮询模型面板（跨账号池）。"""
        try:
            import trae_pool_ui
            dlg = QtWidgets.QDialog(self)
            dlg.setWindowTitle("TRAE · 轮询模型")
            dlg.resize(880, 620)
            lay = QtWidgets.QVBoxLayout(dlg)
            panel = trae_pool_ui.PoolPanel(dlg, self.accounts)
            lay.addWidget(panel)
            dlg.exec_()
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "轮询模型", str(exc))

    def _save(self):
        acc = self.cb_acc.currentText()
        ids = self._checked()
        ctx = self.sp_ctx.value()
        if not acc:
            return
        if not ids:
            QtWidgets.QMessageBox.warning(self, "配置模型", "至少要勾选一个模型。")
            return
        apply_account(acc, ids, ctx, self.state)
        try:
            r = sync_to_opencode(self.port)
            self.status.setText("已保存：%s → %d 个模型，上下文 %dK；CherryStudio 已写入 %d 个账号"
                                % (acc, len(ids), ctx // 1000,
                                   len(r.get("providers") or [])))
            QtWidgets.QMessageBox.information(
                self, "已保存",
                "模型 %d 个已写入 Cherry Studio。\n重开一次 Cherry Studio 就能看到。"
                % r.get("models", len(ids)))
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "同步失败", str(exc))


def open_dialog(parent=None, port: int = 8480):
    dlg = ModelsDialog(port, parent)
    dlg.exec_()
    return dlg


def show(port: int = 8480):
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    dlg = ModelsDialog(port)
    dlg.exec_()
    return dlg


if __name__ == "__main__":
    show()
