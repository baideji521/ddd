# -*- coding: utf-8 -*-
"""从客户端 state.vscdb 重新导出模型清单（含倍率、免费标记）。

客户端每次拉模型列表都会写进 state.vscdb 的 `<uid>:AI.agent.model.model_list_map`。
新版本客户端加了模型时，跑一次这个脚本，再跑 install_opencode.py 即可。

用法：
    python _internal/export_models.py
"""
from __future__ import annotations

import json
import pathlib
import sqlite3
import sys
import urllib.parse

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
sys.path.insert(0, str(HERE))

import trae_api as API  # noqa: E402

OUT = API.ACCOUNTS / "models_export.json"


def fetch() -> list:
    src = API.TRAE_HOME / "User" / "globalStorage" / "state.vscdb"
    if not src.exists():
        raise SystemExit("找不到客户端数据库：%s" % src)
    conn = sqlite3.connect(
        "file:%s?immutable=1" % urllib.parse.quote(str(src).replace("\\", "/")), uri=True)
    try:
        cur = conn.cursor()
        cur.execute("SELECT value FROM ItemTable WHERE key LIKE '%:AI.agent.model.model_list_map'")
        rows = cur.fetchall()
    finally:
        conn.close()

    merged = {}
    for (v,) in rows:
        try:
            doc = json.loads(v)
        except Exception:
            continue
        for agent, lst in doc.items():
            if not isinstance(lst, list):
                continue
            for m in lst:
                if not isinstance(m, dict):
                    continue
                name = m.get("name") or m.get("display_name")
                if not name:
                    continue
                feats = m.get("features") or {}
                rate, free = None, False
                af = feats.get("activity_free")
                if isinstance(af, dict) and af.get("enable"):
                    free, rate = True, 0.0
                cr = feats.get("consumption_rate")
                if isinstance(cr, dict):
                    d = cr.get("data") or {}
                    if isinstance(d, dict) and d.get("rate") is not None:
                        rate = d["rate"]
                rec = merged.setdefault(name, {
                    "id": name,
                    "display_name": m.get("display_name") or name,
                    "rate": rate,
                    "free": free,
                    "context": ((m.get("context_window_tokens") or {}).get("max")
                                or (m.get("context_window_size") or {}).get("default")),
                    "max_tokens": m.get("max_tokens"),
                    "reasoning": bool((feats.get("reasoning") or {}).get("enable")),
                    "multimodal": bool((feats.get("multimodal") or {}).get("enable")),
                    "model_type": m.get("model_type"),
                    "tags": m.get("tags") or [],
                    "agents": [],
                })
                if agent not in rec["agents"]:
                    rec["agents"].append(agent)
                if rate is not None and rec["rate"] is None:
                    rec["rate"] = rate
                if free:
                    rec["free"], rec["rate"] = True, 0.0

    items = sorted(merged.values(),
                   key=lambda x: (x["rate"] if x["rate"] is not None else 9, x["id"]))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(items, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return items


if __name__ == "__main__":
    items = fetch()
    print("已导出 %d 个模型 → %s" % (len(items), OUT))
    for m in items:
        r = "限时免费" if m["free"] else (
            "%.2fx" % m["rate"] if m["rate"] is not None else "-")
        print("  %-30s %-8s %s" % (m["id"], r, m["display_name"]))
