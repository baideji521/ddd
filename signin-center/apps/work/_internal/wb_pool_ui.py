# -*- coding: utf-8 -*-
"""「配置模型 → 轮询模型」页。

跨账号遍历某个模型：钉死当前号直到上限/限额再换下一个，依次循环。
不再每日 08:00 重置（长期累积）；点格子上「钉这里」可手动钉游标，
「重置全部」才清零回队首。状态持久化（重启/跨天不丢）。
"""
from __future__ import annotations

import json
import os
import sys
import time

from PyQt5 import QtCore, QtGui, QtWidgets

# ---------------------------------------------------------------- design tokens
# 2026-12-15 UI 优化（学自 GitHub 高 star 的 UI skill）：
#   · 4px 网格（间距只用 4 的倍数）
#   · 颜色走 token，不在各处散写 hex
#   · 交互控件必须有 default/hover/pressed/disabled 四态
T = {
    "primary":      "#2f6fed",
    "primary_soft": "#eef3ff",
    "danger":       "#c62828",
    "warn":         "#e37318",
    "ok":           "#2e7d32",
    "muted":        "#6b7280",
    "faint":        "#8a9099",
    "line":         "#e8ecf0",
    "line_strong":  "#d0d7e2",
    "surface":      "#ffffff",
    "surface_alt":  "#f7f8fa",
    "btn_border":   "#c5cbd6",
    "danger_soft":  "#fde8e8",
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

_ORCH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "orch")
if _ORCH not in sys.path:
    sys.path.insert(0, _ORCH)

try:
    import wb_pool as P
except Exception as exc:              # pragma: no cover
    P = None
    _IMPORT_ERR = exc


class PoolPanel(QtWidgets.QWidget):
    def __init__(self, parent, accounts: list, catalog: list):
        super().__init__(parent)
        self.accounts = list(accounts or [])
        self.catalog = list(catalog or [])
        self._build()
        self.reload()

    # ------------------------------------------------------------ UI
    def _build(self):
        lay = QtWidgets.QVBoxLayout(self)

        if P is None:
            lay.addWidget(QtWidgets.QLabel("wb_pool 载入失败：%r" % (_IMPORT_ERR,)))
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
                          "（2026-12-15 起自动同步已关闭，不再后台每 60 秒/2 秒推）")
        b_save.clicked.connect(self._save_and_sync)
        head.addWidget(b_ref)
        head.addWidget(b_save)
        head.addWidget(b_reset)
        lay.addLayout(head)

        tip = QtWidgets.QLabel(
            "勾选要参与轮询的模型，然后点「保存并同步」才会写进 Cherry Studio。\n"
            "选中「轮询模型_<模型>」就会按下方账号顺序依次调用：钉死当前号，"
            "用到上限或被上游限额才换下一个。\n"
            "• 不再每天 08:00 重置 —— 关软件、重启、跨天都从当前游标继续。\n"
            "• 点账号格子上「钉这里」可把该模型直接钉到那个号（立刻生效并记住）。\n"
            "• 走完一整轮且都超限就停住；点「重置全部」才清零回队首。\n"
            "状态存 orch/pool_state.json。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#666;")
        lay.addWidget(tip)

        # 左右两块：左边勾选模型，右边账号顺序
        body = QtWidgets.QHBoxLayout()

        left = QtWidgets.QVBoxLayout()
        left.addWidget(QtWidgets.QLabel("参与轮询的模型（可多选）"))
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(["模型", "ID", "倍率"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setColumnWidth(0, 190)
        self.tree.setColumnWidth(1, 170)
        self.tree.setColumnWidth(2, 60)
        self.tree.itemChanged.connect(self._on_model_check)
        left.addWidget(self.tree, 1)
        body.addLayout(left, 2)

        right = QtWidgets.QVBoxLayout()
        right.addWidget(QtWidgets.QLabel("账号调用顺序（决定轮询先后，会保存）"))

        # 排序条：直接复用额度窗口的余额数据，一键定顺序
        sbar = QtWidgets.QHBoxLayout()
        sbar.setSpacing(6)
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
        body.addLayout(right, 1)

        lay.addLayout(body, 1)

        # 进度区：每个轮询模型一张独立卡片（可滚动）
        prog_box = QtWidgets.QGroupBox("轮询进度（每个模型独立）")
        pb_lay = QtWidgets.QVBoxLayout(prog_box)
        pb_lay.setContentsMargins(6, 6, 6, 6)

        self.prog_scroll = QtWidgets.QScrollArea()
        self.prog_scroll.setWidgetResizable(True)
        # 原 180px 只能看到 1 张卡片（上方表格已经把空间吃完了）。
        # 改成：最小 170、伸展权重 3（上方 body 降到 1）→ 至少能完整
        # 显示 2 张卡片，多出来的再滚动。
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
        pb_lay.addWidget(self.prog_scroll)
        # 进度区权重 3（原本 2）→ 至少能同时看到两张卡片；
        # 上方模型表格/账号顺序回收一点高度（3→2、2→1、body 2→1）。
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
        # 每次都重新读真实账号表，保证新增账号立刻出现
        try:
            import wb_hook as H
            live = H.account_names()
            if live:
                self.accounts = list(live)
        except Exception:
            pass

        cfg = P.load_config()
        self.chk_enable.blockSignals(True)
        self.chk_enable.setChecked(bool(cfg.get("enabled")))
        self.chk_enable.blockSignals(False)

        self.sp_limit.blockSignals(True)
        self.sp_limit.setValue(int(cfg.get("per_account_limit") or 500))
        self.sp_limit.blockSignals(False)

        # 记住上次的排序方式
        self.cb_sort.blockSignals(True)
        sk = cfg.get("sort_key") or "bal_asc"
        si = self.cb_sort.findData(sk)
        self.cb_sort.setCurrentIndex(si if si >= 0 else 0)
        self.cb_sort.blockSignals(False)

        chosen = set(cfg.get("models") or [])

        # 模型树
        self.tree.blockSignals(True)
        self.tree.clear()
        for m in self.catalog:
            it = QtWidgets.QTreeWidgetItem([
                m["name"], m["id"],
                (m.get("credits") or "—").replace(" credits", ""),
            ])
            it.setData(0, QtCore.Qt.UserRole, m["id"])
            it.setFlags(it.flags() | QtCore.Qt.ItemIsUserCheckable)
            it.setCheckState(0, QtCore.Qt.Checked if m["id"] in chosen
                             else QtCore.Qt.Unchecked)
            self.tree.addTopLevelItem(it)
        self.tree.blockSignals(False)

        # 账号顺序：以真实账号表为准，偏好顺序在前，新账号自动追加
        order = P.effective_order(cfg, self.accounts)
        self.lst.blockSignals(True)
        self.lst.clear()
        live_set = set(self.accounts)
        for a in order:
            it = QtWidgets.QListWidgetItem(a)
            if a not in live_set:
                it.setForeground(QtGui.QBrush(QtGui.QColor(T["faint"])))
            self.lst.addItem(it)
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
        """只把当前勾选/顺序写到本地 pool_config.json。

        2026-12-15 改：不再自动推给 Cherry Studio。
        要同步到客户端必须点「保存并同步」（_save_and_sync）。
        """
        if P is None:
            return
        cfg = P.load_config()
        cfg["enabled"] = self.chk_enable.isChecked()
        cfg["per_account_limit"] = int(self.sp_limit.value())
        cfg["mode"] = "fill"          # 固定遍历：用满才换下一个
        cfg["sort_key"] = self.cb_sort.currentData() or "bal_asc"
        cfg["models"] = self._checked_models()
        cfg["order"] = self._current_order()
        P.save_config(cfg)

        self.status.setText("已保存（点「保存并同步」才推到 Cherry Studio）")
        # 进度卡片也稍后刷新（后台），别卡住点击
        QtCore.QTimer.singleShot(300, self._refresh_progress)

    def _save_and_sync(self, *_):
        """保存配置 + 推给 Cherry Studio（唯一的同步入口）。"""
        if P is None:
            return
        self._save_cfg()
        self.status.setText("正在同步到 Cherry Studio…")
        self._schedule_oc_sync()

    def _schedule_oc_sync(self):
        """防抖 + 后台线程同步 Cherry Studio，绝不阻塞界面。"""
        import threading
        self._oc_pending = True
        if getattr(self, "_oc_timer", None) is None:
            self._oc_timer = QtCore.QTimer(self)
            self._oc_timer.setSingleShot(True)
            self._oc_timer.timeout.connect(self._run_oc_sync)
        self._oc_timer.start(800)

    def _run_oc_sync(self):
        import threading

        def work():
            try:
                cfg = P.load_config()
                n = sync_pool(cfg)
                msg = ("已同步到 Cherry Studio（%d 个 provider）" % n
                       if n else "CherryStudio 不可用，未同步")
            except Exception as exc:
                msg = "同步 Cherry Studio 失败：%s" % exc
            try:
                QtCore.QMetaObject.invokeMethod(
                    self, "_oc_done", QtCore.Qt.QueuedConnection,
                    QtCore.Q_ARG(str, msg))
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    @QtCore.pyqtSlot(str)
    def _oc_done(self, msg: str):
        self.status.setText(msg)

    def _on_model_check(self, *_):
        self._save_cfg()

    def _on_order_changed(self, *_):
        self._save_cfg()

    def _move(self, delta: int):
        i = self.lst.currentRow()
        j = i + delta
        if i < 0 or not (0 <= j < self.lst.count()):
            return
        it = self.lst.takeItem(i)
        self.lst.insertItem(j, it)
        self.lst.setCurrentRow(j)
        self._save_cfg()

    def _account_balances(self) -> dict:
        """读各账号当前余额（来自 credits.json 的 last）。

        带 3 秒内存缓存，避免频繁读写磁盘。
        """
        now = time.time()
        cache = getattr(self, "_bal_cache", None)
        if cache and now - cache[0] < 3:
            return dict(cache[1])
        out = {}
        try:
            import json as _json
            p = os.path.join(_ORCH, "credits.json")
            with open(p, encoding="utf-8") as f:
                d = _json.load(f) or {}
            lasts = d.get("last") or {}
            for k, v in lasts.items():
                try:
                    out[str(k)] = float(v)
                except (TypeError, ValueError):
                    pass
        except Exception:
            pass
        self._bal_cache = (now, dict(out))
        return out

    def _apply_sort(self):
        """按余额或号段重排账号顺序（写入 pool_config）。"""
        key = self.cb_sort.currentData()
        cur = self._current_order()

        if key in ("bal_asc", "bal_desc"):
            self._check_bal_age()
            bal = self._account_balances()
            known = [a for a in cur if a in bal]
            unknown = [a for a in cur if a not in bal]
            known.sort(key=lambda a: bal[a], reverse=(key == "bal_desc"))
            cur = known + unknown
            desc_txt = "余额多的先" if key == "bal_desc" else "余额少的先"
        else:
            cur.sort(key=lambda a: a)
            desc_txt = "按账号号段"

        self.lst.blockSignals(True)
        self.lst.clear()
        for a in cur:
            self.lst.addItem(a)
        self.lst.blockSignals(False)

        # 记住这次排序方式 + 新顺序
        cfg = P.load_config()
        cfg["sort_key"] = key
        cfg["order"] = cur
        P.save_config(cfg)

        # 排序后从新的第一个账号重新开始（符合直觉：排完就从第一个跑）
        try:
            P.reset_position(cur)
        except Exception:
            pass

        bal = self._account_balances()
        detail = " ".join("%s(%.0f)" % (a, bal[a]) for a in cur if a in bal)
        age = getattr(self, "_bal_age", 99999)
        age_txt = ("余额 %d 秒前" % int(age)) if age < 9000 else "余额数据较旧"
        self.status.setText("已%s（排序已记住）｜%s｜%s" % (desc_txt, age_txt, detail))
        self._refresh_progress()

    def _check_bal_age(self):
        """检查 credits.json 的余额数据有多旧。"""
        try:
            import json as _json
            p = os.path.join(_ORCH, "credits.json")
            with open(p, encoding="utf-8") as f:
                d = _json.load(f) or {}
            at = float(d.get("_bal_at") or 0)
            self._bal_age = (time.time() - at) if at else 99999
        except Exception:
            self._bal_age = 99999

    def _reset(self):
        if P is None:
            return
        if QtWidgets.QMessageBox.question(
                self, "重置",
                "把所有轮询模型的累计次数、耗尽标记和游标全部清零，回到队首重新开始？\n"
                "（已取消每日自动重置，这是唯一的清零入口）",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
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
        """把某个轮询模型的游标钉到指定账号（点格子上「钉这里」）。"""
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
        while self.prog_lay.count() > 1:      # 保留末尾 stretch
            it = self.prog_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()

    def _refresh_progress(self):
        """后台算进度，算完回主线程渲染（不阻塞界面）。"""
        if P is None:
            return
        if getattr(self, "_prog_busy", False):
            return          # 上一次还没算完，跳过这一轮
        self._prog_busy = True

        def work():
            try:
                import wb_hook as H
                try:
                    live = H.account_names()
                except Exception:
                    live = list(self.accounts)
                s = P.summary(None, live)
            except Exception:
                s = None
            try:
                QtCore.QMetaObject.invokeMethod(
                    self, "_render_progress", QtCore.Qt.QueuedConnection,
                    QtCore.Q_ARG(object, s))
            except Exception:
                self._prog_busy = False

        import threading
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
        """一个轮询模型的进度卡片。"""
        card = QtWidgets.QFrame()
        card.setStyleSheet(
            "QFrame{background:%s;border:1px solid %s;border-radius:%dpx;}"
            % (T["surface"], T["line"], RAD["lg"]))
        card.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                           QtWidgets.QSizePolicy.Preferred)
        v = QtWidgets.QVBoxLayout(card)
        v.setContentsMargins(10, 8, 10, 8)
        v.setSpacing(5)

        # 第一行：模型名 + 总数 + 状态
        h = QtWidgets.QHBoxLayout()
        name = QtWidgets.QLabel(m["label"])
        f = name.font()
        f.setBold(True)
        name.setFont(f)
        name.setSizePolicy(QtWidgets.QSizePolicy.Preferred,
                           QtWidgets.QSizePolicy.Preferred)
        name.setMinimumWidth(80)
        name.setToolTip(m["label"])
        h.addWidget(name)

        total = QtWidgets.QLabel("今日 %d 次" % m["total"])
        total.setStyleSheet("color:#666;font-size:9pt;")
        h.addWidget(total)

        if m["all_exhausted"]:
            badge = QtWidgets.QLabel("  已全部用完")
            badge.setStyleSheet("color:%s;font-weight:bold;font-size:%s;" % (T["danger"], FS["md"]))
            h.addWidget(badge)
        else:
            cur = next((r["account"] for r in m["rows"] if r["current"]), "")
            if cur:
                badge = QtWidgets.QLabel("  当前 → %s" % cur)
                badge.setStyleSheet("color:%s;font-weight:bold;font-size:%s;" % (T["primary"], FS["md"]))
                h.addWidget(badge)
        h.addStretch(1)

        # 本模型专属的重置按钮（只清这一个模型的计数/游标）
        b_rst_one = QtWidgets.QPushButton("重置此模型")
        b_rst_one.setFixedHeight(22)
        b_rst_one.setStyleSheet(_btn_qss(T["danger"], T["danger_soft"]))
        b_rst_one.setToolTip("只重置「%s」：次数清零、耗尽标记清空、游标回队首\n"
                             "不影响其它轮询模型" % m["label"])
        b_rst_one.clicked.connect(
            lambda _=False, mm=m["model"]: self._reset_one(mm))
        h.addWidget(b_rst_one)

        v.addLayout(h)

        # 第二行：每个账号一个进度块
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(4)
        for r in m["rows"]:
            used = r["used"]
            limit = m["limit"]
            pct = min(100.0, (used / limit * 100.0) if limit else 0.0)
            qdead = r.get("quota_dead")
            if qdead:
                color, tag = T["danger"], "⛔"      # 上游额度耗尽
            elif r["exhausted"]:
                color, tag = T["danger"], "满"      # 本地次数满
            elif r["current"]:
                color, tag = T["primary"], "▶"
            elif used:
                color, tag = T["warn"], ""
            else:
                color, tag = T["faint"], ""

            cell = QtWidgets.QFrame()
            cell.setStyleSheet(
                "QFrame{background:%s;border-radius:%dpx;}"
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

            # 悬浮提示：说明这个账号的状态
            if qdead:
                tip = "上游额度已耗尽\n%s" % (r.get("quota_reason") or "")
            elif r["exhausted"]:
                tip = "已达到本地次数上限（%d/%d）" % (used, limit)
            elif r["current"]:
                tip = "当前正在使用"
            else:
                tip = "%d/%d 次" % (used, limit)
            cell.setToolTip("%s\n%s" % (r["account"], tip))

            # 游标标记：当前钉住的账号
            is_cur_cursor = bool(r.get("cursor"))
            if is_cur_cursor:
                cur_badge = QtWidgets.QLabel("游标")
                cur_badge.setStyleSheet(
                    "color:%s;font-size:%s;font-weight:bold;" % (T["primary"], FS["xs"]))
                cv.addWidget(cur_badge)

            bar = QtWidgets.QProgressBar()
            bar.setRange(0, 100)
            bar.setValue(int(pct))
            bar.setTextVisible(False)
            bar.setFixedHeight(4)
            bar.setStyleSheet(
                "QProgressBar{background:%s;border:none;border-radius:2px;}"
                "QProgressBar::chunk{background:%s;border-radius:2px;}"
                % (T["line"], color))
            cv.addWidget(bar)

            # 点我即把该轮询模型钉到这个账号
            b_cur = QtWidgets.QPushButton("钉这里" if not is_cur_cursor else "已钉住")
            b_cur.setFixedHeight(18)
            b_cur.setMinimumWidth(0)
            b_cur.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                                QtWidgets.QSizePolicy.Fixed)
            b_cur.setStyleSheet(
                _btn_qss(T["primary"] if not is_cur_cursor else T["faint"],
                         T["primary_soft"] if not is_cur_cursor else T["surface_alt"]))
            b_cur.setToolTip("把「%s」的游标钉到账号 %s\n（立刻生效并写入 pool_state.json）"
                             % (m["label"], r["account"]))
            b_cur.clicked.connect(
                lambda _=False, mm=m["model"], aa=r["account"]:
                self._set_cursor(mm, aa))
            cv.addWidget(b_cur)

            cell.setMinimumWidth(92)
            cell.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                               QtWidgets.QSizePolicy.Preferred)
            row.addWidget(cell, 1)      # 等分拉伸，窗口变窄时一起缩
        v.addLayout(row)
        return card


# ---------------------------------------------------------------- Cherry 同步
def sync_pool(cfg: dict) -> int:
    """把「轮询模型_xxx」写进 Cherry Studio（provider: workbuddy_pool）。

    baseURL 指向 WorkBuddy 中转（默认 127.0.0.1:8460），apiKey 用 acct:pool，
    模型 id 就是 轮询模型_xxx。没配轮询就把这个 provider 删掉，
    只删 workbuddy_pool，不碰按账号的 wb*。
    """
    cs = _cherry()
    if cs is None or not cs.available():
        return 0
    models = [str(m) for m in (cfg.get("models") or []) if str(m)]
    if not models:
        return cs.remove_provider("workbuddy_pool", "wb", 8460)
    ms = {}
    for m in models:
        disp = P.display_name(m)
        ms[disp] = {
            "name": disp,
            "tool_call": True,
            "attachment": True,
            "reasoning": True,
            "limit": {"context": 960000, "output": 64000},
        }
    plan = {
        "npm": "@ai-sdk/openai-compatible",
        "name": "WorkBuddy 轮询",
        "options": {"baseURL": "http://127.0.0.1:8460/v1",
                    "apiKey": "<REDACTED>"},
        "models": ms,
    }
    cs.sync({"workbuddy_pool": plan}, kind="wb", port=8460)
    return 1


def _cherry():
    """取签到中心的 Cherry 同步引擎（找不到返回 None）。"""
    import importlib.util
    import sys
    try:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        apps = os.path.dirname(base)
        root = os.path.dirname(apps)
        for c in (os.path.join(root, "hub", "cherry_sync.py"),
                  os.path.join(apps, "hub", "cherry_sync.py")):
            if os.path.isfile(c):
                if "_cherry_sync" in sys.modules:
                    return sys.modules["_cherry_sync"]
                spec = importlib.util.spec_from_file_location("_cherry_sync", c)
                mod = importlib.util.module_from_spec(spec)
                sys.modules["_cherry_sync"] = mod
                spec.loader.exec_module(mod)
                return mod
    except Exception:
        pass
    return None


# 兼容旧名字
sync_opencode_pool = sync_pool