# -*- coding: utf-8 -*-
"""窗口记忆：每个 Tab 各自记住位置/尺寸/是否最大化，顺带记三列宽度。

存到 data\\window.json：
    {"last": "qwen",
     "cols": [400, 400, 400],          # 全部模式下三列宽度
     "geo": {"all": [x, y, w, h, 0], "trae": [...], ...}}
最后一项 1 = 最大化。重启后按对应 Tab 的记忆还原。
"""
import json
import os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(HERE, "data")
PATH = os.path.join(DATA_DIR, "window.json")

_EMPTY = {"last": "all", "geo": {}, "cols": []}


def _clean_cols(v):
    """列宽：正整数，最多 8 列；其他一律丢掉。"""
    try:
        if not isinstance(v, list) or not (1 <= len(v) <= 8):
            return []
        out = [int(x) for x in v]
        if any(x <= 0 for x in out):
            return []
        return out
    except Exception:
        return []


def load():
    try:
        with open(PATH, encoding="utf-8") as f:
            doc = json.load(f)
        if not isinstance(doc, dict):
            return dict(_EMPTY, geo={}, cols=[])
        geo = doc.get("geo")
        if not isinstance(geo, dict):
            geo = {}
        out = {"last": doc.get("last") or "all", "geo": {},
               "cols": _clean_cols(doc.get("cols"))}
        for k, v in geo.items():
            if (isinstance(v, list) and len(v) == 5
                    and all(isinstance(x, (int, float)) for x in v)):
                out["geo"][k] = [int(x) for x in v]
        return out
    except Exception:
        return dict(_EMPTY, geo={}, cols=[])


def save(doc):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
        os.replace(tmp, PATH)
    except Exception:
        pass