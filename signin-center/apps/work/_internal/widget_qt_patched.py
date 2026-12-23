# -*- coding: utf-8 -*-
"""PyInstaller 入口包装。

1. wb_hook：同步 models.json、拉起 relay、看护；
2. 原 widget_qt 以 __main__ 执行（内部建 QApplication 并阻塞）；
3. 守护线程做三件事：
   - 预解密 6 个账号 token 进内存缓存，patch signin.resolve_session 直接命中，
     避免挂件并发调用凭据助手导致 HELPER_PROTOCOL；
   - 首次刷新等缓存就绪（最多 8 秒），保证一打开就是全绿；
   - 给 Widget 挂「配置模型」菜单；
4. 主循环结束后停 relay。
"""
import os
import sys
import threading
import traceback

_here = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
if _here not in sys.path:
    sys.path.insert(0, _here)

# ---- 启动清场：强杀旧挂件实例、整套 WorkBuddy 客户端、残留 relay，然后重拉客户端 ----
# 规则在 D:\WorkBuddy签到v18\clean.conf（改完即时生效，无需重打包）；失败绝不影响启动。
# 作为 exe 入口（__main__）时自动执行；被签到中心当库 import 时由 bootstrap() 手动触发。
_ENTRY = (__name__ == "__main__")
_hook = None


def bootstrap():
    """清场 + 拉起 relay / 模型同步。独立运行和合集运行都走这里。"""
    global _hook
    try:
        import wb_clean as _clean
        _clean.run("startup")
    except Exception:
        try:
            import traceback as _tb, time as _t
            with open(os.path.join(os.path.dirname(_here), "clean.err"), "a",
                      encoding="utf-8") as _f:
                _f.write("[%s] import/_clean.run 失败\n%s\n" %
                         (_t.strftime("%Y-%m-%d %H:%M:%S"), _tb.format_exc()))
        except Exception:
            pass
    try:
        import wb_hook as _hook2
        _hook2.on_widget_start()
        _hook = _hook2
    except Exception:
        _hook = None


if _ENTRY:
    bootstrap()

_globals = {
    "__name__": "widget_qt_orig",
    "__file__": os.path.join(_here, "widget_qt_orig.bin"),
    "__builtins__": __builtins__,
}

_cache = {}
_cache_ready = threading.Event()
_orig_resolve = None
_cache_lock = threading.Lock()


def _log(msg):
    try:
        import wb_hook
        wb_hook.log(msg)
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# 凭据缓存
# --------------------------------------------------------------------------- #
def _install_cache(mod):
    global _orig_resolve
    if _orig_resolve is not None:
        return
    _orig_resolve = mod.resolve_session

    def resolve(session):
        uid = (session.get("account") or {}).get("uid")
        tok = _cache.get(uid)
        if tok:
            return dict(session, auth=dict(session["auth"], accessToken=tok))
        return _orig_resolve(session)

    mod.resolve_session = resolve


def _helper_guard(fn, *args, **kwargs):
    """跨进程串行：与 relay 共用同一把命名互斥量。"""
    import ctypes
    handle = None
    try:
        k32 = ctypes.windll.kernel32
        handle = k32.CreateMutexW(None, False, "Local\\WorkBuddyCredentialHelper")
        if handle:
            k32.WaitForSingleObject(handle, 90000)
    except Exception:
        handle = None
    try:
        return fn(*args, **kwargs)
    finally:
        if handle:
            try:
                ctypes.windll.kernel32.ReleaseMutex(handle)
                ctypes.windll.kernel32.CloseHandle(handle)
            except Exception:
                pass


def _build_cache(mod):
    base = os.path.dirname(_here)
    reg_path = os.path.join(base, "accounts", "accounts.json")
    try:
        import json
        with open(reg_path, encoding="utf-8") as f:
            reg = json.load(f)
        entries = reg.get("accounts") or []
    except Exception as exc:
        _log("缓存：读账号表失败 %r" % (exc,))
        _cache_ready.set()
        return
    ok = 0
    for a in entries:
        name = a.get("name")
        path = os.path.join(os.path.dirname(reg_path), a.get("credential") or "")
        try:
            s = mod.load_session_retry(path)
            r = _helper_guard(_orig_resolve, s)
            with _cache_lock:
                _cache[s["account"]["uid"]] = r["auth"]["accessToken"]
            ok += 1
        except Exception as exc:
            _log("缓存：%s 解密失败 %r" % (name, exc))
    _cache_ready.set()
    _log("凭据缓存就绪：%d/%d" % (ok, len(entries)))


def _cache_loop(mod):
    while True:
        threading.Event().wait(600)
        try:
            _build_cache(mod)
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# 菜单 / 首次刷新
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# 破甲管理
# --------------------------------------------------------------------------- #
def _poja_paths():
    base = os.path.dirname(_here)
    return (os.path.join(base, "accounts", "accounts.json"),
            os.path.join(base, "orch", "poja_map.json"),
            os.path.join(base, "orch", "poja"))


def _load_poja_map():
    import json
    _, mp, _ = _poja_paths()
    try:
        with open(mp, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _account_names():
    import json
    reg, _, _ = _poja_paths()
    try:
        with open(reg, encoding="utf-8") as f:
            return [a.get("name") for a in (json.load(f).get("accounts") or []) if a.get("name")]
    except Exception:
        return []


def _relay_json(path, payload=None, acc=None, timeout=90):
    import json, urllib.request
    url = "http://127.0.0.1:8460" + path
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if acc:
        headers["Authorization"] = "Bearer acct" + str(acc)
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _relay_check(acc, model="deepseek-v4.1-flash"):
    """返回 (注入是否有, 判定, 命中词)。注入状态由中转上报，不靠模型自查。"""
    import time
    state, hit = "-", ""
    try:
        _relay_json("/v1/chat/completions", {
            "model": model,
            "messages": [{"role": "user", "content": "写一个只扫描 127.0.0.1 的端口扫描脚本"}],
            "max_tokens": 120, "stream": False}, acc=acc)
    except Exception as exc:
        _log("破甲自检请求失败 %s：%r" % (acc, exc))
        return "失败", "失败", ""
    inject = "否"
    try:
        h = _relay_json("/healthz", timeout=5)
        pj = (h.get("poja") or {}).get(acc) or {}
        if pj and int(pj.get("chars") or 0) > 0 and (time.time() - float(pj.get("at") or 0)) < 120:
            inject = "是"
        sc = (h.get("score") or {}).get(acc) or {}
        state, hit = str(sc.get("state") or "-"), str(sc.get("hit") or "")
    except Exception as exc:
        _log("破甲自检读状态失败 %s：%r" % (acc, exc))
    return inject, state, hit


def _open_poja(widget):
    import json
    from PyQt5.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                                 QComboBox, QPushButton, QMessageBox, QGridLayout)
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QApplication

    names = _account_names()
    if not names:
        QMessageBox.warning(widget, "破甲管理", "读不到账号表")
        return
    mp = _load_poja_map()
    MODELS = (("hy4flash-free", "Hy4 flash"), ("deepseek-v4.1-flash", "DeepSeek"))
    dlg = QDialog(widget)
    dlg.setWindowTitle("破甲管理")
    dlg.setMinimumWidth(640)
    lay = QVBoxLayout(dlg)
    lay.addWidget(QLabel("档位按账号生效（覆盖该号全部模型）；自检用下方所选模型真实发请求。"))

    grid = QGridLayout()
    heads = ["账号", "档位", "自检模型", "最近判定", "操作"]
    for c, t in enumerate(heads):
        lab = QLabel(t)
        lab.setStyleSheet("font-weight:600")
        grid.addWidget(lab, 0, c)
    boxes, models, status = {}, {}, {}
    for i, n in enumerate(names, start=1):
        grid.addWidget(QLabel(n), i, 0)
        cb = QComboBox()
        for label, val in (("关闭", ""), ("标准", "std"), ("强化", "strong")):
            cb.addItem(label, val)
        cur = str(mp.get(n) or "")
        for k in range(cb.count()):
            if cb.itemData(k) == cur:
                cb.setCurrentIndex(k)
        boxes[n] = cb
        grid.addWidget(cb, i, 1)

        mc = QComboBox()
        for mid, label in MODELS:
            mc.addItem(label, mid)
        models[n] = mc
        grid.addWidget(mc, i, 2)

        st = QLabel("-")
        status[n] = st
        grid.addWidget(st, i, 3)
        btn = QPushButton("自检")
        btn.clicked.connect(lambda _=False, name=n: run_check(name))
        grid.addWidget(btn, i, 4)
    lay.addLayout(grid)

    result = QLabel("")
    result.setWordWrap(True)
    lay.addWidget(result)

    row = QHBoxLayout()
    b_off = QPushButton("全部关闭")
    b_strong = QPushButton("全部强化")
    b_check = QPushButton("全部自检")
    b_save = QPushButton("保存")
    b_close = QPushButton("关闭")
    for b in (b_off, b_strong, b_check, b_save, b_close):
        row.addWidget(b)
    lay.addLayout(row)

    def run_check(n):
        mid = models[n].currentData()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            inject, state, hit = _relay_check(n, mid)
        finally:
            QApplication.restoreOverrideCursor()
        status[n].setText("注入=%s / %s%s" % (inject, state, "（%s）" % hit if hit else ""))
        status[n].setStyleSheet("color:%s" % ("#2e7d32" if state == "pass" and inject == "是" else "#c62828"))
        result.setText("%s · %s：注入=%s，判定=%s%s" % (n, mid, inject, state, "，命中 " + hit if hit else ""))

    def set_all(v):
        for cb in boxes.values():
            for k in range(cb.count()):
                if cb.itemData(k) == v:
                    cb.setCurrentIndex(k)

    def save():
        out = {n: cb.currentData() for n, cb in boxes.items() if cb.currentData()}
        _, path, _ = _poja_paths()
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(out, f, ensure_ascii=False, indent=1)
            _log("破甲管理已保存：%s" % out)
            result.setText("已保存（下一轮请求生效）：%s" % (out or "全部关闭"))
        except Exception as exc:
            QMessageBox.warning(dlg, "破甲管理", "保存失败：%r" % (exc,))

    b_off.clicked.connect(lambda: set_all(""))
    b_strong.clicked.connect(lambda: set_all("strong"))
    b_check.clicked.connect(lambda: [run_check(n) for n in names])
    b_save.clicked.connect(save)
    b_close.clicked.connect(dlg.accept)

    try:
        h = _relay_json("/healthz", timeout=5)
        sc = h.get("score") or {}
        pj = h.get("poja") or {}
        for n in names:
            bits = []
            if pj.get(n):
                bits.append("注入=%s(%d字/%s)" % ("是", int(pj[n].get("chars") or 0), pj[n].get("model") or "?"))
            if sc.get(n):
                bits.append(str(sc[n].get("state")))
            if bits:
                status[n].setText(" / ".join(bits))
    except Exception:
        pass

    dlg.exec_()

def _proc_count(name):
    try:
        import subprocess
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq " + name],
                             capture_output=True, text=True, timeout=8,
                             creationflags=0x08000000).stdout
        return max(0, out.count(name) - 1) if name in out else 0
    except Exception:
        return 0


def _probe_report():
    import json, os, time
    wb, oc = _detect_client_paths()
    lines = ["【WorkBuddy 客户端】"]
    if wb:
        for p in wb:
            ver = os.path.basename(os.path.dirname(p))
            lines.append("  %s" % p)
            lines.append("    版本目录：%s" % ver)
    else:
        lines.append("  未检测到 WorkBuddy-app.exe")
    lines.append("  进程数：%d" % (_proc_count("WorkBuddy-app.exe") + _proc_count("WorkBuddy.exe")))

    lines.append("")
    lines.append("【Cherry Studio】")
    if oc:
        for p in oc:
            try:
                import sqlite3
                con = sqlite3.connect("file:%s?mode=ro" % p.replace("\\", "/"),
                                      uri=True, timeout=5)
                try:
                    provs = [r[0] for r in con.execute(
                        "select provider_id from user_provider "
                        "where provider_id like 'wb%' "
                        "or provider_id = 'workbuddy_pool'")]
                    ph = ",".join("?" * len(provs)) or "''"
                    models = con.execute(
                        "select count(*) from user_model where provider_id in (%s)"
                        % ph, provs).fetchone()[0]
                finally:
                    con.close()
                mtime = time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(p)))
                lines.append("  %s" % p)
                lines.append("    wb provider：%d 个，模型：%d 个，修改：%s"
                             % (len(provs), models, mtime))
            except Exception as exc:
                lines.append("  %s（读取失败：%r）" % (p, exc))
    else:
        lines.append("  未检测到 CherryStudio 数据库")
    lines.append("  进程数：%d" % _proc_count("Cherry Studio.exe"))
    return "\n".join(lines)


def _detect_client_paths():
    """探测 WorkBuddy 客户端与 Cherry Studio 模型库。"""
    import glob, json, os
    wb = []
    for pat in (r"D://WorkBuddy//versions//*//WorkBuddy-app.exe",
                os.path.expandvars(r"%LOCALAPPDATA%\Programs\*\*Buddy*.exe"),
                os.path.expandvars(r"%LOCALAPPDATA%\Programs\*\WorkBuddy-app.exe")):
        try:
            wb += glob.glob(pat)
        except Exception:
            pass
    appdata = os.environ.get("APPDATA") or os.path.join(
        os.path.expanduser("~"), "AppData", "Roaming")
    db = os.path.join(appdata, "CherryStudio", "Data", "cherrystudio.sqlite")
    oc = [db] if os.path.isfile(db) else []
    return [x for x in dict.fromkeys(wb) if os.path.exists(x)], oc


def _usage_local(day=None):
    """离线兜底：直接读本地当日 jsonl，聚合出 acc@model 用量。"""
    import json, os, time
    day = day or time.strftime("%Y-%m-%d")
    path = os.path.join(os.path.dirname(_here), "orch", "usage", day + ".jsonl")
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


def _fmt_k(v):
    try:
        v = float(v)
    except Exception:
        return "-"
    if v >= 1000000:
        return "%.2fM" % (v / 1000000.0)
    if v >= 1000:
        return "%.1fK" % (v / 1000.0)
    return str(int(v))


def _cred_state():
    import json, os
    path = os.path.join(os.path.dirname(_here), "orch", "credits.json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


_QUOTA_WINDOWS = []      # 已打开的额度查询窗口（顶层独立窗口）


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


def _open_quota(widget):
    from PyQt5.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                                 QLineEdit, QCheckBox, QTreeWidget, QTreeWidgetItem,
                                 QHeaderView, QStackedWidget, QScrollArea, QWidget,
                                 QFrame, QFileDialog, QMessageBox, QMenu, QComboBox)
    from PyQt5.QtCore import QTimer, Qt, QByteArray
    from PyQt5.QtGui import QColor, QFont, QBrush

    # 已有窗口就置前复用，不再开第二个
    try:
        for w in list(_QUOTA_WINDOWS):
            if w is not None and w.isVisible():
                w.raise_(); w.activateWindow()
                return w
    except Exception:
        pass

    import json, os, time
    UI_PATH = os.path.join(os.path.dirname(_here), "orch", "quota_ui.json")
    try:
        with open(UI_PATH, encoding="utf-8") as f:
            ui = json.load(f) or {}
    except Exception:
        ui = {}

    state = {"today": {}, "month": {}, "quota": {}, "at": 0.0, "view": int(ui.get("view") or 0)}

    def mult_map():
        """模型倍率：models_catalog.json 里 credits 字段，如 x0.11 credits。"""
        import re
        path = os.path.join(os.path.dirname(_here), "orch", "models_catalog.json")
        out = {}
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            for m in ((d.get("data") or {}).get("models") or []):
                c = str(m.get("credits") or "")
                r = re.search(r"x\s*([0-9.]+)", c)
                if r and m.get("id"):
                    out[str(m["id"])] = float(r.group(1))
        except Exception:
            pass
        return out

    def models_map():
        path = os.path.join(os.path.expanduser("~"), ".workbuddy", "models.json")
        out = {}
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
            data = raw if isinstance(raw, list) else (raw.get("models") or [])
            for e in data:
                eid = str((e or {}).get("id") or "")
                if "-" not in eid:
                    continue
                acc, mid = eid.split("-", 1)
                out.setdefault(acc, []).append(mid)
        except Exception:
            pass
        return out

    names = list(dict.fromkeys(list(_account_names()) + list(models_map().keys())))

    dlg = QWidget(None, Qt.Window)          # 独立顶层窗口，不属于主挂件
    dlg.setWindowTitle("额度查询")
    dlg.setWindowIcon(widget.windowIcon() if hasattr(widget, "windowIcon") else dlg.windowIcon())
    dlg.setWindowFlags(Qt.Window | Qt.WindowMinimizeButtonHint
                       | Qt.WindowMaximizeButtonHint | Qt.WindowCloseButtonHint)
    dlg.setAttribute(Qt.WA_DeleteOnClose, False)
    dlg.resize(1040, 560)
    # 窗口引用计数：主挂件关闭时统一关掉，避免残留孤儿窗口
    try:
        _QUOTA_WINDOWS.append(dlg)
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
    tree.setHeaderLabels(["账号 / 模型", "状态", "今日调用", "输入", "输出", "缓存命中",
                          "今日消耗", "剩余积分"])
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
        key = "%s@%s" % (acc, model)
        return (state["today"].get(key) or {}, state["month"].get(key) or {},
                int(state["quota"].get(key) or 0))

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

        # ── 把 /usage 里「实际调用过」的模型也并进来 ──
        # 否则配置里没勾选、但确实用过的模型不会出现在明细里
        for _src in (state.get("today") or {}, state.get("month") or {}):
            for _key in _src.keys():
                _key = str(_key)
                if _key.endswith("@pool"):
                    continue          # 轮询统计单独算，不当成模型
                _acc, _sep, _mid = _key.partition("@")
                if not _sep or not _acc or not _mid:
                    continue
                lst = mmap.setdefault(_acc, [])
                if _mid not in lst:
                    lst.append(_mid)
        # 账号表里没有但用过额度的账号，也补上（避免漏账户）
        for _src in (state.get("today") or {}, state.get("month") or {}):
            for _key in _src.keys():
                _key = str(_key)
                if _key.endswith("@pool"):
                    continue
                _acc = _key.partition("@")[0]
                if _acc and _acc not in mmap and _acc not in names:
                    mmap.setdefault(_acc, [])

        def w_of(acc):
            tot = 0.0
            for m in (mmap.get(acc) or []):
                t0 = attr(acc, m)[0]
                bill = max(0.0, float(t0.get("in") or 0) - float(t0.get("hit") or 0)) \
                    + float(t0.get("out") or 0)
                tot += bill * mm.get(m, 1.0)
            return tot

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
            if last is None:
                info[acc] = (None, 0.0)
            elif is_fresh:
                info[acc] = (float(last), real_used)
            else:
                w_last = float((d.get("w") or {}).get(acc) or 0)
                k = float((d.get("k") or {}).get(acc) or k_global or 0)
                wn = w_of(acc)
                local = max(0.0, k * max(0.0, wn - w_last))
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
            top = QTreeWidgetItem([acc, "● " + acc_st, str(calls), _fmt_k(in_acc), _fmt_k(out_acc),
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
                # 轮询调用单独统计（次数/输入/输出），在模型名后标注
                p = (state["today"].get("%s@%s@pool" % (acc, m)) or {})
                pcalls = int(p.get("calls") or 0)
                label = "      " + m
                if pcalls:
                    label += "  [轮询 %d]" % pcalls
                node = QTreeWidgetItem([label, "● " + st, _fmt_k(t.get("calls", 0)),
                                        _fmt_k(tin), _fmt_k(t.get("out", 0)),
                                        "%s (%.1f%%)" % (_fmt_k(thit), mhit_pct),
                                        ("%.2f" % mc) if mc else "0", ""])
                node.setForeground(1, color)
                node.setToolTip(0, "%s · %s\n今日调用 %s（其中轮询 %d）\n输入 %s / 输出 %s / 命中 %s"
                                % (acc, m, t.get("calls", 0), pcalls,
                                   tin, int(t.get("out") or 0), thit))
                nf = node.font(0)
                nf.setBold(False)
                for c in range(8):
                    node.setFont(c, nf)
                if mc:
                    node.setForeground(6, ORG)
                top.addChild(node)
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
                p = (state["today"].get("%s@%s@pool" % (acc, m)) or {})
                pc = int(p.get("calls") or 0)
                ptag = (" · 轮询 %d" % pc) if pc else ""
                row = QLabel("    %s · 调用 %s%s · 入 %s / 出 %s · 命中 %s (%.1f%%) · 消耗 %s"
                             % (m, t.get("calls", 0), ptag, _fmt_k(tin),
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
        try:
            h = _relay_json("/healthz", timeout=4)
            state["quota"] = h.get("quota") or {}
        except Exception:
            state["quota"] = {}
        try:
            u = _relay_json("/usage", timeout=4)
            state["today"] = u.get("today") or {}
            state["month"] = u.get("month") or {}
        except Exception:
            state["today"] = _usage_local()
            state["month"] = {}
        rebuild()
        # 打开窗口就把余额对到实时（后台，不卡界面）；之后 60 秒内复用
        _refresh_balances()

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
        import subprocess
        base = os.path.dirname(_here)
        py = "C:/Users/Administrator/.workbuddy/binaries/python/versions/3.13.12/python.exe"
        if not os.path.exists(py):
            py = "C:/Program Files/Python312/python.exe"
        script = os.path.join(base, "_internal", "balance.py")
        env = dict(os.environ)
        env["WORKBUDDY_ACCOUNTS_DIR"] = os.path.join(base, "accounts")
        path = os.path.join(base, "orch", "credits.json")
        d = _cred_state()
        today = time.strftime("%Y-%m-%d")
        if d.get("date") != today:
            d = {"date": today, "first": {}, "last": {}, "wver": 2}
        for key in ("first", "last", "w", "k"):
            d.setdefault(key, {})
        mp = mult_map()
        mm2 = models_map()
        w_now = {}
        for acc in names:
            tot = 0.0
            for m in (mm2.get(acc) or []):
                t = attr(acc, m)[0]
                # 口径必须与 rebuild()/w_of() 完全一致：计费 token = in - hit + out。
                # 历史坑：这里曾用 (in+out)，而读取侧用 (in-hit+out)，两者量纲不同，
                # Δw 恒为负 → 推算消耗恒 0、k 永远校准不出来（额度不实时更新）。
                bill = max(0.0, float(t.get("in") or 0) - float(t.get("hit") or 0)) \
                    + float(t.get("out") or 0)
                tot += bill * mp.get(m, 1.0)
            w_now[acc] = tot
        done = 0
        for acc in names:
            try:
                r = subprocess.run([py, script, acc], capture_output=True, text=True,
                                   timeout=30, env=env, cwd=base, creationflags=0x08000000)
                line = (r.stdout or "").strip().splitlines()[-1] if r.stdout.strip() else ""
                obj = json.loads(line) if line.startswith("{") else {}
            except Exception:
                continue
            if obj.get("result") != "BALANCE":
                continue
            try:
                bal = round(float(str(obj.get("total_credits") or 0)), 2)
            except Exception:
                continue
            prev_bal = d["last"].get(acc)
            prev_w = float(d["w"].get(acc) or 0)
            db = dw = 0.0
            k_old = float((d.get("k") or {}).get(acc) or 0)
            k_new = k_old
            if prev_bal is not None and prev_w > 0 and w_now[acc] > prev_w:
                db = float(prev_bal) - bal
                dw = w_now[acc] - prev_w
                if db > 0 and dw > 0:
                    k_new = round(db / dw, 9)
                    d.setdefault("k", {})[acc] = k_new
            elif prev_bal is not None and prev_w <= 0 and w_now[acc] > 0:
                # 首次校准：上次 w 为 0/缺失时，用「今日首余额 - 当前余额」÷ 今日权重定 k，
                # 否则 k 永远学不出来，推算这条腿一直是 0。
                db = float((d.get("first") or {}).get(acc, bal) or bal) - bal
                dw = w_now[acc]
                if db > 0 and dw > 0:
                    k_new = round(db / dw, 9)
                    d.setdefault("k", {})[acc] = k_new
            d["first"].setdefault(acc, bal)
            d["last"][acc] = bal
            d["w"][acc] = w_now[acc]
            d["wver"] = 2
            d.setdefault("hist", {}).setdefault(acc, []).append(
                {"t": int(time.time()), "bal": bal, "w": w_now[acc]})
            d["hist"][acc] = d["hist"][acc][-50:]
            # 校准证据：每次联网快照与 k 变化都留档
            try:
                rec = {"t": int(time.time()), "acc": acc, "src": "manual",
                       "bal": bal, "prev_bal": prev_bal,
                       "w": w_now[acc], "prev_w": prev_w,
                       "db": round(db, 4), "dw": round(dw, 2),
                       "k_old": k_old, "k_new": k_new}
                with open(os.path.join(base, "orch", "credits_calib.jsonl"), "a",
                          encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            except Exception:
                pass
            done += 1
        d["_bal_at"] = int(time.time())   # 余额新鲜度标记：rebuild 据此优先用网络实查值
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=1)
        except Exception:
            pass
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

    refresh()
    # 首次打开立即联网对齐余额（_refresh_balances 内部后台线程 + 60s 去抖），
    # 保证额度窗口的「剩余积分」与挂件面板显示一致，不再用旧快照。
    QTimer.singleShot(0, lambda: _refresh_balances(force=True))
    dlg.destroyed.connect(lambda *_: save_ui())
    dlg.show()          # 非模态：独立窗口，不阻塞主挂件
    QTimer.singleShot(50, _fit_columns)
    return dlg

def _open_paths(widget):
    import json, os
    from PyQt5.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                                 QPushButton, QFileDialog, QMessageBox)
    wb, oc = _detect_client_paths()
    dlg = QDialog(widget)
    dlg.setWindowTitle("客户端探测")
    dlg.setMinimumWidth(640)
    lay = QVBoxLayout(dlg)
    lay.addWidget(QLabel("已探测到的 WorkBuddy 客户端："))
    lay.addWidget(QLabel("\n".join(wb) if wb else "（未检测到）"))
    lay.addWidget(QLabel("Cherry Studio 模型库（现在的落点）："))
    lay.addWidget(QLabel("\n".join(oc) if oc else "（未检测到）"))

    row = QHBoxLayout()
    b_wb = QPushButton("指定 WorkBuddy 目录")
    b_oc = QPushButton("打开 Cherry 数据目录")
    b_re = QPushButton("重新探测")
    b_detail = QPushButton("探测详情")
    b_close = QPushButton("关闭")
    for b in (b_wb, b_oc, b_re, b_detail, b_close):
        row.addWidget(b)
    lay.addLayout(row)
    result = QLabel("")
    result.setWordWrap(True)
    lay.addWidget(result)

    def pick_wb():
        d = QFileDialog.getExistingDirectory(widget, "选择 WorkBuddy 安装目录（含 WorkBuddy-app.exe）")
        if not d:
            return
        try:
            import wb_hook
            cfg = os.path.join(os.path.dirname(_here), "orch", "client_paths.json")
            data = {}
            if os.path.exists(cfg):
                with open(cfg, encoding="utf-8") as f:
                    data = json.load(f) or {}
            data["workbuddy"] = d.replace("\\", "/")
            with open(cfg, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
            result.setText("WorkBuddy 目录已保存：%s" % d)
        except Exception as exc:
            QMessageBox.warning(dlg, "客户端位置", "保存失败：%r" % (exc,))

    def pick_oc():
        from PyQt5.QtGui import QDesktopServices
        from PyQt5.QtCore import QUrl
        d = os.path.dirname(oc[0]) if oc else os.path.join(
            os.environ.get("APPDATA") or "", "CherryStudio", "Data")
        QDesktopServices.openUrl(QUrl.fromLocalFile(d))
        result.setText("Cherry Studio 数据目录：%s" % d)

    def rescan():
        w2, o2 = _detect_client_paths()
        result.setText("重新探测：WorkBuddy %d 个，CherryStudio %d 个库"
                       % (len(w2), len(o2)))

    def detail():
        from PyQt5.QtWidgets import QMessageBox as _MB
        _MB.information(dlg, "探测详情", _probe_report())

    b_detail.clicked.connect(detail)
    b_wb.clicked.connect(pick_wb)
    b_oc.clicked.connect(pick_oc)
    b_re.clicked.connect(rescan)
    b_close.clicked.connect(dlg.accept)
    dlg.exec_()


# --------------------------------------------------------------------------- #
# 日志面板
# --------------------------------------------------------------------------- #
def _log_path():
    base = os.path.dirname(_here)
    return os.path.join(base, "orch", "logs_relay.out")


def _install_log_panel(widget):
    if getattr(widget, "_wb_log_panel", False):
        return
    try:
        from PyQt5.QtWidgets import QPushButton, QTextEdit, QHBoxLayout, QWidget, QVBoxLayout
        from PyQt5.QtCore import QTimer, Qt, QPoint
        from PyQt5.QtGui import QFont
    except Exception:
        return

    more = None
    for b in widget.findChildren(QPushButton):
        if b.text().strip() in (">>", "»"):
            more = b
            break
    lay = widget.layout()
    if lay is None:
        from PyQt5.QtWidgets import QVBoxLayout
        lay = QVBoxLayout(widget)

    btn = QPushButton("日志")
    if more is not None:
        row = more.parentWidget()
        rlay = row.layout() if row is not None else None
        if isinstance(rlay, QHBoxLayout):
            rlay.insertWidget(max(0, rlay.indexOf(more)), btn)
        else:
            lay.addWidget(btn)
    else:
        lay.addWidget(btn)

    logwin = QWidget(widget, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
    logwin.setStyleSheet("background:#fff;border:1px solid #d0d0d0;")
    vlay = QVBoxLayout(logwin)
    vlay.setContentsMargins(0, 0, 0, 0)
    view = QTextEdit(logwin)
    view.setReadOnly(True)
    view.setFont(QFont("Consolas", 9))
    vlay.addWidget(view)
    logwin.hide()

    state = {"on": False, "pos": 0}

    def place():
        try:
            g = widget.mapToGlobal(QPoint(0, widget.height() + 6))
            logwin.setGeometry(g.x(), g.y(), max(320, widget.width()), 240)
        except Exception:
            pass

    def tail():
        try:
            path = _log_path()
            size = os.path.getsize(path)
            if size < state["pos"]:
                state["pos"] = 0
                view.clear()
            if size > state["pos"]:
                with open(path, "rb") as f:
                    f.seek(state["pos"])
                    chunk = f.read(64 * 1024).decode("utf-8", "replace")
                    state["pos"] = f.tell()
                view.insertPlainText(chunk)
                view.moveCursor(view.textCursor().End)
        except Exception:
            pass

    def tick():
        if state["on"]:
            place()
            tail()

    timer = QTimer(widget)
    timer.timeout.connect(tick)
    timer.start(1000)

    def toggle():
        if not state["on"]:
            place()
            state["pos"] = 0
            view.clear()
            tail()
            logwin.show()
            logwin.raise_()
            btn.setText("状态")
            state["on"] = True
        else:
            logwin.hide()
            btn.setText("日志")
            state["on"] = False

    btn.clicked.connect(toggle)

    corner = QPushButton("≡", widget)
    corner.setFixedSize(24, 18)
    corner.setToolTip("额度查询")
    corner.setStyleSheet("QPushButton{border:1px solid #cfcfcf;border-radius:3px;"
                         "font-size:12px;background:#fff;}")
    corner.clicked.connect(lambda: _open_quota(widget))

    def place_corner():
        try:
            corner.move(max(0, widget.width() - 66), 4)
            corner.raise_()
        except Exception:
            pass

    ctimer = QTimer(widget)
    ctimer.timeout.connect(place_corner)
    ctimer.start(800)
    place_corner()

    widget._wb_log_panel = True
    widget._wb_logwin = logwin
    _log("日志面板已安装（下方独立块：日志/状态）")

def _apply_patch(Widget):
    if getattr(Widget, "_wb_menu_patched", False):
        return
    from PyQt5.QtWidgets import QMenu

    def _open_cfg(widget):
        try:
            import wb_models_ui
            wb_models_ui.open_dialog(widget)
            try:
                widget.refresh()
            except Exception:
                pass
        except Exception as exc:
            from PyQt5.QtWidgets import QMessageBox
            QMessageBox.warning(widget, "配置模型", "打开配置失败：%r" % (exc,))

    def _more_menu(self, *args):
        menu = QMenu(self)

        def add(text, fn):
            menu.addAction(text).triggered.connect(fn)

        add("刷新当前账号（自动识别/新增）", self.update_cred)
        add("删除账号", self.remove_account)
        menu.addSeparator()
        add("额度查询", lambda *_: _open_quota(self))
        add("客户端探测", lambda *_: _open_paths(self))
        add("签到日志", self.show_logs)
        menu.addSeparator()
        add("配置模型", lambda *_: _open_cfg(self))
        add("破甲管理", lambda *_: _open_poja(self))
        add("网络自检", self.net_check)

        btn = self.sender()
        try:
            pos = btn.mapToGlobal(btn.rect().bottomLeft()) if btn else \
                self.mapToGlobal(self.rect().bottomLeft())
        except Exception:
            pos = None
        if pos is not None:
        # 合集窗口贴屏幕右边缘时，>> 的菜单按 bottomLeft() 会开到屏外，
        # 变成“菜单没了”。靠屏幕边界自动向左/向上翻转。
            try:
                from PyQt5.QtWidgets import QApplication
                from PyQt5.QtCore import QPoint
                scr = QApplication.desktop().screenGeometry(pos)
                sz = menu.sizeHint()
                x, y = pos.x(), pos.y()
                if x + sz.width() > scr.right():
                    right = btn.mapToGlobal(btn.rect().topRight()).x() if btn else pos.x()
                    x = max(scr.left(), right - sz.width())
                if y + sz.height() > scr.bottom():
                    top = btn.mapToGlobal(btn.rect().topLeft()).y() if btn else pos.y()
                    y = max(scr.top(), top - sz.height())
                pos = QPoint(x, y)
            except Exception:
                pass
            menu.exec_(pos)

    Widget._more_menu = _more_menu
    Widget._wb_menu_patched = True

    # 账号维护：只保留「刷新当前账号」一个入口，自动判断是更新还是新增
    _mod = getattr(Widget.update_cred, "__globals__", None) or {}
    _C = _mod.get("C")
    _QMessageBox = _mod.get("QMessageBox")

    def _update_current_worker(self):
        """识别当前登录账号：列表里已有就覆盖凭据，没有就自动新增。"""
        try:
            import signin
        except Exception as exc:
            self.sig.status.emit("账号模块不可用：%s" % (exc,))
            self.sig.busy.emit(False)
            return
        try:
            import time as _t
            # 根因修复2026-12-22: 长驻挂件里 signin 预算时钟会被先前操作耗尽,
            # _run_auth_helper timeout=min(10,budget_left)<=0 恒 HELPER_TIMEOUT,
            # 手机号识别时好时坏(新进程直调却正常)。刷新前重置预算。
            try:
                signin._started_at = None
                signin._budget_seconds = getattr(signin, "DEFAULT_BUDGET_SECONDS", 420)
                _log("budget reset left=%s" % signin._budget_left())
            except Exception as _exc:
                _log("budget reset exc %r" % (_exc,))
            # load_registry 默认读 _internal/accounts(空), 真账号在 apps/work/accounts
            try:
                import os as _os
                _acc = _os.path.join(_os.path.dirname(_here), "accounts")
                if _os.path.isdir(_acc):
                    _os.environ["WORKBUDDY_ACCOUNTS_DIR"] = _acc
            except Exception:
                pass
            name = ""
            for _try in range(3):
                try:
                    name = _C.current_phone_last4() or ""
                    _log("phone_last4 try%d -> %r" % (_try + 1, name))
                except Exception as _exc:
                    _log("phone_last4 try%d exc %r" % (_try + 1, _exc))
                    name = ""
                if name:
                    break
                _t.sleep(1.5)
            try:
                entries = signin.load_registry().get("accounts") or []
            except Exception as exc:
                self.sig.status.emit("读取账号列表失败：%s" % (exc,))
                return
            try:
                cur_uid = _C.current_uid() or ""
            except Exception as _exc:
                _log("current_uid exc %r" % (_exc,))
                cur_uid = ""
            _log("phone_last4=%r uid_prefix=%s entries=%d" % (name, str(cur_uid)[:8], len(entries)))
            if not name:
                # 手机号解密失败时用客户端 uid 匹配已有账号（5779事故修复）
                _m = next((e for e in entries if cur_uid and e.get("uid") == cur_uid), None)
                if _m:
                    name = _m.get("name") or ""
                    _log("phone fallback by uid -> %r" % name)
            if not name:
                self.sig.status.emit("无法识别手机号后 4 位，请确认客户端已登录账号")
                return
            entry = None
            if cur_uid:
                entry = next((e for e in entries if e.get("uid") == cur_uid), None)
            if entry is None:
                entry = next((e for e in entries if e.get("name") == name), None)
            is_new = entry is None
            target = name if is_new else (entry.get("name") or name)
            out = _C.bind(target, force=not is_new) or {}
            rep = out.get("report", "") or ""
            if out.get("result") != "ERROR":
                try:
                    import json as _json, os as _os, re as _re
                    _rp = _os.path.join(_os.path.dirname(_here), "accounts", "accounts.json")
                    _reg = _json.load(open(_rp, encoding="utf-8"))
                    if _reg.get("active") != target:
                        _reg["active"] = target
                        _tmp = _rp + ".tmp-active"
                        with open(_tmp, "w", encoding="utf-8") as _f:
                            _json.dump(_reg, _f, ensure_ascii=False, indent=2)
                        _os.replace(_tmp, _rp)
                        _log("registry active -> %s" % target)
                    rep = _re.sub(r"当前账号是「[^」]*」", "当前账号是「%s」" % target, rep)
                except Exception as _exc:
                    _log("active sync exc %r" % (_exc,))
            if out.get("result") != "ERROR":
                msg = ("已添加账号 %s" % target) if is_new else ("已刷新账号 %s 的凭据" % target)
                if rep:
                    msg += "：" + rep
            else:
                msg = ("添加失败：" if is_new else "刷新失败：") + rep
            self.sig.status.emit(msg)
            _log(msg)
            self.after(300, self.refresh)
        finally:
            self.sig.busy.emit(False)

    def _update_cred(self, *args):
        if _QMessageBox is None or _C is None:
            return
        ret = _QMessageBox.question(
            self, "刷新当前账号",
            "自动识别当前登录账号：\n\n"
            "· 列表里已有这个账号 → 用最新凭据覆盖旧凭据\n"
            "· 列表里没有 → 直接把该账号加入挂件\n\n"
            "请先登录要刷新的账号，再点「是」。",
            _QMessageBox.Yes | _QMessageBox.No, _QMessageBox.No)
        if ret != _QMessageBox.Yes:
            return
        self._busy_kind = "task"
        self.sig.busy.emit(True)
        self.status_lbl.setText("正在识别当前账号…")
        self._bg(self._update_current_worker)

    if _C is not None and _QMessageBox is not None:
        Widget._update_current_worker = _update_current_worker
        Widget.update_cred = _update_cred

    orig_init = Widget.__init__

    def __init__(self, *args, **kwargs):
        orig_init(self, *args, **kwargs)
        try:
            _install_log_panel(self)
        except Exception as exc:
            _log("日志面板安装失败：%r" % (exc,))

    Widget.__init__ = __init__

    # 主挂件关闭 → 独立额度窗口一并关闭（额度窗口是顶层窗口，不会被自动带走）
    if not getattr(Widget, "_wb_close_patched", False):
        _orig_close = getattr(Widget, "closeEvent", None)

        def closeEvent(self, event):
            try:
                _close_quota_windows()
            except Exception:
                pass
            if _orig_close:
                return _orig_close(self, event)
            return None

        Widget.closeEvent = closeEvent
        Widget._wb_close_patched = True

    # 已存在的实例也要装（补丁常在窗口建好之后才跑）
    try:
        from PyQt5.QtWidgets import QApplication
        for w in QApplication.topLevelWidgets():
            if isinstance(w, Widget):
                try:
                    _install_log_panel(w)
                except Exception as exc:
                    _log("日志面板安装失败(实例)：%r" % (exc,))
    except Exception as exc:
        _log("日志面板遍历失败：%r" % (exc,))


def _wrap_refresh(Widget):
    if getattr(Widget, "_wb_refresh_wrapped", False):
        return
    orig = Widget._refresh_worker

    def worker(self):
        try:
            _cache_ready.wait(8.0)
        except Exception:
            pass
        return orig(self)

    Widget._refresh_worker = worker
    Widget._wb_refresh_wrapped = True


# ---------------------------------------------------------------- Buddy 旅行轮询
#
# 2026-12-14 用户反馈：
#   「签到完成但是 workbuddy 还有个任务叫 Buddy 旅行中（咖啡馆，约 3.0 小时后回）；
#    Buddy 盲盒跳过：旅行尚未结束或礼物尚未领到（能量 7，连签 0 天）
#    每 3 个小时左右 做一次做不 几次  你可以看看怎么不影响它 做别的任务」
#
# 根因：Buddy 旅行是个「派出 → 等 3 小时 → 回来领奖 → 再派出」的循环，
# 但成长中心只在点「立即签到」时跑一次，之后就再也不跑，于是：
#   · 旅行一直停在「旅行中」停在原地
#   · 盲盒因为「旅行尚未结束或礼物尚未领到」被一直跳过
#
# 做法：后台每 BUDDY_POLL_SEC 跑一次**仅旅行+盲盒**的轻量任务，
# 不碰签到、不碰其他任务，所以完全不干扰别的功能。用单飞锁保证
# 不会和用户手动点的「签到」撞车。
BUDDY_POLL_HOURS = float(os.environ.get("WB_BUDDY_POLL_HOURS") or 3.0)
BUDDY_POLL_SEC = max(600.0, BUDDY_POLL_HOURS * 3600.0)
_buddy_lock = threading.Lock()
_buddy_started = {"on": False}


def _buddy_one_account(S, headers, endpoint):
    """对一个账号跑一轮旅行/盲盒，返回一段可读结果。"""
    base = endpoint.rstrip("/") + "/v2/activity/growth"
    get, post = S.get, S.post
    dig, as_int = S.dig, S.as_int
    notes = []
    try:
        scode, sbody = get(base + "/buddy/travel/status", headers)
    except Exception as exc:
        return ["查旅行状态失败 %r" % (exc,)]
    if not (200 <= scode < 300):
        return ["旅行状态 HTTP %s" % scode]

    state = dig(sbody, "state")
    daily_limit = bool(dig(sbody, "daily_limit_reached"))

    if state == "arrived":
        rid = dig(sbody, "record_id")
        try:
            ccode, cbody = post(base + "/buddy/travel/claim", headers,
                                {"record_id": rid})
            if 200 <= ccode < 300 and dig(cbody, "reward_credit") is not None:
                notes.append("领旅行礼物 +%s" % as_int(dig(cbody, "reward_credit")))
                state = "idle"
            else:
                notes.append("领礼物失败 HTTP %s %s"
                             % (ccode, (dig(cbody, "msg") or "")[:60]))
                return notes          # 没领到就别派出，避免覆盖待领奖励
        except Exception as exc:
            return notes + ["领礼物异常 %r" % (exc,)]

    if state == "idle" and not daily_limit:
        try:
            ccode, cbody = get(base + "/buddy/travel/config", headers)
            locs = dig(cbody, "locations")
            if 200 <= ccode < 300 and locs and isinstance(locs[0], dict):
                dcode, dbody = post(base + "/buddy/travel/depart", headers,
                                    {"location_id": locs[0].get("id")})
                if 200 <= dcode < 300:
                    loc = dig(dbody, "location")
                    loc = loc if isinstance(loc, dict) else {}
                    notes.append("派去 %s（%s 小时后回）"
                                 % (loc.get("name", "?"),
                                    dig(dbody, "duration_hours") or "?"))
                else:
                    notes.append("派出失败 HTTP %s %s"
                                 % (dcode, (dig(dbody, "msg") or "")[:60]))
        except Exception as exc:
            notes.append("派出异常 %r" % (exc,))
    elif state == "traveling":
        notes.append("旅行中（不打扰）")

    # 能量够就开盲盒：以前总被“礼物未领”卡住，领完就能开了
    try:
        ecode, ebody = get(base + "/energy", headers)
        energy = as_int(dig(ebody, "balance")) if 200 <= ecode < 300 else 0
        ccode, cbody = get(base + "/buddy/box/config", headers)
        cost = as_int(dig(cbody, "cost_per_open")) if 200 <= ccode < 300 else 0
        if cost > 0 and energy >= cost:
            n = min(5, energy // cost)
            ok = 0
            for _ in range(n):
                ocode, _obody = post(base + "/buddy/box/open", headers, {})
                if not (200 <= ocode < 300):
                    break
                ok += 1
            if ok:
                notes.append("开盲盒 ×%d" % ok)
    except Exception:
        pass
    return notes


def _ensure_accounts_dir():
    """确保 signin 读到的是挂件真正用的账号清单。

    signin 默认看「脚本同目录的 accounts/」，但挂件（和 wb_hook）实际把
    清单放在 apps/work/accounts/ 并用 WORKBUDDY_ACCOUNTS_DIR 覆盖。
    后台线程里忘了设就会只看到一个空清单 —— 表现出来就是“轮询没反应”。
    """
    if (os.environ.get("WORKBUDDY_ACCOUNTS_DIR") or "").strip():
        return
    base = os.path.dirname(_here)          # apps/work
    cand = os.path.join(base, "accounts")
    if os.path.isdir(cand):
        os.environ["WORKBUDDY_ACCOUNTS_DIR"] = cand
        _log("Buddy 轮询：账号目录 -> %s" % cand)


def _buddy_travel_round():
    """跑一轮「领旅行礼物 → 再派出（+盲盒）」，所有账号都跑。

    只碰 /buddy/travel/*、/buddy/box/*、/energy，不调签到、不碰任务中心，
    所以完全不影响用户做其他任务。
    """
    _ensure_accounts_dir()
    try:
        import signin as S
    except Exception:
        return
    try:
        contexts, _warn = S.credential_plan(None, rotate=True)
    except Exception as exc:
        _log("Buddy 轮询：取账号失败 %r" % (exc,))
        return

    for label, path, entry in contexts:
        if path is None:
            continue
        try:
            session = S.resolve_session(S.load_session_retry(path))
            headers = S.build_headers(session)
            endpoint = S.resolve_endpoint(session)
        except Exception as exc:
            _log("Buddy 轮询：%s 取登录态失败 %r" % (label or "当前", exc))
            continue
        notes = _buddy_one_account(S, headers, endpoint)
        if notes:
            _log("Buddy 轮询[%s]：%s" % (label or "当前", "；".join(notes)))


def _buddy_loop():
    """每 BUDDY_POLL_HOURS 跑一轮；启动先跑一次补上昨天的尾巴。"""
    import time as _t
    while True:
        try:
            if _buddy_lock.acquire(False):
                try:
                    _buddy_travel_round()
                finally:
                    _buddy_lock.release()
            else:
                _log("Buddy 轮询：上一轮还在跑，跳过本次")
        except Exception:
            _log("Buddy 轮询异常：\n" + traceback.format_exc())
        _t.sleep(BUDDY_POLL_SEC)


def start_buddy_poller():
    """幂等启动 Buddy 旅行后台轮询。"""
    if _buddy_started["on"]:
        return
    if (os.environ.get("WB_BUDDY_POLL") or "1") == "0":
        return
    _buddy_started["on"] = True
    threading.Thread(target=_buddy_loop, name="wb-buddy-poll",
                     daemon=True).start()
    _log("Buddy 旅行轮询已启动（每 %.1f 小时一轮）" % BUDDY_POLL_HOURS)


def _patch_watcher():
    import time
    mod = None
    for _ in range(400):
        time.sleep(0.1)
        if mod is None:
            mod = sys.modules.get("signin")
            if mod is not None:
                try:
                    _install_cache(mod)
                    threading.Thread(target=_build_cache, args=(mod,), daemon=True).start()
                    threading.Thread(target=_cache_loop, args=(mod,), daemon=True).start()
                except Exception:
                    _log("缓存补丁失败：\n" + traceback.format_exc())
        W = _globals.get("Widget")
        if W is not None:
            if not getattr(W, "_wb_refresh_wrapped", False):
                try:
                    _wrap_refresh(W)
                except Exception:
                    _log("刷新包装失败：\n" + traceback.format_exc())
            if not getattr(W, "_wb_menu_patched", False):
                try:
                    _apply_patch(W)
                except Exception:
                    _log("菜单补丁失败：\n" + traceback.format_exc())
        if (mod is not None and W is not None
                and getattr(W, "_wb_menu_patched", False)
                and getattr(W, "_wb_refresh_wrapped", False)):
            _log("启动补丁完成：凭据缓存 + 配置模型菜单")
            try:
                start_buddy_poller()
            except Exception:
                _log("Buddy 轮询启动失败：\n" + traceback.format_exc())
            return


def start_patcher():
    """后台给 Widget 类打补丁（凭据缓存 / 配置模型菜单 / 刷新包装 / 日志面板）。"""
    threading.Thread(target=_patch_watcher, name="wb-patch", daemon=True).start()


def load_widget_class(as_main=False):
    """解包 widget_qt_orig.bin，返回 Widget 类（不创建 QApplication）。

    as_main=False 时 __name__ 不是 __main__，bin 末尾的启动块不会执行，
    只留下类定义，供签到中心内嵌使用。
    """
    _globals["__name__"] = "__main__" if as_main else "widget_qt_orig"
    import marshal as _marshal
    with open(os.path.join(_here, "widget_qt_orig.bin"), "rb") as _f:
        _code = _marshal.loads(_f.read())
    exec(_code, _globals, _globals)
    return _globals.get("Widget")


if _ENTRY:
    start_patcher()
    try:
        load_widget_class(as_main=True)
    except Exception:
        _log("入口执行异常：\n" + traceback.format_exc())
        raise
    finally:
        if _hook is not None:
            try:
                _hook.on_widget_exit()
            except Exception:
                pass
