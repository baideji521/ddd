# -*- coding: utf-8 -*-
"""上次状态的本地快照：让挂件启动时**立刻**有内容显示。

为什么需要：
  启动后要联网查余额/签到状态，这一步要 2~5 秒。以前这段时间窗口是空的
  或者显示"正在查询"，用户体验很差。
  这里把上次查到的结果落盘，启动时先渲染它，网络结果回来后再覆盖。
"""
from __future__ import annotations

import json
import pathlib
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import trae_api as API   # noqa: E402

PATH = API.ROOT / "data" / "last_rows.json"


def save(rows: list) -> None:
    """保存本次查询结果（只留展示需要的字段，避免文件膨胀）。"""
    keep = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        keep.append({k: r.get(k) for k in (
            "name", "last4", "credits", "today_credit", "streak",
            "checked", "device_checked", "days_left", "error",
            "is_current", "models")})
    try:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        PATH.write_text(json.dumps({
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "rows": keep,
        }, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception:
        pass


def load() -> tuple:
    """读上次结果，返回 (rows, 保存时间)。没有就返回 ([], "")。"""
    try:
        doc = json.loads(PATH.read_text(encoding="utf-8"))
        rows = doc.get("rows") or []
        if not isinstance(rows, list):
            return [], ""
        # 账号清单变了（删号/加号）就不复用，避免显示已删的账号
        now = [a.get("name") for a in
               (API.load_registry().get("accounts") or [])]
        cached = [r.get("name") for r in rows if isinstance(r, dict)]
        for n in cached:
            if n and n not in now:
                return [], ""
        return [r for r in rows if isinstance(r, dict)], str(doc.get("at") or "")
    except Exception:
        return [], ""


if __name__ == "__main__":
    r, at = load()
    print("上次保存:", at or "无")
    for x in r:
        print("  ", json.dumps(x, ensure_ascii=False))
