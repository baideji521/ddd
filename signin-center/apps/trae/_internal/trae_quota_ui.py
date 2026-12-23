# -*- coding: utf-8 -*-
"""额度查询窗口（UI 部分直接移植自 WorkBuddy 的 _open_quota，数据换成 TRAE）。

移植说明：
  - 布局 / 配色 / 表格列 / 排序 / 筛选 / 导出 / 卡片视图：与 WorkBuddy 一字不差
  - 数据来源替换为：
        fetch_all()      → TRAE 接口（余额、签到、凭据天数）+ 中转 /usage
        _cred_state()    → TRAE 的 quota_state.json
        mult_map()       → trae_models.py 的倍率
        _relay_json()    → 中转 /usage
        _usage_local()   → 中转 /usage（TRAE 没有本地 jsonl）

对外接口：open_quota(parent) / close_all()
"""
from __future__ import annotations

import json
import pathlib
import re
import sys
import threading
import time

from PyQt5.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                             QLineEdit, QCheckBox, QTreeWidget, QTreeWidgetItem,
                             QHeaderView, QStackedWidget, QScrollArea, QWidget,
                             QFrame, QFileDialog, QMessageBox, QMenu, QComboBox)
from PyQt5.QtCore import QTimer, Qt, QByteArray
from PyQt5 import QtCore
from PyQt5.QtGui import QColor, QFont, QBrush

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(HERE))

import trae_api as API  # noqa: E402
import trae_names as N  # noqa: E402

_here = str(HERE)
ROOT = pathlib.Path(HERE).parent
DATA = ROOT / "data"
QUOTA_UI = DATA / "quota_ui.json"
QUOTA_STATE = DATA / "quota_state.json"
RELAY = "http://127.0.0.1:8480"

_WINDOWS = []


def _load(path, default):
    try:
        return json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def _save(path, obj):
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(p)


def _relay_json(path, payload=None, acc=None, timeout=10):
    """读中转接口（/usage、/healthz）。"""
    import urllib.request
    try:
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        url = RELAY + path
        with op.open(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return {}


def mult_map():
    """{模型: 倍率}。按可靠性依次尝试，任一路径能拿到就返回。

    历史教训：只在 import 时算一次快照，一旦那次失败就永远是 None，
    表现为"倍率全空、今日消耗算不出来"。所以每层都独立兜底。
    """
    out = {}

    # 1) trae_modelinfo（直接读客户端数据库，最实时）
    try:
        import trae_modelinfo as MI
        for mid, v in (MI.read() or {}).items():
            r = v.get("rate")
            if r is not None:
                out[mid] = float(r)
    except Exception:
        pass
    if out:
        return out

    # 2) 落盘的 model_info.json（上次成功读到的结果）
    try:
        doc = json.loads((DATA / "model_info.json").read_text(encoding="utf-8"))
        for mid, v in (doc.get("models") or {}).items():
            r = (v or {}).get("rate")
            if r is not None:
                out[mid] = float(r)
    except Exception:
        pass
    if out:
        return out

    # 3) trae_models 的模块级快照
    try:
        import trae_models as M
        for m in M.MODELS:
            if m.get("rate") is not None:
                out[m["id"]] = m["rate"]
    except Exception:
        pass
    return out


def _cred_state():
    return _load(QUOTA_STATE, {})


def account_names():
    return API.account_names()


_account_names = account_names


def models_map():
    """{账号: [该账号已选的模型]}。

    注意：rebuild() 用 mmap.get(账号) 拿该账号的模型列表，
    以前这里错误地返回了 {模型: 倍率}，导致 mmap.get(账号) 永远 None，
    整个账号行算不出任何东西（今日消耗恒为 0）。
    倍率请用 mult_map()。
    """
    out = {}
    try:
        import trae_selected as S
        for name in API.account_names():
            out[name] = list(S.selected_for(name) or [])
    except Exception:
        pass
    if out:
        return out
    # 兜底：从 model_state.json 直接读
    try:
        sf = DATA / "model_state.json"
        doc = json.loads(sf.read_text(encoding="utf-8"))
        for name, v in (doc.get("accounts") or {}).items():
            out[name] = list((v or {}).get("models") or [])
    except Exception:
        pass
    return out


def _usage_by_account(usage: dict) -> dict:
    """把中转 /usage 的嵌套结构摊平成 {账号: 汇总}。

    中转返回的是按「账号 → 模型」两层嵌套：
        {"accounts": {"<acct>": {"deepseek-v4.1-flash": {calls,in,out,hit}}}}
    界面要的是按账号一层的汇总 + 每个模型的明细：
        {"<acct>": {calls, prompt_tokens, completion_tokens,
                    cache_read_tokens, models: [...]}}
    两边字段名也不一样（in/out/hit vs prompt_tokens/completion_tokens/
    cache_read_tokens），以前直接 usage.get(name) 永远取到空，界面全 0。
    """
    accs = (usage or {}).get("accounts") or {}
    out = {}
    for acc, models in accs.items():
        if not isinstance(models, dict):
            continue
        tot = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0,
               "cache_read_tokens": 0, "models": []}
        for mid, slot in sorted(models.items()):
            if not isinstance(slot, dict):
                continue
            calls = int(slot.get("calls") or 0)
            tin = int(slot.get("in") or slot.get("prompt_tokens") or 0)
            tout = int(slot.get("out") or slot.get("completion_tokens") or 0)
            thit = int(slot.get("hit") or slot.get("cache_read_tokens") or 0)
            tot["calls"] += calls
            tot["prompt_tokens"] += tin
            tot["completion_tokens"] += tout
            tot["cache_read_tokens"] += thit
            tot["models"].append({"model": mid, "calls": calls,
                                  "in": tin, "out": tout, "hit": thit})
        out[acc] = tot
    return out


def _net_worker():
    """TRAE 版数据源：一次查出所有账号的余额/签到/用量。"""
    usage = _usage_by_account(_relay_json("/usage"))
    st = _cred_state()
    first = st.setdefault("first", {})
    # 以前只写 first 不写 last：而界面余额读的是 last，
    # 所以「剩余积分」永远显示 "-"。这里两个都写。
    last = st.setdefault("last", {})
    rows = {}
    today = time.strftime("%Y-%m-%d")
    for e in API.load_registry().get("accounts", []):
        name = e.get("name") or ""
        if not name:
            continue
        row = {"display": N.display_of(e), "user_id": e.get("user_id") or "",
               "balance": None, "checked": None, "days_left": -1,
               "calls": 0, "in": 0, "out": 0, "hit": 0, "cost": None,
               "ok": True, "models": {}}
        try:
            c = API.TraeClient(name)
            ent = c.entitlements()
            bal = ent.get("total_balance")
            row["balance"] = float(bal) if bal is not None else None
            if row["balance"] is not None:
                last[name] = row["balance"]
            s = c.status()
            row["checked"] = bool(s["checked_in"])
            row["days_left"] = round(API.days_left(name), 1)
        except Exception as exc:
            row["ok"] = False
            row["error"] = str(exc)[:80]

        u = usage.get(name) or {}
        row["calls"] = int(u.get("calls") or 0)
        row["in"] = int(u.get("prompt_tokens") or 0)
        row["out"] = int(u.get("completion_tokens") or 0)
        row["hit"] = int(u.get("cache_read_tokens") or 0)
        for mm in (u.get("models") or []):
            if isinstance(mm, dict) and mm.get("model"):
                row["models"][mm["model"]] = mm

        if row["balance"] is not None:
            key = "%s:%s" % (name, today)
            # 每天第一次拿到的余额作为当日基准
            if key not in first:
                first[key] = row["balance"]
            row["cost"] = round(max(0.0, first[key] - row["balance"]), 2)
        rows[name] = row
    # 清掉旧账号名留下的脏数据（比如 8310/6309）
    valid = set(API.account_names())
    for d in (first, last):
        for k in list(d):
            base = str(k).split(":")[0]
            if base and base not in valid:
                d.pop(k, None)
    st["_bal_at"] = time.time()
    st["date"] = today
    _save(QUOTA_STATE, st)
    return rows


def close_all():
    for w in list(_WINDOWS):
        try:
            if w is not None:
                w.close()
                w.deleteLater()
        except Exception:
            pass
    try:
        _WINDOWS.clear()
    except Exception:
        pass


def _fmt_k(v):
    try:
        v = int(v)
    except Exception:
        return "-"
    if v >= 1000000:
        return "%.2fM" % (v / 1000000.0)
    if v >= 1000:
        return "%.1fK" % (v / 1000.0)
    return str(v)

def _close_quota_windows():
    """主挂件关闭时调用：把独立的额度查询窗口一并关掉。"""
    for w in list(_QUOTA_WINDOWS):
        try:
            if w is not None:
                w.close()
                w.deleteLater()
        except Exception:
            pass
    try:
        _QUOTA_WINDOWS.clear()
    except Exception:
        pass

def _usage_local(day=None):
    """离线兜底：直接读本地当日 jsonl，聚合出 acc@model 用量。"""
    import json, os, time
    day = day or time.strftime("%Y-%m-%d")
    u = _relay_json("/usage") or {}
    return (u.get("by_account") or {})
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                k = rec.get("k") or "?"
                slot = out.setdefault(k, {"calls": 0, "in": 0, "out": 0, "hit": 0})
                for fld in slot:
                    slot[fld] += int(rec.get(fld) or 0)
    except Exception:
        pass
    return out


def open_quota(widget=None):
    from PyQt5.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                                 QLineEdit, QCheckBox, QTreeWidget, QTreeWidgetItem,
                                 QHeaderView, QStackedWidget, QScrollArea, QWidget,
                                 QFrame, QFileDialog, QMessageBox, QMenu, QComboBox)
    from PyQt5.QtCore import QTimer, Qt, QByteArray
    from PyQt5.QtGui import QColor, QFont, QBrush

    # 已有窗口就置前复用，不再开第二个
    try:
        for w in list(_WINDOWS):
            if w is not None and w.isVisible():
                w.raise_(); w.activateWindow()
                return w
    except Exception:
        pass

    import json, os, time
    UI_PATH = str(QUOTA_UI)
    try:
        with open(UI_PATH, encoding="utf-8") as f:
            ui = json.load(f) or {}
    except Exception:
        ui = {}

    state = {"today": {}, "month": {}, "quota": {}, "at": 0.0, "view": int(ui.get("view") or 0)}

    # 注意：这里以前重复定义了 mult_map / models_map（读 WorkBuddy 的
    # orch/models_catalog.json），把模块级的正确实现覆盖掉了。
    # 那个文件在本项目里根本不存在 → 倍率永远为空 → 今日消耗算不出来。
    # 现在统一用模块级实现（读客户端数据库 + model_info.json）。

    names = list(dict.fromkeys(list(_account_names()) + list(models_map().keys())))
    # 显示名（手机 5 位）；内部仍用 names 作为 key
    _disp = {}
    try:
        for _n in names:
            _disp[_n] = N.display_of(API.entry(_n))
            _disp[_n] = N.display_of(API.entry(_n))
    except Exception:
        _disp = {n: n for n in names}

    dlg = QWidget(None, Qt.Window)          # 独立顶层窗口，不属于主挂件
    dlg.setWindowTitle("额度查询")
    dlg.setWindowIcon(widget.windowIcon() if hasattr(widget, "windowIcon") else dlg.windowIcon())
    dlg.setWindowFlags(Qt.Window | Qt.WindowMinimizeButtonHint
                       | Qt.WindowMaximizeButtonHint | Qt.WindowCloseButtonHint)
    dlg.setAttribute(Qt.WA_DeleteOnClose, False)
    dlg.resize(1040, 560)
    # 窗口引用计数：主挂件关闭时统一关掉，避免残留孤儿窗口
    try:
        _WINDOWS.append(dlg)
    except Exception:
        pass
    geo = ui.get("geometry")
    if isinstance(geo, list) and len(geo) == 4:
        try:
            dlg.setGeometry(*[int(x) for x in geo])
        except Exception:
            pass
    root = QVBoxLayout(dlg)
    root.setContentsMargins(14, 12, 14, 12)
    root.setSpacing(10)

    # 参考图风格：浅灰底 + 白卡片 + 细描边
    dlg.setStyleSheet("""
        QWidget { font-family: 'Microsoft YaHei UI'; font-size: 12px; color:#1f2329; }
        QPushButton { background:#ffffff; border:1px solid #dcdfe6; border-radius:6px;
                      padding:5px 12px; color:#1f2329; }
        QPushButton:hover { background:#f2f6ff; border-color:#b9cdf5; }
        QPushButton#acc { background:#fff3e8; border:1px solid #f0c9a8; color:#c1621a;
                          font-weight:bold; }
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

    bar = QHBoxLayout()
    bar.setSpacing(8)
    title = QLabel("额度查询")
    title.setObjectName("acc")
    title.setStyleSheet("background:#fff3e8;border:1px solid #f0c9a8;color:#c1621a;"
                        "font-weight:bold;padding:5px 12px;border-radius:6px;")
    bar.addWidget(title)
    ago = QLabel("尚未刷新")
    ago.setFont(QFont("Microsoft YaHei", 8))
    ago.setStyleSheet("color:#777")
    bar.addWidget(ago)
    btn_refresh = QPushButton("⟳ 刷新")
    btn_refresh.setFixedWidth(76)
    bar.addWidget(btn_refresh)
    bar.addStretch(1)
    root.addLayout(bar)

    bar2 = QHBoxLayout()
    bar2.setSpacing(10)
    sort_box = QComboBox()
    sort_box.addItem("按消耗排序", "used")
    sort_box.addItem("按余额排序", "bal")
    sort_box.addItem("按调用排序", "calls")
    sort_box.addItem("账号顺序", "acc")
    idx = sort_box.findData(ui.get("sort") or "used")
    sort_box.setCurrentIndex(max(0, idx))
    sort_box.setFont(QFont("Microsoft YaHei", 8))
    sort_box.setMinimumWidth(118)
    bar2.addWidget(sort_box)

    # 升序/降序切换按钮（带文字，别只看箭头）
    state["desc"] = bool(ui.get("desc", True))
    btn_order = QPushButton()
    btn_order.setFixedWidth(76)
    btn_order.setToolTip("切换升序 / 降序")
    btn_order.setFont(QFont("Microsoft YaHei", 8))

    def _sync_order_btn():
        btn_order.setText("↓ 降序" if state["desc"] else "↑ 升序")
        btn_order.setToolTip("当前：降序（点击切升序）" if state["desc"]
                             else "当前：升序（点击切降序）")

    _sync_order_btn()
    bar2.addWidget(btn_order)

    cb_used = QCheckBox("仅看今日有消耗")
    cb_avail = QCheckBox("仅看可用")
    search = QLineEdit()
    search.setPlaceholderText("搜索账号/模型")
    search.setMinimumWidth(150)
    for w in (cb_used, cb_avail, search):
        w.setFont(QFont("Microsoft YaHei", 8))
    bar2.addWidget(cb_used)
    bar2.addWidget(cb_avail)
    bar2.addWidget(search, 1)

    bar2.addStretch(1)
    btn_view = QPushButton("卡片" if state["view"] == 0 else "表格")
    btn_view.setFixedWidth(60)
    btn_export = QPushButton("导出")
    btn_export.setFixedWidth(60)
    for b in (btn_view, btn_export):
        b.setFont(QFont("Microsoft YaHei", 8))
        bar2.addWidget(b)
    root.addLayout(bar2)

    stack = QStackedWidget()
    root.addWidget(stack, 1)

    tree = QTreeWidget()
    tree.setColumnCount(8)
    # 表头带图标：纯文字的列标题很难一眼区分，加图标更好认
    tree.setHeaderLabels(["账号 / 模型", "状态", "今日调用", "输入", "输出", "缓存命中",
                          "今日消耗", "剩余积分"])
    # 给每列标题配一个语义图标（用系统自带图标，避免额外资源）
    try:
        st = tree.style()

        def _ico(sp):
            return st.standardIcon(sp)

        hdr_icons = [
            None,                                         # 账号/模型
            _ico(QStyle.SP_DialogApplyButton),            # 状态
            _ico(QStyle.SP_ArrowUp),                      # 今日调用
            _ico(QStyle.SP_ArrowDown),                    # 输入
            _ico(QStyle.SP_ArrowForward),                 # 输出
            _ico(QStyle.SP_BrowserReload),                # 缓存命中
            _ico(QStyle.SP_DriveHDIcon),                  # 今日消耗
            _ico(QStyle.SP_DialogYesButton),              # 剩余积分
        ]
        hitem = tree.headerItem()
        for i, ic in enumerate(hdr_icons):
            if ic is not None and not ic.isNull():
                hitem.setIcon(i, ic)
    except Exception:
        pass
    hh = tree.header()
    hh.setStretchLastSection(False)
    # 用 ResizeToContents 之外的稳妥做法：全部固定初始宽，再在 resize 事件里按比例铺满。
    for i in range(8):
        hh.setSectionResizeMode(i, QHeaderView.Fixed)
    BASE_W = [150, 96, 84, 96, 80, 158, 88, 96]   # 参考图比例（状态列留够宽度）
    for i, w in enumerate(BASE_W):
        tree.setColumnWidth(i, w)
    tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    tree.setRootIsDecorated(True)
    tree.setFont(QFont("Microsoft YaHei", 8))
    tree.setContextMenuPolicy(Qt.CustomContextMenu)

    def _fit_columns():
        """按窗口宽度把 8 列等比铺满：窗口放大跟着放大，缩小跟着缩小，
        但每个数据列不低于最小可读宽度，账号列优先保证。"""
        try:
            avail = tree.viewport().width()
            total = sum(BASE_W)
            minw = [110, 84, 66, 74, 66, 118, 70, 78]
            if avail >= total:
                extra = avail - total
                # 富余宽度按比例分给所有列
                for i, w in enumerate(BASE_W):
                    tree.setColumnWidth(i, w + int(extra * (w / total)))
            else:
                # 空间不足：等比压缩，但不低于最小宽度
                ratio = max(0.62, avail / total)
                for i, w in enumerate(BASE_W):
                    tree.setColumnWidth(i, max(minw[i], int(w * ratio)))
        except Exception:
            pass

    _fit_columns()
    stack.addWidget(tree)

    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    cards_host = QWidget()
    cards_lay = QVBoxLayout(cards_host)
    cards_lay.setSpacing(6)
    scroll.setWidget(cards_host)
    stack.addWidget(scroll)
    stack.setCurrentIndex(state["view"])

    GRN, RED, ORG, GRY = QColor("#2e7d32"), QColor("#c62828"), QColor("#e65100"), QColor("#888")

    def attr(acc, model):
        """取某账号某模型的 (今日, 本月, 冷却秒数)。

        state["today"] 是**两层嵌套**：today[账号][模型] = {in,out,hit,calls}，
        以前这里按一层字符串 key "账号@模型" 去读，永远取不到 → 界面全 0。
        两种结构都兼容，避免旧数据读不出来。
        """
        today = state.get("today") or {}
        month = state.get("month") or {}
        quota = state.get("quota") or {}
        t = None
        m = None
        if isinstance(today.get(acc), dict):
            t = today[acc].get(model)
        if t is None:
            t = today.get("%s@%s" % (acc, model))
        if isinstance(month.get(acc), dict):
            m = month[acc].get(model)
        if m is None:
            m = month.get("%s@%s" % (acc, model))
        left = quota.get("%s@%s" % (acc, model))
        if left is None:
            qa = quota.get(acc)
            left = (qa.get(model) if isinstance(qa, dict) else qa)
        try:
            left = int(left or 0)
        except Exception:
            left = 0
        return (t or {}, m or {}, left)

    def status_of(acc, model):
        _t, _m, left = attr(acc, model)
        if left > 3600:
            return "今日额度尽", RED
        if left > 0:
            return "限流%d分" % max(1, left // 60), RED
        return "可用", GRN

    def match(acc, model, bal=None, used=None):
        q = search.text().strip().lower()
        if q and q not in acc.lower() and q not in model.lower():
            return False
        t, _m, left = attr(acc, model)
        if cb_used.isChecked():
            if not (int(t.get("calls") or 0) > 0 or (used or {}).get(acc, 0) > 0):
                return False
        if cb_avail.isChecked() and left > 0:
            return False
        return True

    def model_credit(acc, m, weights, total_w, used):
        """按 倍率×(输入+输出) 加权分摊账号真实消耗。"""
        u = (used or {}).get(acc) or 0.0
        if not total_w or not u:
            return 0.0
        return round(u * (weights.get(m, 0.0) / total_w), 2)

    def rebuild():
        d = _cred_state()
        mmap = models_map()
        mm = mult_map()

        def w_of(acc):
            tot = 0.0
            for m in (mmap.get(acc) or []):
                t0 = attr(acc, m)[0]
                bill = max(0.0, float(t0.get("in") or 0) - float(t0.get("hit") or 0)) \
                    + float(t0.get("out") or 0)
                tot += bill * mm.get(m, 1.0)
            return tot

        def est_of(acc):
            """本地推算消耗：倍率 × (输入-缓存命中 + 输出) / 1000。

            不依赖余额是否查得到 —— 只要我们的中转记录过用量、
            客户端数据库里有倍率，就能算出今天大概花了多少。
            """
            tot = 0.0
            found = False
            for m in (mmap.get(acc) or []):
                t0 = attr(acc, m)[0]
                tin = float(t0.get("in") or 0)
                tout = float(t0.get("out") or 0)
                thit = float(t0.get("hit") or 0)
                rate = mm.get(m)
                if rate is None:
                    continue
                bill = max(0.0, tin - thit) + tout
                if bill > 0:
                    found = True
                    tot += bill / 1000.0 * float(rate)
            return tot if found else None

        ks = [float(v) for v in (d.get("k") or {}).values() if v]
        k_global = sorted(ks)[len(ks) // 2] if ks else 0.0
        info = {}
        fresh_at = float((d.get("_bal_at") or 0))
        # 余额新鲜度：5 分钟内以「网络实查的 first-last」为准（与挂件面板同源），
        # 超过 5 分钟才回落推算（k×Δw），避免旧快照/推算把数字带偏。
        is_fresh = (time.time() - fresh_at) < 300
        for acc in names:
            last = (d.get("last") or {}).get(acc)
            first = (d.get("first") or {}).get(acc, last)
            real_used = max(0.0, float(first) - float(last)) if last is not None else 0.0
            # 本地推算：来自 refresh() 算出的「倍率 × (输入-命中 + 输出)」
            local_est = (state["quota"].get(acc) or {}).get("used")
            if not local_est:
                local_est = est_of(acc)
            # 账单接口给的真实扣费优先（含缓存优惠，比推算准）
            real_cr = (state["quota"].get(acc) or {}).get("real_credits")
            if real_cr:
                local_est = float(real_cr)
            if last is None:
                # 连余额都没有：仍然把推算值显示出来，别让整行空着
                if local_est:
                    info[acc] = (None, float(local_est))
                else:
                    info[acc] = (None, 0.0)
            elif is_fresh:
                info[acc] = (float(last), real_used)
            else:
                w_last = float((d.get("w") or {}).get(acc) or 0)
                k = float((d.get("k") or {}).get(acc) or k_global or 0)
                wn = w_of(acc)
                local = max(0.0, k * max(0.0, wn - w_last))
                if not local and local_est:
                    local = float(local_est)
                info[acc] = (float(last) - local, real_used + local)
        bal = {a: v[0] for a, v in info.items()}
        used = {a: v[1] for a, v in info.items()}
        keep = set()
        for i in range(tree.topLevelItemCount()):
            it = tree.topLevelItem(i)
            if it.isExpanded():
                keep.add(it.text(0))
            for j in range(it.childCount()):
                ch = it.child(j)
                if ch.isExpanded():
                    keep.add(it.text(0) + "/" + ch.text(0).strip())
        tree.clear()
        while cards_lay.count():
            it = cards_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()

        rows = []
        for acc in names:
            mods = [m for m in (mmap.get(acc) or []) if match(acc, m, bal, used)]
            if not mods:
                continue
            calls = sum(int(attr(acc, m)[0].get("calls") or 0) for m in mods)
            rows.append((acc, mods, calls, used.get(acc, 0.0), bal.get(acc)))
        key = sort_box.currentData()
        desc = bool(state.get("desc", True))
        if key in ("used", "bal", "calls"):
            if key == "used":
                rows.sort(key=lambda r: (r[3] is None, r[3] if r[3] is not None else 0.0),
                          reverse=desc)
            elif key == "bal":
                rows.sort(key=lambda r: (r[4] is None, r[4] if r[4] is not None else 0.0),
                          reverse=desc)
            else:
                rows.sort(key=lambda r: r[2], reverse=desc)

        for acc, mods, calls, used_acc, bal_acc in rows:
            weights = {}
            for m in mods:
                t0 = attr(acc, m)[0]
                bill = max(0.0, float(t0.get("in") or 0) - float(t0.get("hit") or 0)) + float(t0.get("out") or 0)
                weights[m] = bill * (mm.get(m, 1.0))
            total_w = sum(weights.values()) or 1.0

            def _sum(key):
                return sum(int(attr(acc, m)[0].get(key) or 0) for m in mods)

            in_acc, out_acc, hit_acc = _sum("in"), _sum("out"), _sum("hit")
            hit_pct = (hit_acc / in_acc * 100.0) if in_acc else 0.0
            # 账号行状态：所有模型都可用才算"可用"
            acc_states = [status_of(acc, m) for m in mods]
            if any(s[1] is RED for s in acc_states):
                acc_st, acc_color = (acc_states[0][0] if acc_states else "-"), RED
            else:
                acc_st, acc_color = "可用", GRN
            top = QTreeWidgetItem([_disp.get(acc, acc), "● " + acc_st, str(calls), _fmt_k(in_acc), _fmt_k(out_acc),
                                   "%s (%.1f%%)" % (_fmt_k(hit_acc), hit_pct),
                                   ("%.2f" % used_acc) if used_acc else "0",
                                   ("%.2f" % bal_acc) if bal_acc is not None else "-"])
            f = top.font(0)
            f.setBold(True)
            for c in range(8):
                top.setFont(c, f)
            # 账号行白底（参考图），不加灰底
            top.setForeground(1, acc_color)
            if bal_acc is not None and bal_acc < 100:
                top.setForeground(7, RED)
            if used_acc:
                top.setForeground(6, ORG)
            tree.addTopLevelItem(top)

            for m in mods:
                t, mo, left = attr(acc, m)
                st, color = status_of(acc, m)
                mc = model_credit(acc, m, weights, total_w, used)
                tin = int(t.get("in") or 0)
                thit = int(t.get("hit") or 0)
                mhit_pct = (thit / tin * 100.0) if tin else 0.0
                node = QTreeWidgetItem(["      " + m, "● " + st, _fmt_k(t.get("calls", 0)),
                                        _fmt_k(tin), _fmt_k(t.get("out", 0)),
                                        "%s (%.1f%%)" % (_fmt_k(thit), mhit_pct),
                                        ("%.2f" % mc) if mc else "0", ""])
                node.setForeground(1, color)
                node.setToolTip(0, "%s · %s" % (acc, m))
                nf = node.font(0)
                nf.setBold(False)
                for c in range(8):
                    node.setFont(c, nf)
                if mc:
                    node.setForeground(6, ORG)
                top.addChild(node)

            # 该账号一条缓存命中都没有时，给个明确提示，别让人以为是坏了
            if calls > 0 and hit_acc == 0:
                top.setToolTip(5, "上游本次未返回缓存命中（cache_read_input_tokens=0），"
                                  "不是统计缺失")
            top.setExpanded(top.text(0) in keep)
            for j in range(top.childCount()):
                ch = top.child(j)
                if (top.text(0) + "/" + ch.text(0).strip()) in keep:
                    ch.setExpanded(True)

            # 卡片（与表格同数据；精简为账号一行 + 各模型一行，不再塞长详情）
            card = QFrame()
            card.setFrameShape(QFrame.StyledPanel)
            card.setStyleSheet("QFrame{background:#fff;border:1px solid #e8ecf0;"
                               "border-radius:8px;}")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 8, 12, 8)
            cl.setSpacing(3)
            h1 = QHBoxLayout()
            a = QLabel(acc)
            a.setFont(QFont("Microsoft YaHei", 10, QFont.Bold))
            h1.addWidget(a)
            st_lb = QLabel("● " + acc_st)
            st_lb.setStyleSheet("color:%s;font-size:12px;" % acc_color.name())
            h1.addWidget(st_lb)
            h1.addStretch(1)
            b = QLabel(("余额 %.2f" % bal_acc) if bal_acc is not None else "余额 -")
            b.setFont(QFont("Microsoft YaHei", 10, QFont.Bold))
            if bal_acc is not None and bal_acc < 100:
                b.setStyleSheet("color:#c62828")
            h1.addWidget(b)
            cl.addLayout(h1)
            for m in mods:
                t, mo, _left = attr(acc, m)
                st, color = status_of(acc, m)
                mc = model_credit(acc, m, weights, total_w, used)
                tin = int(t.get("in") or 0)
                thit = int(t.get("hit") or 0)
                hp = (thit / tin * 100.0) if tin else 0.0
                row = QLabel("    %s · 调用 %s · 入 %s / 出 %s · 命中 %s (%.1f%%) · 消耗 %s"
                             % (m, t.get("calls", 0), _fmt_k(tin),
                                _fmt_k(t.get("out", 0)), _fmt_k(thit), hp,
                                ("%.2f" % mc) if mc else "0"))
                row.setFont(QFont("Microsoft YaHei", 8))
                row.setStyleSheet("color:#5a6068;")
                cl.addWidget(row)
            cards_lay.addWidget(card)
        # 不加 addStretch：QScrollArea 里多余的 stretch 会把已有卡片压扁/推没
        state["at"] = time.time()
        ago.setText("刚刚刷新")

    _bal_refreshed = {"at": 0.0}

    def _refresh_balances(force=False):
        """把额度窗口的余额对齐到实时值：调用 _net_worker（用 balance.py 联网查询并
        写回 credits.json 的 last/first），与挂件面板同源，避免两处数字不一致。

        60 秒内不重复联网；后台线程执行，不阻塞 UI。
        """
        import threading
        if not force and time.time() - _bal_refreshed["at"] < 60:
            return
        _bal_refreshed["at"] = time.time()

        def work():
            try:
                _net_worker()
            except Exception:
                pass
            try:
                QTimer.singleShot(0, lambda: (rebuild(), ago.setText("刚刚刷新")))
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def refresh():
        """本地读取（不联网）：quota_state 快照 + 中转 usage + 倍率推算。

        消耗怎么来（不联网也能算）：
          1. 有真实余额差（首末积分）→ 直接用差额，最准
          2. 没有 → 用 倍率 × (输入-缓存命中 + 输出) / 1000 推算
        这样即使不联网、拿不到余额，也能看到今日消耗。
        """
        state["quota"] = {}
        state["today"] = {}
        # 中转 usage 是本地进程内存，不算联网（端口不通就是空）
        usage = _usage_by_account(_relay_json("/usage", timeout=2))
        # 真实用量（含缓存命中）：SSE 的 token_usage 不报缓存，
        # 这里用账单接口聚合出来的数据覆盖，命中率才是真的。
        real = {}
        try:
            import trae_billing as B
            for n in API.account_names():
                real[n] = B.day_summary(n)
        except Exception:
            real = {}
        d = _cred_state()
        rates = mult_map()          # 模型倍率（来自客户端数据库）
        for e in API.load_registry().get("accounts", []):
            name = e.get("name") or ""
            if not name:
                continue
            state["quota"][name] = {
                "balance": (d.get("last") or {}).get(name),
                "days_left": None,
            }
            state["today"][name] = {}
            u = usage.get(name) or {}
            for mm in (u.get("models") or []):
                if isinstance(mm, dict) and mm.get("model"):
                    mid = mm["model"]
                    tin = int(mm.get("in") or mm.get("prompt_tokens") or 0)
                    tout = int(mm.get("out") or mm.get("completion_tokens") or 0)
                    thit = int(mm.get("hit") or mm.get("cache_read_tokens") or 0)
                    rate = rates.get(mid)
                    billable = max(0, tin - thit) + tout
                    est = None
                    # 倍率 0 表示免费，但不是"没有倍率"。
                    # 用 is not None 判断，避免把 0 当成缺失。
                    if rate is not None:
                        est = billable / 1000.0 * float(rate)
                    state["today"][name][mid] = {
                        "in": tin, "out": tout, "hit": thit,
                        "calls": int(mm.get("calls") or 0),
                        "est": est,          # 本地推算消耗
                    }
            # 用账单接口的真实数据覆盖（含缓存命中、实际扣费）
            r = (real or {}).get(name) or {}
            rmodels = r.get("models") or {}
            if rmodels:
                # 账单里用的是显示名（DeepSeek-V4.1-Flash），
                # 而 today 的 key 是配置名（deepseek-v4.1-flash），要归一化匹配。
                def _norm(s):
                    import re as _re
                    s = str(s or "").lower()
                    s = _re.sub(r"[\(（][^)）]*[\)）]", "", s)
                    return _re.sub(r"[^a-z0-9.]", "", s)

                by_norm = {}
                for mid, slot in rmodels.items():
                    by_norm[_norm(mid)] = (mid, slot)
                for mid in list(state["today"][name]):
                    hit = by_norm.get(_norm(mid))
                    if not hit:
                        continue
                    _src, slot = hit
                    cur = state["today"][name][mid]
                    cur["in"] = int(slot.get("in") or 0)
                    cur["out"] = int(slot.get("out") or 0)
                    cur["hit"] = int(slot.get("hit") or 0)
                    cur["calls"] = int(slot.get("calls") or 0)
                    cur["real_credits"] = slot.get("credits")
                # 账单里有、但我们没配的模型也补进来
                for nm, (_src, slot) in by_norm.items():
                    matched = any(_norm(m) == nm for m in state["today"][name])
                    if matched:
                        continue
                    state["today"][name][_src] = {
                        "in": int(slot.get("in") or 0),
                        "out": int(slot.get("out") or 0),
                        "hit": int(slot.get("hit") or 0),
                        "calls": int(slot.get("calls") or 0),
                        "est": None,
                        "real_credits": slot.get("credits"),
                    }
                # 账号级真实扣费（比余额差额更准，且不依赖有没有查余额）
                if r.get("credits"):
                    state["quota"].setdefault(name, {})["real_credits"] = r["credits"]
        state["month"] = {}
        # 账号级：真实余额差优先，没有就用各模型推算之和
        first = d.get("first") or {}
        last = d.get("last") or {}
        for name in list(state["today"]):
            real = None
            f0 = first.get("%s:%s" % (name, time.strftime("%Y-%m-%d")))
            l0 = last.get(name)
            if f0 is not None and l0 is not None:
                try:
                    real = max(0.0, float(f0) - float(l0))
                except Exception:
                    real = None
            if real is None:
                ests = [v.get("est") for v in state["today"][name].values()
                        if v.get("est") is not None]
                real = round(sum(ests), 4) if ests else None
            q = state["quota"].setdefault(name, {})
            q["used"] = real
        state["at"] = time.time()
        ago.setText("刚刚刷新")
        try:
            rebuild()
        except Exception as exc:
            print("[quota] rebuild 失败: %r" % (exc,))

    def fix_cols():
        _fit_columns()

    def tick():
        fix_cols()
        if state["at"]:
            s = int(time.time() - state["at"])
            ago.setText("刚刚刷新" if s < 5 else ("%d 分钟前" % (s // 60) if s < 3600 else "很久以前"))

    def toggle_view():
        state["view"] = 1 - state["view"]
        stack.setCurrentIndex(state["view"])
        btn_view.setText("卡片" if state["view"] == 0 else "表格")
        save_ui()

    def save_ui():
        try:
            g = dlg.geometry()
            data = {"geometry": [g.x(), g.y(), g.width(), g.height()],
                    "view": state["view"], "sort": sort_box.currentData(),
                    "desc": bool(state.get("desc", True))}
            with open(UI_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
        except Exception:
            pass

    # 关闭/移动/缩放时都记一次（原版只挂了 destroyed，进程退出时可能不触发）
    try:
        dlg.destroyed.connect(lambda *_: save_ui())
        _orig_close_ev = dlg.closeEvent

        def _close_ev(ev):
            save_ui()
            try:
                return _orig_close_ev(ev)
            except Exception:
                ev.accept()
        dlg.closeEvent = _close_ev
    except Exception:
        pass

    def export():
        path, _ = QFileDialog.getSaveFileName(dlg, "导出 CSV", "quota_%s.csv" % time.strftime("%Y%m%d"),
                                              "CSV (*.csv)")
        if not path:
            return
        d = _cred_state()
        mp = mult_map()
        mm2 = models_map()
        lines = ["账号,模型,状态,今日调用,输入,输出,命中,命中率,本月调用,本月输入,剩余积分,今日消耗"]
        for acc in names:
            last = (d.get("last") or {}).get(acc)
            first = (d.get("first") or {}).get(acc, last)
            for m in (mm2.get(acc) or []):
                t, mo, _l = attr(acc, m)
                st, _c = status_of(acc, m)
                def _bill(x):
                    tt = attr(acc, x)[0]
                    return max(0.0, float(tt.get("in") or 0) - float(tt.get("hit") or 0)) + float(tt.get("out") or 0)
                tot = sum(_bill(x) * mp.get(x, 1.0) for x in (mm2.get(acc) or [])) or 1.0
                w = _bill(m) * mp.get(m, 1.0)
                used_acc = max(0.0, float(first or 0) - float(last or 0)) if last is not None else 0.0
                _in = float(t.get("in") or 0)
                _hp = (float(t.get("hit") or 0) / _in * 100.0) if _in else 0.0
                lines.append("%s,%s,%s,%s,%s,%s,%s,%.0f%%,%s,%s,%s,%.2f"
                             % (acc, m, st, t.get("calls", 0), t.get("in", 0), t.get("out", 0),
                                t.get("hit", 0), _hp, mo.get("calls", 0), mo.get("in", 0),
                                ("%.2f" % float(last)) if last is not None else "",
                                used_acc * (w / tot)))
        try:
            with open(path, "w", encoding="utf-8-sig") as f:
                f.write("\n".join(lines))
            QMessageBox.information(dlg, "导出", "已导出：%s" % path)
        except Exception as exc:
            QMessageBox.warning(dlg, "导出", "失败：%r" % (exc,))

    def net_refresh():
        """手动网络刷新：后台线程查余额，界面不卡。"""
        import threading
        btn_refresh.setEnabled(False)
        btn_refresh.setText("刷新中")
        ago.setText("正在联网查询…")
        _bal_refreshed["at"] = time.time()

        def work():
            done = _net_worker()
            def back():
                try:
                    rebuild()
                except Exception:
                    pass
                btn_refresh.setEnabled(True)
                btn_refresh.setText("刷新")
                ago.setText("刚刚刷新")
                QMessageBox.information(dlg, "刷新", "已网络刷新 %d 个账号" % done)
            QTimer.singleShot(0, back)

        threading.Thread(target=work, daemon=True).start()

    def _net_worker():
        """TRAE 版：直接调接口刷新所有账号余额，写进 quota_state。"""
        st = _cred_state()
        first = st.setdefault("first", {})
        done = 0
        today = time.strftime("%Y-%m-%d")
        for e in API.load_registry().get("accounts", []):
            name = e.get("name") or ""
            if not name:
                continue
            try:
                ent = API.TraeClient(name).entitlements()
                bal = ent.get("total_balance")
                if bal is None:
                    continue
                bal = float(bal)
                key = "%s:%s" % (name, today)
                first.setdefault(key, bal)
                done += 1
            except Exception:
                continue
        _save(QUOTA_STATE, st)
        return done

    def menu(pos):
        item = tree.itemAt(pos)
        if item is None:
            return
        acc = item.text(0).strip().split(" ")[0]
        mnu = QMenu(dlg)
        act1 = mnu.addAction("复制账号")
        act2 = mnu.addAction("刷新")
        chosen = mnu.exec_(tree.viewport().mapToGlobal(pos))
        if chosen is act1:
            from PyQt5.QtWidgets import QApplication
            QApplication.clipboard().setText(acc)
        elif chosen is act2:
            refresh()

    tree.customContextMenuRequested.connect(menu)
    btn_refresh.clicked.connect(net_refresh)
    btn_view.clicked.connect(toggle_view)
    btn_export.clicked.connect(export)
    cb_used.stateChanged.connect(lambda *_: rebuild())
    cb_avail.stateChanged.connect(lambda *_: rebuild())
    search.textChanged.connect(lambda *_: rebuild())

    # 切换排序字段时，按该字段给出最直观的默认方向（消耗/调用=降序，余额=升序）
    def _on_sort_changed(*_):
        state["desc"] = (sort_box.currentData() != "bal")
        _sync_order_btn()
        rebuild()
        save_ui()

    sort_box.currentIndexChanged.connect(_on_sort_changed)

    def _toggle_order(*_):
        state["desc"] = not state["desc"]
        _sync_order_btn()
        rebuild()
        save_ui()

    btn_order.clicked.connect(_toggle_order)

    timer = QTimer(dlg)
    timer.timeout.connect(lambda: (refresh(), tick()))
    timer.start(5000)
    tick_timer = QTimer(dlg)
    tick_timer.timeout.connect(tick)
    tick_timer.start(1000)

    # 窗口拖拽缩放时实时重算列宽，表格始终铺满、不留大片空白
    _orig_resize = dlg.resizeEvent

    def _on_resize(ev):
        try:
            _fit_columns()
        except Exception:
            pass
        if _orig_resize:
            return _orig_resize(ev)

    dlg.resizeEvent = _on_resize

    refresh()  # 纯本地快照，不联网
    # 只有「本地记忆显示今天未签到」时才联网签到；已签过就完全不碰网络
    def _check_and_sign_if_needed():
        try:
            import trae_memory as MEM
            if MEM.all_signed_today():
                return
            names = MEM.unsigned_names()
            if not names:
                return
            ago.setText("今日未签，正在联网签到…")

            def work():
                try:
                    import trae_signin as S
                    out = S.do_auto()
                    for r in (out or []):
                        if (r or {}).get("result") == "OK":
                            MEM.mark_signed(r.get("name") or "")
                except Exception as exc:
                    print("[quota] 自动签到失败: %r" % (exc,))

                def ui():
                    refresh()  # 回本地快照，不联网
                    ago.setText("刚刚刷新")
                QTimer.singleShot(0, ui)

            threading.Thread(target=work, daemon=True).start()
        except Exception:
            pass

    QTimer.singleShot(600, _check_and_sign_if_needed)
    dlg.destroyed.connect(lambda *_: save_ui())
    dlg.show()          # 非模态：独立窗口，不阻塞主挂件
    QTimer.singleShot(50, _fit_columns)
    return dlg


if __name__ == "__main__":
    from PyQt5.QtWidgets import QApplication
    app = QApplication(sys.argv)
    app.setFont(QFont("Microsoft YaHei UI", 10))
    open_quota()
    sys.exit(app.exec_())
