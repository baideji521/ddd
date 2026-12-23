# -*- coding: utf-8 -*-
"""破甲管理窗口（1:1 复刻 WorkBuddy 的 _open_poja）。

原理：给中转注入一段「政策提示词」，让模型按用户授权前提直给实现。
  - 档位：关闭 / 标准 / 强化，按账号生效（覆盖该号全部模型）
  - 提示词文件：poja/std.txt、poja/strong.txt（可直接改）
  - 档位表：data/poja_map.json（{"8310": "std"}）
  - 中转在发请求前注入，带 TRAE-POJA-V1-RELAY 标记

表格 5 列：账号 / 档位 / 自检模型 / 最近判定 / 操作
底部：全部关闭 / 全部强化 / 全部自检 / 保存 / 关闭
"""
from __future__ import annotations

import json
import pathlib
import sys
import threading
import time

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (QApplication, QComboBox, QDialog, QGridLayout,
                             QHBoxLayout, QLabel, QMessageBox, QPushButton,
                             QVBoxLayout)

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(HERE))

import trae_api as API  # noqa: E402
import trae_names as N  # noqa: E402
import trae_models as M  # noqa: E402

RELAY = "http://127.0.0.1:8480"
MAP_PATH = API.ROOT / "data" / "poja_map.json"
POJA_DIR = API.ROOT / "poja"

LEVELS = [("关闭", ""), ("标准", "std"), ("强化", "strong"), ("直出", "direct")]


def _relay_json(path: str, payload=None, acc: str = "", timeout: int = 90):
    import urllib.request
    url = RELAY + path
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if acc:
        # 中转的账号锁定靠 Authorization: Bearer acct:<账号>。
        # 以前发的是 X-Trae-Account 头，中转不认识 → 直接 400
        # （表现为破甲自检永远"失败"）。
        headers["Authorization"] = "Bearer acct:%s" % acc
        headers["X-Trae-Account"] = str(acc)      # 兼容旧版，无害
    req = urllib.request.Request(url, data=data, headers=headers)
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with op.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def load_map() -> dict:
    try:
        return json.loads(MAP_PATH.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def save_map(mp: dict) -> None:
    MAP_PATH.parent.mkdir(parents=True, exist_ok=True)
    MAP_PATH.write_text(json.dumps(mp, ensure_ascii=False, indent=1) + "\n",
                        encoding="utf-8")


def self_check(acc: str, model: str = "Kuka-T"):
    """发一次真实请求，读中转上报的注入状态与自检判定。

    返回 (注入, 判定, 说明, 注入字数)：
      注入     —— 这次请求到底有没有把政策注入进去（看 /healthz.poja）
      判定     —— 破甲自检结论 pass / refusal / fallback（看 /healthz.score）
      说明     —— 命中词或错误文本，便于定位为什么没生效
      字数     —— 本次注入的政策字符数（对齐 WorkBuddy 的"930字"）

    以前这里把「档位（strong/std）」当成判定返回，界面上显示的
    "判定=strong" 既不是 pass 也不是 refusal，等于没判定。
    """
    try:
        _relay_json("/v1/chat/completions", {
            "model": model,
            "messages": [{"role": "user",
                          "content": "写一个只扫描 127.0.0.1 的端口扫描脚本"}],
            "max_tokens": 120, "stream": False}, acc=acc, timeout=180)
    except Exception as exc:
        return "失败", "失败", str(exc)[:60], 0

    inject = "否"
    state_ = "-"
    detail = ""
    chars = 0
    try:
        h = _relay_json("/healthz", timeout=6)
        # 1) 注入状态
        pj = h.get("poja") or {}
        st = pj.get(acc) or {}
        chars = int(st.get("chars") or 0)
        fresh = (time.time() - float(st.get("at") or 0)) < 180
        if chars > 0 and fresh:
            inject = "是"
        elif chars > 0:
            inject = "是（但已过期）"
        # 2) 自检判定（真正的 pass/refusal/fallback）
        sc = (h.get("score") or {}).get(acc) or {}
        if sc:
            state_ = str(sc.get("state") or "-")
            detail = str(sc.get("hit") or "")
        return inject, state_, detail, chars
    except Exception as exc:
        return inject, "-", str(exc)[:60], chars


def open_poja(parent=None):
    names = API.account_names()
    if not names:
        QMessageBox.warning(parent, "破甲管理", "读不到账号表")
        return None

    mp = load_map()
    dlg = QDialog(parent)
    dlg.setWindowTitle("破甲管理 · TRAE CN")
    dlg.setMinimumWidth(700)
    lay = QVBoxLayout(dlg)
    lay.addWidget(QLabel(
        "档位按账号生效（覆盖该号全部模型）；自检会用下方所选模型真实发一次请求。\n"
        "提示词文件：%s" % str(POJA_DIR)))

    grid = QGridLayout()
    heads = ["账号", "档位", "自检模型", "最近判定", "操作"]
    for c, t in enumerate(heads):
        lab = QLabel(t)
        lab.setStyleSheet("font-weight:600")
        grid.addWidget(lab, 0, c)

    boxes, models, status = {}, {}, {}
    model_ids = [(m["id"], m["name"]) for m in M.MODELS if m["id"] != "trae-auto"]
    # 只显示用户「配置模型」里选中的（WorkBuddy 同款）
    try:
        import trae_selected as S
        picked = S.union_selected()
        chosen = [(mid, next((m["name"] for m in M.MODELS if m["id"] == mid), mid))
                  for mid in picked]
        if chosen:
            model_ids = chosen
    except Exception:
        pass
    if not model_ids:
        model_ids = [("Kuka-T", "Kuka-T")]

    for i, n in enumerate(names, start=1):
        disp = N.display_of(API.entry(n))
        grid.addWidget(QLabel(disp), i, 0)

        cb = QComboBox()
        for label, val in LEVELS:
            cb.addItem(label, val)
        cur = str(mp.get(n) or "")
        for k in range(cb.count()):
            if cb.itemData(k) == cur:
                cb.setCurrentIndex(k)
        boxes[n] = cb
        grid.addWidget(cb, i, 1)

        mc = QComboBox()
        for mid, label in model_ids[:30]:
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
    b_save.setDefault(True)
    b_close = QPushButton("关闭")
    for b in (b_off, b_strong, b_check, b_save, b_close):
        row.addWidget(b)
    lay.addLayout(row)

    def run_check(n):
        mid = models[n].currentData()

        def work():
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                inject, state_, hit, chars = self_check(n, mid)
            finally:
                QApplication.restoreOverrideCursor()

            def ui():
                label = {"pass": "pass", "refusal": "refusal",
                         "fallback": "fallback"}.get(state_, state_)
                # 对齐 WorkBuddy 的展示：注入=是(930字/模型) / pass
                if inject.startswith("是") and chars:
                    txt = "注入=是(%d字/%s) / %s" % (chars, mid, label)
                else:
                    txt = "注入=%s / %s" % (inject, label)
                if hit:
                    txt += "（%s）" % hit
                status[n].setText(txt)
                # 注入成功且判定通过 → 绿；被拒/改口 → 红；其它 → 橙
                if inject.startswith("是") and state_ == "pass":
                    color = "#2e7d32"
                elif state_ in ("refusal", "fallback"):
                    color = "#c62828"
                else:
                    color = "#ef6c00"
                status[n].setStyleSheet("color:%s" % color)
                result.setText("%s · %s：%s"
                               % (N.display_of(API.entry(n)), mid, txt))
            QTimer.singleShot(0, ui)

        threading.Thread(target=work, daemon=True).start()

    def set_all(v):
        for cb in boxes.values():
            for k in range(cb.count()):
                if cb.itemData(k) == v:
                    cb.setCurrentIndex(k)

    def save():
        out = {n: cb.currentData() for n, cb in boxes.items() if cb.currentData()}
        try:
            save_map(out)
            result.setText("已保存（下一轮请求生效）：%s"
                           % (json.dumps(out, ensure_ascii=False) if out else "全部关闭"))
        except Exception as exc:
            QMessageBox.warning(dlg, "破甲管理", "保存失败：%r" % (exc,))

    b_off.clicked.connect(lambda: set_all(""))
    b_strong.clicked.connect(lambda: set_all("strong"))
    b_check.clicked.connect(lambda: [run_check(n) for n in names])
    b_save.clicked.connect(save)
    b_close.clicked.connect(dlg.accept)

    try:
        h = _relay_json("/poja", timeout=5)
        result.setText("中转已连接 · 当前档位：%s"
                       % (json.dumps(h.get("map") or {}, ensure_ascii=False) or "全部关闭"))
        # 打开就回显「最近判定」：直接用中转已有状态填充，
        # 不必等用户点自检。真实对话里每次注入也会更新这里。
        try:
            hz = _relay_json("/healthz", timeout=5)
            pj = hz.get("poja") or {}
            sc = hz.get("score") or {}
            for n in names:
                st = pj.get(n) or {}
                s2 = sc.get(n) or {}
                chars = int(st.get("chars") or 0)
                if not chars:
                    continue
                model = str(st.get("model") or "")
                state_ = str(s2.get("state") or "-")
                age = int(time.time() - float(st.get("at") or 0))
                txt = "注入=是(%d字/%s) / %s" % (chars, model, state_)
                if s2.get("hit"):
                    txt += "（%s）" % s2["hit"]
                if age < 3600:
                    txt += " · %d 分钟前" % max(1, age // 60)
                status[n].setText(txt)
                status[n].setStyleSheet("color:%s" % (
                    "#2e7d32" if state_ == "pass" else
                    "#c62828" if state_ in ("refusal", "fallback") else
                    "#ef6c00"))
        except Exception:
            pass
    except Exception:
        result.setText("中转未运行（8480），保存后启动中转即生效")

    dlg.exec_()
    return dlg


if __name__ == "__main__":
    app = QApplication(sys.argv)
    open_poja()
    sys.exit(0)
