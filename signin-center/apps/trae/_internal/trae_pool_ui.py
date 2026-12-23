# -*- coding: utf-8 -*-
"""TRAE「配置模型 → 轮询模型」页。

TRAE 轮询模型：跨账号遍历某个模型，一个号用到上限或上游限额再换下一个。不换模型。

排序方式与轮询位置都有记忆（qwenwork_pool 持久化），
不再每日重置（长期累积）；点格子上的「钉这里」手动钉游标，
点「保存并同步」才推到 Cherry Studio。所有 IO 后台化，不卡 GUI。
"""
from __future__ import annotations

import os
import sys

from PyQt5 import QtCore, QtGui, QtWidgets

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

try:
    import trae_pool as P
except Exception as _e:
    P = None
    _IMPORT_ERR = _e


# ---------------------------------------------------------------- design tokens
# 2026-12-15 UI 优化（与 work 侧 wb_pool_ui 同一套）：4px 网格 / 颜色 token /
# 交互控件四态（default-hover-pressed-disabled）。
T = {
    "primary":      "#2f6fed",
    "primary_soft": "#eef3ff",
    "danger":       "#c62828",
    "danger_soft":  "#fde8e8",
    "warn":         "#e37318",
    "ok":           "#2e7d32",
    "muted":        "#6b7280",
    "faint":        "#8a9099",
    "line":         "#e8ecf0",
    "line_strong":  "#d0d7e2",
    "surface":      "#ffffff",
    "surface_alt":  "#f7f8fa",
    "btn_border":   "#c5cbd6",
    "text":         "#1f2937",
}
FS = {"xs": "7pt", "sm": "8pt", "md": "9pt", "lg": "10pt"}
SP = {"xs": 4, "sm": 8, "md": 12, "lg": 16}      # 4px grid
RAD = {"sm": 3, "md": 5, "lg": 8}


def _btn_qss(color: str, hover_bg: str, *, bold: bool = False) -> str:
    """小按钮的四态样式（default / hover / pressed / disabled）。"""
    return (
        "QPushButton{font-size:%s;padding:2px 8px;border-radius:%dpx;"
        "border:1px solid %s;color:%s;background:%s;%s}"
        "QPushButton:hover{background:%s;border-color:%s;}"
        "QPushButton:pressed{background:%s;}"
        "QPushButton:disabled{color:%s;border-color:%s;background:%s;}"
        % (FS["sm"], RAD["sm"], T["btn_border"], color, T["surface"],
           "font-weight:bold;" if bold else "",
           hover_bg, color, hover_bg, T["faint"], T["line"], T["surface_alt"])
    )



class PoolPanel(QtWidgets.QWidget):
    def __init__(self, parent, accounts: list):
        super().__init__(parent)
        self.accounts = list(accounts or [])
        self._prog_busy = False
        self._bal_cache = None
        self._build()
        self.reload()

    # ------------------------------------------------------------ UI
    def _build(self):
        lay = QtWidgets.QVBoxLayout(self)

        if P is None:
            lay.addWidget(QtWidgets.QLabel("轮询模块载入失败：%r" % (_IMPORT_ERR,)))
            return

        head = QtWidgets.QHBoxLayout()
        self.chk_enable = QtWidgets.QCheckBox("启用轮询")
        self.chk_enable.toggled.connect(self._save_cfg)
        head.addWidget(self.chk_enable)

        head.addSpacing(16)
        head.addWidget(QtWidgets.QLabel("每账号上限"))
        self.sp_limit = QtWidgets.QSpinBox()
        self.sp_limit.setRange(1, 1000000)
        self.sp_limit.setSingleStep(50)
        self.sp_limit.setValue(500)
        self.sp_limit.setSuffix(" 次")
        self.sp_limit.valueChanged.connect(self._save_cfg)
        head.addWidget(self.sp_limit)

        head.addSpacing(16)
        head.addWidget(QtWidgets.QLabel("自动重置"))
        self.lb_reset = QtWidgets.QLabel("已关闭（长期累积）")
        self.lb_reset.setStyleSheet("color:%s;font-weight:bold;" % T["ok"])
        head.addWidget(self.lb_reset)
        head.addStretch(1)

        b_ref = QtWidgets.QPushButton("刷新")
        b_ref.clicked.connect(self.reload)
        b_reset = QtWidgets.QPushButton("重置全部（清零+回队首）")
        b_reset.clicked.connect(self._reset)
        b_save = QtWidgets.QPushButton("保存并同步")
        b_save.setDefault(True)
        b_save.setStyleSheet("QPushButton{font-weight:bold;}")
        b_save.setToolTip("点这个才会把轮询模型推给 Cherry Studio\n"
                          "（2026-12-15 起后台自动同步已关）")
        b_save.clicked.connect(self._save_and_sync)
        head.addWidget(b_ref)
        head.addWidget(b_save)
        head.addWidget(b_reset)
        lay.addLayout(head)

        tip = QtWidgets.QLabel(
            "勾选要参与轮询的模型，再点「保存并同步」才会写进 Cherry Studio。\n"
            "选中「轮询模型_<模型>」就按下方账号顺序遍历：钉死当前号，用满上限或被上游限额才换下一个。\n"
            "• 不再每天 08:00 重置 —— 关软件、重启、跨天都从当前游标继续。\n"
            "• 点账号格子上的「钉这里」可把该模型直接钉到那个号。\n"
            "• 走完一整轮且都超限就停住；点「重置全部」才清零回队首。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#666;")
        lay.addWidget(tip)

        body = QtWidgets.QHBoxLayout()
        # 左：模型多选
        left = QtWidgets.QVBoxLayout()
        left.addWidget(QtWidgets.QLabel("参与轮询的模型（可多选）"))
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(["模型", "ID", "消耗"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setColumnWidth(0, 190)
        self.tree.setColumnWidth(1, 170)
        self.tree.setColumnWidth(2, 60)
        self.tree.itemChanged.connect(self._on_model_check)
        left.addWidget(self.tree, 1)
        body.addLayout(left, 3)

        # 右：账号顺序 + 排序
        right = QtWidgets.QVBoxLayout()
        right.addWidget(QtWidgets.QLabel("账号调用顺序（决定遍历先后，会保存）"))
        sbar = QtWidgets.QHBoxLayout()
        self.cb_sort = QtWidgets.QComboBox()
        self.cb_sort.addItem("余额少的先", "bal_asc")
        self.cb_sort.addItem("余额多的先", "bal_desc")
        self.cb_sort.addItem("按账号号段", "name")
        self.cb_sort.setMinimumWidth(110)
        sbar.addWidget(self.cb_sort)
        b_apply = QtWidgets.QPushButton("套用排序")
        b_apply.setFixedWidth(72)
        b_apply.clicked.connect(self._apply_sort)
        sbar.addWidget(b_apply)
        sbar.addStretch(1)
        right.addLayout(sbar)

        self.lst = QtWidgets.QListWidget()
        self.lst.setDragDropMode(QtWidgets.QAbstractItemView.InternalMove)
        self.lst.model().rowsMoved.connect(self._on_order_changed)
        right.addWidget(self.lst, 1)
        rb = QtWidgets.QHBoxLayout()
        b_up = QtWidgets.QPushButton("上移")
        b_dn = QtWidgets.QPushButton("下移")
        b_up.clicked.connect(lambda: self._move(-1))
        b_dn.clicked.connect(lambda: self._move(1))
        rb.addWidget(b_up)
        rb.addWidget(b_dn)
        rb.addStretch(1)
        right.addLayout(rb)
        body.addLayout(right, 2)
        lay.addLayout(body, 1)

        # 进度区：每个模型独立卡片（可滚动）
        prog_box = QtWidgets.QGroupBox("轮询进度（每个模型独立）")
        pb = QtWidgets.QVBoxLayout(prog_box)
        pb.setContentsMargins(6, 6, 6, 6)
        self.prog_scroll = QtWidgets.QScrollArea()
        self.prog_scroll.setWidgetResizable(True)
        self.prog_scroll.setMinimumHeight(170)
        self.prog_scroll.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                                       QtWidgets.QSizePolicy.Expanding)
        self.prog_scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        self.prog_scroll.setStyleSheet("QScrollArea{border:none;background:transparent;}")
        self.prog_host = QtWidgets.QWidget()
        self.prog_lay = QtWidgets.QVBoxLayout(self.prog_host)
        self.prog_lay.setContentsMargins(0, 0, 4, 0)
        self.prog_lay.setSpacing(6)
        self.prog_lay.addStretch(1)
        self.prog_scroll.setWidget(self.prog_host)
        pb.addWidget(self.prog_scroll)
        lay.addWidget(prog_box, 3)

        self.status = QtWidgets.QLabel("")
        self.status.setStyleSheet("color:%s;" % T["ok"])
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self._refresh_progress)
        self.timer.start(3000)

    # ------------------------------------------------------------ 载入
    def reload(self):
        if P is None:
            return
        cfg = P.load_config()
        self.chk_enable.blockSignals(True)
        self.chk_enable.setChecked(bool(cfg.get("enabled")))
        self.chk_enable.blockSignals(False)

        self.sp_limit.blockSignals(True)
        self.sp_limit.setValue(int(cfg.get("per_account_limit") or 500))
        self.sp_limit.blockSignals(False)

        self.cb_sort.blockSignals(True)
        sk = cfg.get("sort_key") or "bal_asc"
        si = self.cb_sort.findData(sk)
        self.cb_sort.setCurrentIndex(si if si >= 0 else 0)
        self.cb_sort.blockSignals(False)

        chosen = set(cfg.get("models") or [])
        self.tree.blockSignals(True)
        self.tree.clear()
        models = []
        try:
            import trae_models as _TM
            for m in _TM.MODELS:
                mid = m.get("id")
                if mid:
                    rate = m.get("rate")
                    cost = "免费" if (m.get("free") or rate == 0) else (
                        "%.2fx" % rate if rate is not None else "-")
                    models.append((mid, m.get("name") or mid, cost))
        except Exception:
            models = [(m, m, "") for m in chosen]
        self._models = models
        for mid, name, cost in models:
            it = QtWidgets.QTreeWidgetItem([name, mid, cost or "—"])
            it.setData(0, QtCore.Qt.UserRole, mid)
            it.setFlags(it.flags() | QtCore.Qt.ItemIsUserCheckable)
            it.setCheckState(0, QtCore.Qt.Checked if mid in chosen
                             else QtCore.Qt.Unchecked)
            self.tree.addTopLevelItem(it)
        self.tree.blockSignals(False)

        order = P.effective_order(cfg, self.accounts)
        self.lst.blockSignals(True)
        self.lst.clear()
        for a in order:
            self.lst.addItem(a)
        self.lst.blockSignals(False)

        self._refresh_progress()

    # ------------------------------------------------------------ 交互
    def _checked_models(self) -> list:
        out = []
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            if it.checkState(0) == QtCore.Qt.Checked:
                out.append(it.data(0, QtCore.Qt.UserRole))
        return out

    def _current_order(self) -> list:
        return [self.lst.item(i).text() for i in range(self.lst.count())]

    def _save_cfg(self, *_):
        """只把当前勾选/顺序写到本地 pool_config.json（不再自动推 Cherry）。"""
        if P is None:
            return
        cfg = P.load_config()
        cfg["enabled"] = self.chk_enable.isChecked()
        cfg["per_account_limit"] = int(self.sp_limit.value())
        cfg["mode"] = "fill"
        cfg["sort_key"] = self.cb_sort.currentData() or "bal_asc"
        cfg["models"] = self._checked_models()
        cfg["order"] = self._current_order()
        P.save_config(cfg)
        self.status.setText("已保存（点「保存并同步」才推到 Cherry Studio）")
        QtCore.QTimer.singleShot(300, self._refresh_progress)

    def _save_and_sync(self, *_):
        """保存配置 + 推给 Cherry Studio（唯一的同步入口）。"""
        if P is None:
            return
        self._save_cfg()
        self.status.setText("正在同步到 Cherry Studio…")
        self._schedule_oc_sync()

    def _schedule_oc_sync(self):
        """后台同步 OpenCode（防抖），不卡界面。"""
        if getattr(self, "_oc_timer", None) is None:
            self._oc_timer = QtCore.QTimer(self)
            self._oc_timer.setSingleShot(True)
            self._oc_timer.timeout.connect(self._run_oc_sync)
        self._oc_timer.start(800)

    def _run_oc_sync(self):
        import threading

        def work():
            try:
                # TRAE 的轮询模型直接由 relay 的 /v1/models 暴露，
                # 不需要写 Cherry（客户端用 127.0.0.1:8480 的 provider 就行）。
                # 这里只做一件事：通知 relay 重读配置（它每次都读盘，无需操作）。
                cfg = P.load_config()
                msg = "已保存配置（轮询模型由 relay 直接提供，无需写客户端）"
            except Exception as exc:
                msg = "保存失败：%s" % exc
            try:
                QtCore.QMetaObject.invokeMethod(
                    self, "_oc_done", QtCore.Qt.QueuedConnection,
                    QtCore.Q_ARG(str, msg))
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    @QtCore.pyqtSlot(str)
    def _oc_done(self, msg):
        self.status.setText(msg)

    def _on_model_check(self, *_):
        self._save_cfg()

    def _on_order_changed(self, *_):
        self._save_cfg()

    def _move(self, delta):
        i = self.lst.currentRow()
        j = i + delta
        if i < 0 or not (0 <= j < self.lst.count()):
            return
        it = self.lst.takeItem(i)
        self.lst.insertItem(j, it)
        self.lst.setCurrentRow(j)
        self._save_cfg()

    def _account_balances(self) -> dict:
        import json as _json
        import time
        now = time.time()
        cache = getattr(self, "_bal_cache", None)
        if cache and now - cache[0] < 3:
            return dict(cache[1])
        out = {}
        try:
            p = os.path.join(HERE, "data", "credits.json")
            if os.path.isfile(p):
                d = _json.load(open(p, encoding="utf-8")) or {}
                for k, v in (d.get("last") or {}).items():
                    try:
                        out[str(k)] = float(v)
                    except (TypeError, ValueError):
                        pass
        except Exception:
            pass
        self._bal_cache = (now, dict(out))
        return out

    def _apply_sort(self):
        key = self.cb_sort.currentData()
        cur = self._current_order()
        if key in ("bal_asc", "bal_desc"):
            bal = self._account_balances()
            known = [a for a in cur if a in bal]
            unknown = [a for a in cur if a not in bal]
            known.sort(key=lambda a: bal[a], reverse=(key == "bal_desc"))
            cur = known + unknown
        else:
            cur.sort(key=lambda a: a)
        self.lst.blockSignals(True)
        self.lst.clear()
        for a in cur:
            self.lst.addItem(a)
        self.lst.blockSignals(False)

        cfg = P.load_config()
        cfg["sort_key"] = key
        cfg["order"] = cur
        P.save_config(cfg)
        P.reset_position(cur)     # 排序后从新顺序第一个开始（不清次数）
        self.status.setText("已%s并记住排序" % self.cb_sort.currentText())
        self._refresh_progress()

    def _reset(self):
        if QtWidgets.QMessageBox.question(
                self, "重置",
                "把所有轮询模型的累计次数、耗尽标记和游标全部清零，回到队首重新开始？",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No) \
                != QtWidgets.QMessageBox.Yes:
            return
        P.reset()
        self._refresh_progress()
        self.status.setText("已重置：次数清零，游标回到队首")

    def _reset_one(self, model: str):
        """只重置一个轮询模型（卡片右上角「重置此模型」）。"""
        if P is None:
            return
        if QtWidgets.QMessageBox.question(
                self, "重置此模型",
                "只把「轮询模型_%s」的次数、耗尽标记和游标清零，回到队首？\n"
                "（其它轮询模型不受影响）" % model,
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
            return
        try:
            P.reset([model])
        except Exception as exc:
            self.status.setText("重置失败：%r" % (exc,))
            return
        self._refresh_progress()
        self.status.setText("已重置「轮询模型_%s」" % model)

    def _set_cursor(self, model: str, account: str):
        """把某个轮询模型的游标钉到指定账号。"""
        if P is None:
            return
        try:
            order = self._current_order()
            P.set_cursor(model, account, None, order or None)
        except Exception as exc:
            self.status.setText("设置游标失败：%r" % (exc,))
            return
        self.status.setText("已把「轮询模型_%s」的游标钉到 %s" % (model, account))
        self._refresh_progress()

    # ------------------------------------------------------------ 进度
    def _clear_prog(self):
        while self.prog_lay.count() > 1:
            it = self.prog_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()

    def _refresh_progress(self):
        if P is None or getattr(self, "_prog_busy", False):
            return
        self._prog_busy = True
        import threading

        def work():
            try:
                s = P.summary(None, self.accounts)
            except Exception:
                s = None
            try:
                QtCore.QMetaObject.invokeMethod(
                    self, "_render_progress", QtCore.Qt.QueuedConnection,
                    QtCore.Q_ARG(object, s))
            except Exception:
                self._prog_busy = False

        threading.Thread(target=work, daemon=True).start()

    @QtCore.pyqtSlot(object)
    def _render_progress(self, s):
        self._prog_busy = False
        if not s:
            return
        secs = s.get("seconds_to_reset")
        if s.get("auto_reset", False) and secs and secs > 0:
            self.lb_reset.setText("08:00（还有 %d 小时 %d 分）"
                                  % (secs // 3600, (secs % 3600) // 60))
        else:
            self.lb_reset.setText("已关闭（长期累积）")
        self._clear_prog()
        models = s.get("models") or []
        if not models:
            lb = QtWidgets.QLabel("还没有选择轮询模型。在上方勾选后会出现在这里。")
            lb.setStyleSheet("color:#888;padding:10px;")
            self.prog_lay.insertWidget(0, lb)
            return
        for m in models:
            self.prog_lay.insertWidget(self.prog_lay.count() - 1,
                                       self._make_model_card(m))

    def _make_model_card(self, m) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setStyleSheet("QFrame{background:%s;border:1px solid %s;"
                           "border-radius:%dpx;}" % (T["surface"], T["line"], RAD["lg"]))
        card.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                           QtWidgets.QSizePolicy.Preferred)
        v = QtWidgets.QVBoxLayout(card)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(5)

        h = QtWidgets.QHBoxLayout()
        name = QtWidgets.QLabel(m["label"])
        f = name.font(); f.setBold(True); name.setFont(f)
        name.setSizePolicy(QtWidgets.QSizePolicy.Preferred,
                           QtWidgets.QSizePolicy.Preferred)
        name.setMinimumWidth(80)
        name.setToolTip(m["label"])
        h.addWidget(name)
        tot = QtWidgets.QLabel("今日 %d 次" % m["total"])
        tot.setStyleSheet("color:%s;font-size:%s;" % (T["muted"], FS["md"]))
        h.addWidget(tot)
        cur = next((r["account"] for r in m["rows"] if r["current"]), "")
        if cur:
            b = QtWidgets.QLabel("  当前 → %s" % cur)
            b.setStyleSheet("color:%s;font-weight:bold;font-size:%s;" % (T["primary"], FS["md"]))
            h.addWidget(b)
        elif m["all_exhausted"]:
            b = QtWidgets.QLabel("  今日已全部跑完")
            b.setStyleSheet("color:%s;font-weight:bold;font-size:%s;" % (T["danger"], FS["md"]))
            h.addWidget(b)
        h.addStretch(1)
        b_rst_one = QtWidgets.QPushButton("重置此模型")
        b_rst_one.setFixedHeight(22)
        b_rst_one.setStyleSheet(_btn_qss(T["danger"], T["danger_soft"]))
        b_rst_one.setToolTip("只重置「%s」：次数清零、耗尽标记清空、游标回队首"
                             % m["label"])
        b_rst_one.clicked.connect(
            lambda _=False, mm=m["model"]: self._reset_one(mm))
        h.addWidget(b_rst_one)
        v.addLayout(h)

        row = QtWidgets.QHBoxLayout()
        row.setSpacing(4)
        for r in m["rows"]:
            used, limit = r["used"], m["limit"]
            pct = min(100.0, (used / limit * 100.0) if limit else 0.0)
            if r.get("quota_dead"):
                color, tag = T["danger"], "⛔"
            elif r["exhausted"]:
                color, tag = T["danger"], "满"
            elif r["current"]:
                color, tag = T["primary"], "▶"
            elif used:
                color, tag = T["warn"], ""
            else:
                color, tag = T["faint"], ""

            cell = QtWidgets.QFrame()
            cell.setStyleSheet("QFrame{background:%s;border-radius:%dpx;}"
                               % (T["primary_soft"] if r["current"] else T["surface_alt"], RAD["md"]))
            cv = QtWidgets.QVBoxLayout(cell)
            cv.setContentsMargins(6, 4, 6, 4)
            cv.setSpacing(1)
            t1 = QtWidgets.QLabel("%s%s" % (tag, r["account"]))
            t1.setStyleSheet("color:%s;font-size:%s;%s"
                             % (color, FS["md"], "font-weight:bold;" if r["current"] else ""))
            cv.addWidget(t1)
            t2 = QtWidgets.QLabel("%d/%d" % (used, limit))
            t2.setStyleSheet("color:%s;font-size:%s;" % (color, FS["sm"]))
            cv.addWidget(t2)
            bar = QtWidgets.QProgressBar()
            bar.setRange(0, 100); bar.setValue(int(pct))
            bar.setTextVisible(False); bar.setFixedHeight(4)
            bar.setStyleSheet(
                "QProgressBar{background:%s;border:none;border-radius:2px;}"
                "QProgressBar::chunk{background:%s;border-radius:2px;}"
                % (T["line"], color))
            cv.addWidget(bar)
            is_cur_cursor = bool(r.get("cursor"))
            if is_cur_cursor:
                cur_badge = QtWidgets.QLabel("游标")
                cur_badge.setStyleSheet(
                    "color:%s;font-size:%s;font-weight:bold;" % (T["primary"], FS["xs"]))
                cv.addWidget(cur_badge)
            b_cur = QtWidgets.QPushButton("钉这里" if not is_cur_cursor else "已钉住")
            b_cur.setFixedHeight(18)
            b_cur.setMinimumWidth(0)
            b_cur.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                                QtWidgets.QSizePolicy.Fixed)
            b_cur.setStyleSheet(
                _btn_qss(T["primary"] if not is_cur_cursor else T["faint"],
                         T["primary_soft"] if not is_cur_cursor else T["surface_alt"]))
            b_cur.setToolTip("把「%s」的游标钉到账号 %s\n（立刻生效）"
                             % (m["label"], r["account"]))
            b_cur.clicked.connect(
                lambda _=False, mm=m["model"], aa=r["account"]:
                self._set_cursor(mm, aa))
            cv.addWidget(b_cur)
            if r.get("quota_dead"):
                cell.setToolTip("%s\n上游额度已耗尽\n%s"
                                % (r["account"], r.get("quota_reason") or ""))
            elif r["exhausted"]:
                cell.setToolTip("%s\n本地次数已满（%d/%d）"
                                % (r["account"], used, limit))
            elif r["current"]:
                cell.setToolTip("%s\n当前正在使用" % r["account"])
            else:
                cell.setToolTip("%s\n%d/%d 次" % (r["account"], used, limit))
            cell.setMinimumWidth(92)
            cell.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                               QtWidgets.QSizePolicy.Preferred)
            row.addWidget(cell, 1)
        v.addLayout(row)
        return card
