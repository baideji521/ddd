# -*- coding: utf-8 -*-
"""「配置模型」对话框：按账号勾选要暴露的 WorkBuddy 模型 + 设置上下文长度。

写两个地方：
  %USERPROFILE%\\.workbuddy\\models.json   客户端自定义模型（每个账号 × 每个模型一条）
  orch/models_state.json                   每个账号的选择与上下文，供 wb_hook 启动同步用
"""
from __future__ import annotations

import json
import os
import shutil
import time

from PyQt5 import QtCore, QtGui, QtWidgets

import wb_hook as H

DEFAULT_MODELS = list(H.MODELS.keys())


def _badge(tags) -> tuple[str, str] | None:
    """从 tags 里取 'badge:文字:#RRGGBB' 形式的优惠角标，返回 (文字, 颜色)。"""
    if not tags:
        return None
    for t in tags:
        if isinstance(t, str) and t.startswith("badge:"):
            parts = t.split(":")
            if len(parts) >= 3:
                c = parts[2]
                return parts[1], (c if c.startswith("#") else "#" + c)
            return parts[1], None
    return None


def _catalog() -> list[dict]:
    out = []
    try:
        with open(H.CATALOG_PATH, encoding="utf-8") as f:
            cat = json.load(f)
        for m in (cat.get("data") or {}).get("models") or []:
            mid = m.get("id")
            if not mid:
                continue
            if not m.get("maxInputTokens") or not m.get("maxOutputTokens"):
                continue
            out.append({"id": mid, "name": m.get("name") or mid,
                        "ctx": int(m.get("maxInputTokens") or 0),
                        "out": int(m.get("maxOutputTokens") or 0),
                        "credits": m.get("credits") or "",
                        "badge": _badge(m.get("tags"))})
    except Exception:
        pass
    if not out:
        out = [{"id": k, "name": k, "ctx": 1000000, "out": 64000,
                "credits": "", "badge": None} for k in DEFAULT_MODELS]
    return out


def _read_models() -> list:
    try:
        with open(H.MODELS_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else (data.get("models") or [])
    except Exception:
        return []


def _write_models(data: list) -> None:
    os.makedirs(os.path.dirname(H.MODELS_PATH), exist_ok=True)
    if os.path.exists(H.MODELS_PATH):
        shutil.copy2(H.MODELS_PATH,
                     H.MODELS_PATH + ".bak-ui-" + time.strftime("%Y%m%d-%H%M%S"))
    tmp = H.MODELS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, H.MODELS_PATH)


def apply_account(acc: str, model_ids: list[str], ctx: int, write: bool = True) -> int:
    """把某账号的模型集合写成 models.json 条目，返回该账号当前条目数。"""
    data = _read_models()
    prefix = acc + "-"
    managed = {prefix + m for m in _catalog_ids()}
    kept = [e for e in data if not (isinstance(e, dict) and str(e.get("id")) in managed)]
    limits = H.catalog_limits()
    labels = {m["id"]: m["name"] for m in _catalog()}
    for mid in model_ids:
        e = H.gen_entry(acc, mid, labels.get(mid, mid), limits, ctx=ctx)
        kept.append(e)
    if write:
        _write_models(kept)
    return len(model_ids)


_CATALOG_IDS_CACHE = None


def _catalog_ids() -> list[str]:
    global _CATALOG_IDS_CACHE
    if _CATALOG_IDS_CACHE is None:
        _CATALOG_IDS_CACHE = [m["id"] for m in _catalog()]
    return _CATALOG_IDS_CACHE


class ModelConfigDialog(QtWidgets.QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("配置模型 · WorkBuddy 账号")
        self.resize(880, 680)
        self.setWindowFlag(QtCore.Qt.WindowContextHelpButtonHint, False)

        self.accounts = H.account_names()
        self.catalog = _catalog()
        self.state = H.load_model_state()

        root = QtWidgets.QVBoxLayout(self)

        # ── 两个标签页：按账号配置 / 轮询模型 ──
        self.tabs = QtWidgets.QTabWidget()
        self.tab_account = QtWidgets.QWidget()
        self.tab_pool = QtWidgets.QWidget()
        self.tabs.addTab(self.tab_account, "按账号配置")
        self.tabs.addTab(self.tab_pool, "轮询模型")
        root.addWidget(self.tabs, 1)

        self._build_account_tab()
        try:
            import wb_pool_ui
            self._pool_ui = wb_pool_ui.PoolPanel(self.tab_pool, self.accounts,
                                                 self.catalog)
        except Exception as exc:
            lay = QtWidgets.QVBoxLayout(self.tab_pool)
            lay.addWidget(QtWidgets.QLabel("轮询模型页加载失败：%r" % (exc,)))

    # ------------------------------------------------------------------ #
    def _build_account_tab(self) -> None:
        root = QtWidgets.QVBoxLayout(self.tab_account)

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
        self.sp_ctx.setValue(960000)
        top.addWidget(self.sp_ctx)
        root.addLayout(top)

        hint = QtWidgets.QLabel(
            "勾选该账号要暴露给客户端的模型；上下文默认 1M（与 WorkBuddy 面板一致）。"
            "保存后立即写入 models.json，挂件运行期也会按此配置补齐。")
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
        for c, w in ((0, 215), (1, 180), (2, 84), (3, 74), (4, 74), (5, 62)):
            self.list.setColumnWidth(c, w)
        for m in self.catalog:
            it = QtWidgets.QTreeWidgetItem([
                m["name"],
                m["id"],
                m["badge"][0] if m.get("badge") else "",
                "%dK" % (m["ctx"] // 1000),
                "%dK" % (m["out"] // 1000),
                (m.get("credits") or "—").replace(" credits", ""),
            ])
            it.setData(0, QtCore.Qt.UserRole, m["id"])
            it.setFlags(it.flags() | QtCore.Qt.ItemIsUserCheckable)
            it.setCheckState(0, QtCore.Qt.Unchecked)
            for c in (3, 4, 5):
                it.setTextAlignment(c, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            if m.get("badge") and m["badge"][1]:
                it.setForeground(2, QtGui.QBrush(QtGui.QColor(m["badge"][1])))
            elif not m.get("badge"):
                it.setForeground(2, QtGui.QBrush(QtGui.QColor("#c0c0c0")))
            self.list.addTopLevelItem(it)
        root.addWidget(self.list, 1)

        bar = QtWidgets.QHBoxLayout()
        b_def = QtWidgets.QPushButton("恢复默认两个模型")
        b_def.clicked.connect(self._select_default)
        b_all = QtWidgets.QPushButton("应用到所有账号")
        b_all.clicked.connect(self._apply_all)
        bar.addWidget(b_def)
        bar.addWidget(b_all)
        bar.addStretch(1)
        b_cancel = QtWidgets.QPushButton("取消")
        b_cancel.clicked.connect(self.reject)
        b_save = QtWidgets.QPushButton("保存")
        b_save.setDefault(True)
        b_save.clicked.connect(self._save)
        bar.addWidget(b_cancel)
        bar.addWidget(b_save)
        root.addLayout(bar)

        self.status = QtWidgets.QLabel("")
        self.status.setStyleSheet("color:#0a7a3d;")
        root.addWidget(self.status)

        if self.accounts:
            self._load_account(self.accounts[0])

    # ------------------------------------------------------------------ #
    def _checked(self) -> list[str]:
        out = []
        for i in range(self.list.topLevelItemCount()):
            it = self.list.topLevelItem(i)
            if it.checkState(0) == QtCore.Qt.Checked:
                out.append(it.data(0, QtCore.Qt.UserRole))
        return out

    def _set_checked(self, ids: list[str], ctx: int | None = None) -> None:
        ids = set(ids)
        for i in range(self.list.topLevelItemCount()):
            it = self.list.topLevelItem(i)
            it.setCheckState(0, QtCore.Qt.Checked
                             if it.data(0, QtCore.Qt.UserRole) in ids
                             else QtCore.Qt.Unchecked)
        if ctx:
            self.sp_ctx.setValue(int(ctx))

    def _load_account(self, acc: str) -> None:
        if not acc:
            return
        st = (self.state.get("accounts") or {}).get(acc)
        if st:
            self._set_checked(st.get("models") or [], st.get("context"))
            return
        # 没有状态就按 models.json 里已有的条目推断
        data = _read_models()
        ids = [str(e.get("id"))[len(acc) + 1:] for e in data
               if isinstance(e, dict) and str(e.get("id")).startswith(acc + "-")]
        ctx = None
        for e in data:
            if isinstance(e, dict) and str(e.get("id")).startswith(acc + "-"):
                ctx = e.get("maxInputTokens") or ctx
                break
        self._set_checked(ids or DEFAULT_MODELS, ctx or 960000)

    def _select_default(self) -> None:
        self._set_checked(DEFAULT_MODELS, 960000)

    def _apply_all(self) -> None:
        ids = self._checked()
        ctx = self.sp_ctx.value()
        if not ids:
            QtWidgets.QMessageBox.warning(self, "配置模型", "至少要勾选一个模型。")
            return
        for acc in self.accounts:
            apply_account(acc, ids, ctx, write=False)
            self.state.setdefault("accounts", {})[acc] = {"models": ids, "context": ctx}
        H.save_model_state(self.state)
        # 一次性重写：把所有账号的条目统一
        data = _read_models()
        all_managed = {a + "-" + m for a in self.accounts for m in _catalog_ids()}
        kept = [e for e in data if not (isinstance(e, dict) and str(e.get("id")) in all_managed)]
        limits = H.catalog_limits()
        labels = {m["id"]: m["name"] for m in self.catalog}
        for acc in self.accounts:
            for mid in ids:
                kept.append(H.gen_entry(acc, mid, labels.get(mid, mid), limits, ctx=ctx))
        _write_models(kept)
        # 应用到所有账号 = 大批量改动，同样要同步客户端
        try:
            H.sync_opencode()
        except Exception:
            pass
        self.status.setText("已应用到 %d 个账号，每个账号 %d 个模型，上下文 %dK"
                            % (len(self.accounts), len(ids), ctx // 1000))

    def _save(self) -> None:
        acc = self.cb_acc.currentText()
        ids = self._checked()
        ctx = self.sp_ctx.value()
        if not acc:
            return
        self.state.setdefault("accounts", {})[acc] = {"models": ids, "context": ctx}
        H.save_model_state(self.state)
        apply_account(acc, ids, ctx)
        # 2026-12-15：自动同步已停用，保存按钮就是唯一的同步入口
        n = 0
        try:
            n = H.sync_opencode()
        except Exception as exc:
            self.status.setText("已保存，但同步客户端失败：%r" % (exc,))
            return
        self.status.setText("已保存：%s → %d 个模型，上下文 %dK｜已同步 %d 个 provider"
                            % (acc, len(ids), ctx // 1000, n))


def open_dialog(parent=None) -> None:
    dlg = ModelConfigDialog(parent)
    dlg.exec_()
