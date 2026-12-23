# -*- coding: utf-8 -*-
"""共享的「用户选中的模型」读取。

WorkBuddy 的做法：配置模型窗口写 models_state.json，
额度窗口和破甲管理都从那里读，绝不显示未选的模型。
"""
from __future__ import annotations

import json
import pathlib
import sys

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(HERE))

import trae_api as API  # noqa: E402

STATE = API.ACCOUNTS / "model_state.json"
DEFAULT = ["Kuka-T", "deepseek-v4.1-flash"]


def state() -> dict:
    try:
        d = json.loads(STATE.read_text(encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("accounts"), dict):
            return d
    except Exception:
        pass
    return {"version": 1, "accounts": {}}


def selected_for(name: str) -> list:
    """某账号选中的模型 id 列表。没配过用默认两个。"""
    acc = (state().get("accounts") or {}).get(name) or {}
    ids = acc.get("models")
    if isinstance(ids, list) and ids:
        return [str(x) for x in ids]
    return list(DEFAULT)


def union_selected() -> list:
    """所有账号选中模型的并集（保持顺序）。"""
    out = []
    for name in API.account_names():
        for mid in selected_for(name):
            if mid not in out:
                out.append(mid)
    return out or list(DEFAULT)


if __name__ == "__main__":
    print(json.dumps({"state": state(), "union": union_selected()},
                     ensure_ascii=False, indent=1))
