# -*- coding: utf-8 -*-
"""千问办公 · 额度查询窗口（WorkBuddy 额度窗口同款）

版式与 WorkBuddy 挂件里的额度查询保持一致：
    - 独立非模态窗口，主挂件关闭时一起关
    - 表格 6 列：账号 · 状态 · 今日任务 · 连续完成 · 今日 tokens · 剩余积分
    - 卡片 / 表格双视图
    - 排序（消耗/余额/调用）+ 升降序
    - 窗口缩放时列宽等比铺满
    - 导出 CSV

数据来源：
    「剩余积分」用账号真实余额；
    「今日任务 / 连续完成」来自本地记录（data/task_history.json），
    「今日 tokens」来自本地中转的 `/usage`（中转没开就显示 —）。

用法：
    python qwen_quota.py          # 单独打开
    # 或从挂件里点「额度查询」
"""

import json
import os
import sys
import time
import urllib.request

from PyQt5 import QtCore, QtGui, QtWidgets
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QBrush, QColor, QFont
from PyQt5.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFrame,
                             QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                             QMenu, QMessageBox, QPushButton, QScrollArea,
                             QStackedWidget, QTreeWidget, QTreeWidgetItem,
                             QVBoxLayout, QWidget)

import qwenwork_accounts as ACC
import qwenwork_auth as A
import qwenwork_tasks as T

BASE = ACC.HERE
UI_PATH = os.path.join(BASE, "quota_ui.json")

RED = QColor("#c62828")
GRN = QColor("#2e7d32")
ORG = QColor("#e65100")
GRY = QColor("#888")

# 模型清单（与 relay 一致）
MODELS = [
    ("deepseek-flash",      "DeepSeek-Flash"),
    ("deepseek-v4-pro",     "DeepSeek-V4-Pro"),
    ("deepseek-v4-flash",   "DeepSeek-V4-Flash"),
    ("deepseek-v4.1-flash", "DeepSeek-V4.1-Flash"),
    ("glm-5.2",             "GLM-5.2"),
    ("glm-5.3",             "GLM-5.3"),
]

_QUOTA_WINDOWS = []


def close_quota_windows():
    for w in list(_QUOTA_WINDOWS):
        try:
            w.close()
            w.deleteLater()
        except Exception:
            pass
    _QUOTA_WINDOWS.clear()


def _fmt_k(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "0"
    if v >= 1_000_000:
        return "%.2fM" % (v / 1_000_000)
    if v >= 1000:
        return "%.1fK" % (v / 1000)
    return "%d" % int(v)


def open_quota(host=None):
    for w in list(_QUOTA_WINDOWS):
        if w is not None and w.isVisible():
            w.raise_()
            w.activateWindow()
            return w

    try:
        with open(UI_PATH, encoding="utf-8") as f:
            ui = json.load(f) or {}
    except Exception:
        ui = {}

    state = {"view": int(ui.get("view") or 0),
             "desc": bool(ui.get("desc", True)),
             "rows": [],
             "at": 0.0}

    win = QWidget(None, Qt.Window)
    win.setWindowTitle("额度查询")
    for p in (os.path.join(getattr(sys, "_MEIPASS", "") or "", "assets", "qwen-signin.ico"),
              os.path.join(BASE, "assets", "qwen-signin.ico")):
        if os.path.isfile(p):
            win.setWindowIcon(QtGui.QIcon(p))
            break
    win.setWindowFlags(Qt.Window | Qt.WindowMinimizeButtonHint
                       | Qt.WindowMaximizeButtonHint | Qt.WindowCloseButtonHint)
    win.resize(1040, 560)
    geo = ui.get("geometry")
    if isinstance(geo, list) and len(geo) == 4:
        try:
            win.setGeometry(*[int(x) for x in geo])
        except Exception:
            pass
    _QUOTA_WINDOWS.append(win)

    win.setStyleSheet("""
        QWidget { font-family: 'Microsoft YaHei UI'; font-size: 12px; color:#1f2329; }
        QPushButton { background:#ffffff; border:1px solid #dcdfe6; border-radius:6px;
                      padding:5px 12px; color:#1f2329; }
        QPushButton:hover { background:#f2f6ff; border-color:#b9cdf5; }
        QComboBox { background:#fff; border:1px solid #dcdfe6; border-radius:6px;
                    padding:4px 8px; min-height:20px; }
        QLineEdit { background:#fff; border:1px solid #dcdfe6; border-radius:6px;
                    padding:5px 10px; }
        QCheckBox { color:#4a5058; }
        QTreeWidget { background:#ffffff; border:1px solid #e8ecf0; border-radius:8px;
                      outline:none; }
        QTreeWidget::item { height:34px; border-bottom:1px solid #f0f2f5; }
        QTreeWidget::item:selected { background:#eef3ff; color:#1f2329; }
        QHeaderView::section { background:#ffffff; color:#8a9099; font-weight:normal;
                               border:none; border-bottom:1px solid #e8ecf0;
                               padding:8px 6px; }
    """)

    root = QVBoxLayout(win)
    root.setContentsMargins(14, 12, 14, 12)
    root.setSpacing(10)

    # ---- 第一行：标题 / 刷新 ----
    bar = QHBoxLayout()
    bar.setSpacing(8)
    title = QLabel("额度查询")
    title.setStyleSheet("background:#fff3e8;border:1px solid #f0c9a8;color:#c1621a;"
                        "font-weight:bold;padding:5px 12px;border-radius:6px;")
    bar.addWidget(title)
    ago = QLabel("尚未刷新")
    ago.setStyleSheet("color:#777;font-size:11px;")
    bar.addWidget(ago)
    btn_refresh = QPushButton("⟳ 刷新")
    btn_refresh.setFixedWidth(76)
    bar.addWidget(btn_refresh)
    bar.addStretch(1)
    root.addLayout(bar)

    # ---- 第二行：排序 / 筛选 / 视图 ----
    bar2 = QHBoxLayout()
    bar2.setSpacing(10)

    sort_box = QComboBox()
    sort_box.addItem("按余额排序", "bal")
    sort_box.addItem("按账号顺序", "acc")
    idx = sort_box.findData(ui.get("sort") or "bal")
    sort_box.setCurrentIndex(max(0, idx))
    sort_box.setMinimumWidth(118)
    bar2.addWidget(sort_box)

    btn_order = QPushButton()

    def sync_order():
        btn_order.setText("↓ 降序" if state["desc"] else "↑ 升序")

    btn_order.setFixedWidth(76)
    sync_order()
    bar2.addWidget(btn_order)

    cb_avail = QCheckBox("仅看可用")
    search = QLineEdit()
    search.setPlaceholderText("搜索账号/模型")
    search.setMinimumWidth(150)
    bar2.addWidget(cb_avail)
    bar2.addWidget(search, 1)

    btn_view = QPushButton("卡片" if state["view"] == 0 else "表格")
    btn_view.setFixedWidth(60)
    btn_export = QPushButton("导出")
    btn_export.setFixedWidth(60)
    bar2.addWidget(btn_view)
    bar2.addWidget(btn_export)
    root.addLayout(bar2)

    # ---- 内容区 ----
    stack = QStackedWidget()
    root.addWidget(stack, 1)

    tree = QTreeWidget()
    tree.setColumnCount(8)
    tree.setHeaderLabels(["账号 / 模型", "状态", "今日调用", "输入", "输出",
                          "缓存命中", "今日消耗", "剩余积分"])
    hh = tree.header()
    hh.setStretchLastSection(False)
    for i in range(8):
        hh.setSectionResizeMode(i, QHeaderView.Fixed)
    BASE_W = [170, 92, 84, 96, 80, 100, 88, 96]
    for i, w in enumerate(BASE_W):
        tree.setColumnWidth(i, w)
    tree.setRootIsDecorated(True)
    tree.setContextMenuPolicy(Qt.CustomContextMenu)
    stack.addWidget(tree)

    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    host_w = QWidget()
    cards_lay = QVBoxLayout(host_w)
    cards_lay.setSpacing(6)
    scroll.setWidget(host_w)
    stack.addWidget(scroll)
    stack.setCurrentIndex(state["view"])

    def fit_columns():
        try:
            avail = tree.viewport().width()
            total = sum(BASE_W)
            minw = [120, 82, 66, 74, 60, 80, 70, 78]
            if avail >= total:
                extra = avail - total
                for i, w in enumerate(BASE_W):
                    tree.setColumnWidth(i, w + int(extra * (w / total)))
            else:
                ratio = max(0.62, avail / total)
                for i, w in enumerate(BASE_W):
                    tree.setColumnWidth(i, max(minw[i], int(w * ratio)))
        except Exception:
            pass

    # ---- 数据 ----
    def fetch_usage():
        """从本地中转拿今日用量；中转没开就返回空。"""
        try:
            op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            req = urllib.request.Request("http://127.0.0.1:8470/usage")
            with op.open(req, timeout=3) as r:
                return json.loads(r.read().decode("utf-8") or "{}")
        except Exception:
            return {}

    def collect():
        """拉取所有账号余额 + 用量明细（在后台线程里跑）。"""
        rows = []
        usage = fetch_usage()
        today = usage.get("today") or {}
        acc_use = today.get("accounts") or {}
        pairs = today.get("pairs") or {}
        state["usage"] = today
        for a in ACC.list_accounts_light():
            name = a.get("name")
            alias = a.get("alias") or name
            try:
                ident = ACC.load_account_identity(a)
                r = A.query_balance(ident)
            except Exception as e:
                r = {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
            # 兼容别名（qw6309）和显示名（6309）两种 key
            use = acc_use.get(name) or acc_use.get(alias) or {}
            # 该账号下按模型的明细
            models = {}
            for k, v in pairs.items():
                acc, sep, mid = str(k).partition("@")
                if sep and acc in (name, alias):
                    models[mid] = v
            try:
                ts = T.stats(name)
            except Exception:
                ts = {"used": 0, "limit": 0, "streak": 0}
            rows.append({"name": name, "alias": alias,
                         "tier": a.get("plan") or a.get("tier") or "",
                         "uid": a.get("uid") or "", "result": r, "task": ts,
                         "tokens": int(use.get("tokens") or 0),
                         "calls": int(use.get("calls") or 0),
                         "prompt": int(use.get("prompt") or 0),
                         "completion": int(use.get("completion") or 0),
                         "models": models})
        return rows

    def rebuild():
        rows = state["rows"]
        q = search.text().strip().lower()

        def keep(r):
            if q and q not in (r["name"] or "").lower():
                return False
            if cb_avail.isChecked() and not r["result"].get("ok"):
                return False
            return True

        rows = [r for r in rows if keep(r)]
        key = sort_box.currentData()
        if key == "bal":
            rows.sort(key=lambda r: (not r["result"].get("ok"),
                                     r["result"].get("balance") or 0),
                      reverse=state["desc"])
        else:
            rows.sort(key=lambda r: r["name"], reverse=state["desc"])

        keep_expanded = set()
        for i in range(tree.topLevelItemCount()):
            it = tree.topLevelItem(i)
            if it.isExpanded():
                keep_expanded.add(it.text(0))

        tree.clear()
        while cards_lay.count():
            item = cards_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        for r in rows:
            res = r["result"]
            ok = res.get("ok")
            bal = res.get("balance")
            models = r.get("models") or {}
            # 账号行：聚合该账号所有模型
            calls = sum(int(v.get("calls") or 0) for v in models.values())
            prompt = sum(int(v.get("prompt") or 0) for v in models.values())
            completion = sum(int(v.get("completion") or 0) for v in models.values())
            # 今日消耗 = 余额降幅（若有 first/last）；没有就按 tokens 估
            used_acc = float(res.get("used") or 0)
            top = QTreeWidgetItem([
                r["name"],
                "● 可用" if ok else "● 失败",
                str(calls) if calls else "—",
                _fmt_k(prompt) if prompt else "—",
                _fmt_k(completion) if completion else "—",
                "—",
                ("%.2f" % used_acc) if used_acc else "—",
                ("%.2f" % bal) if ok else "-",
            ])
            f = top.font(0)
            f.setBold(True)
            for c in range(8):
                top.setFont(c, f)
            top.setForeground(1, GRN if ok else RED)
            if ok and bal is not None and bal < 100:
                top.setForeground(7, RED)
            tree.addTopLevelItem(top)

            # 模型子行
            for mid, v in sorted(models.items(), key=lambda kv: -int(kv[1].get("calls") or 0)):
                mc = int(v.get("calls") or 0)
                mp = int(v.get("prompt") or 0)
                mo = int(v.get("completion") or 0)
                node = QTreeWidgetItem([
                    "      " + mid,
                    "● 可用", str(mc),
                    _fmt_k(mp) if mp else "—",
                    _fmt_k(mo) if mo else "—",
                    "—", "—", "",
                ])
                nf = node.font(0)
                nf.setBold(False)
                for c in range(8):
                    node.setFont(c, nf)
                node.setForeground(1, GRN)
                top.addChild(node)
            top.setExpanded(r["name"] in keep_expanded)

            # 卡片
            card = QFrame()
            card.setStyleSheet("QFrame{background:#fff;border:1px solid #e8ecf0;"
                               "border-radius:8px;}")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 8, 12, 8)
            cl.setSpacing(3)

            h1 = QHBoxLayout()
            a1 = QLabel(r["name"])
            a1.setFont(QFont("Microsoft YaHei", 10, QFont.Bold))
            h1.addWidget(a1)
            st = QLabel("● 可用" if ok else "● 失败")
            st.setStyleSheet("color:%s;font-size:12px;"
                             % (GRN.name() if ok else RED.name()))
            h1.addWidget(st)
            h1.addStretch(1)
            b1 = QLabel(("余额 %.2f" % bal) if ok else "余额 -")
            b1.setFont(QFont("Microsoft YaHei", 10, QFont.Bold))
            if ok and bal is not None and bal < 100:
                b1.setStyleSheet("color:#c62828")
            h1.addWidget(b1)
            cl.addLayout(h1)

            info = QLabel("套餐 %s · 今日调用 %s · 输入 %s / 输出 %s"
                          % (r["tier"] or "-", calls, _fmt_k(prompt), _fmt_k(completion)))
            info.setStyleSheet("color:#5a6068;font-size:11px;")
            cl.addWidget(info)

            if models:
                for mid, v in sorted(models.items(),
                                     key=lambda kv: -int(kv[1].get("calls") or 0)):
                    ml = QLabel("    %s · 调用 %s · 入 %s / 出 %s"
                                % (mid, v.get("calls") or 0,
                                   _fmt_k(v.get("prompt")), _fmt_k(v.get("completion"))))
                    ml.setStyleSheet("color:#5a6068;font-size:10px;")
                    cl.addWidget(ml)

            if not ok:
                err = QLabel("错误：%s" % str(res.get("error") or res.get("status"))[:120])
                err.setStyleSheet("color:#c62828;font-size:11px;")
                cl.addWidget(err)

            cards_lay.addWidget(card)

        state["at"] = time.time()
        ago.setText("刚刚刷新")

    def refresh():
        btn_refresh.setEnabled(False)
        btn_refresh.setText("查询中…")
        ago.setText("正在查询余额…")

        def work():
            try:
                rows = collect()
            except Exception as _e:
                import traceback
                traceback.print_exc()
                rows = []
            print("COLLECT 得到 %d 行" % len(rows), flush=True)
            # 后台线程不能直接碰 UI：把结果放 state，主线程定时器轮询取
            state["_pending_rows"] = rows

        # 主线程定时器：发现后台算完就渲染（事件循环一启动就会触发）
        def _poll():
            pending = state.pop("_pending_rows", None)
            if pending is None:
                return
            state["rows"] = pending
            btn_refresh.setEnabled(True)
            btn_refresh.setText("⟳ 刷新")
            rebuild()
            fit_columns()

        poll_timer = QtCore.QTimer(win)
        poll_timer.timeout.connect(_poll)
        poll_timer.start(200)

        import threading
        threading.Thread(target=work, daemon=True).start()

    def export():
        path, _ = QFileDialog.getSaveFileName(
            win, "导出 CSV", "qwen_quota_%s.csv" % time.strftime("%Y%m%d"),
            "CSV (*.csv)")
        if not path:
            return
        lines = ["账号,套餐,状态,今日调用,输入,输出,缓存命中,今日消耗,剩余积分"]
        for r in state["rows"]:
            res = r["result"]
            models = r.get("models") or {}
            calls = sum(int(v.get("calls") or 0) for v in models.values())
            prompt = sum(int(v.get("prompt") or 0) for v in models.values())
            completion = sum(int(v.get("completion") or 0) for v in models.values())
            used = float(res.get("used") or 0)
            lines.append("%s,%s,%s,%s,%s,%s,%s,%s,%s" % (
                r["name"], r["tier"],
                "可用" if res.get("ok") else "失败",
                calls, prompt, completion, 0,
                ("%.4f" % used) if used else "",
                ("%.4f" % res["balance"]) if res.get("ok") else ""))
            for mid, v in sorted(models.items()):
                lines.append("    %s,%s,%s,%s,%s,%s,%s,%s,%s" % (
                    mid, "", "可用",
                    v.get("calls") or 0,
                    v.get("prompt") or 0,
                    v.get("completion") or 0, 0, "", ""))
        try:
            with open(path, "w", encoding="utf-8-sig") as f:
                f.write("\n".join(lines))
            QMessageBox.information(win, "导出", "已导出：%s" % path)
        except Exception as e:
            QMessageBox.warning(win, "导出失败", str(e))

    def save_ui():
        try:
            g = win.geometry()
            with open(UI_PATH, "w", encoding="utf-8") as f:
                json.dump({"geometry": [g.x(), g.y(), g.width(), g.height()],
                           "view": state["view"],
                           "sort": sort_box.currentData(),
                           "desc": bool(state["desc"])},
                          f, ensure_ascii=False, indent=1)
        except Exception:
            pass

    def toggle_view():
        state["view"] = 1 - state["view"]
        stack.setCurrentIndex(state["view"])
        btn_view.setText("卡片" if state["view"] == 0 else "表格")
        save_ui()

    def on_sort_changed(*_):
        state["desc"] = True
        sync_order()
        rebuild()
        save_ui()

    def toggle_order(*_):
        state["desc"] = not state["desc"]
        sync_order()
        rebuild()
        save_ui()

    # ---- 连接 ----
    btn_refresh.clicked.connect(refresh)
    btn_view.clicked.connect(toggle_view)
    btn_export.clicked.connect(export)
    cb_avail.stateChanged.connect(lambda *_: rebuild())
    search.textChanged.connect(lambda *_: rebuild())
    sort_box.currentIndexChanged.connect(on_sort_changed)
    btn_order.clicked.connect(toggle_order)

    _orig_resize = win.resizeEvent

    def on_resize(ev):
        fit_columns()
        if _orig_resize:
            _orig_resize(ev)

    win.resizeEvent = on_resize
    win.destroyed.connect(lambda *_: save_ui())

    win.show()
    QTimer.singleShot(50, fit_columns)
    refresh()
    return win


def main():
    app = QtWidgets.QApplication(sys.argv)
    open_quota(None)
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
