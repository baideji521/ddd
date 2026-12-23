# -*- coding: utf-8 -*-
"""把 6 个账号 × 2 个模型写进 WorkBuddy 的「自定义模型」文件。

文件：%USERPROFILE%\\.workbuddy\\models.json
每个条目都指向本地 relay（http://127.0.0.1:8460/v1/chat/completions），
账号靠 apiKey 传（acct483），模型名带账号前缀（483-hy4flash-free），
relay 收到后把请求钉死在这个账号上。

用法：
    python gen_wb_models.py            # 写入
    python gen_wb_models.py --remove   # 只删本脚本生成的条目
    python gen_wb_models.py --json     # 只打印内容
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import wb  # noqa: E402
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "_internal"))
import wb_hook as _H  # noqa: E402

CATALOG = os.path.join(HERE, "models_catalog.json")
TARGET = os.path.join(os.path.expanduser("~"), ".workbuddy", "models.json")
ENDPOINT = "http://127.0.0.1:8460/v1/chat/completions"
VENDOR = "WorkBuddy 本地中转"

# 只要这两个：0.00x 限时免费 / 0.11x 夜间折扣
MODELS = {
    "hy4flash-free": "Hy4 flash（限时免费）",
    "deepseek-v4.1-flash": "DeepSeek-V4.1-Flash",
}


def catalog_limits() -> dict:
    out = {}
    try:
        with open(CATALOG, encoding="utf-8") as f:
            cat = json.load(f)
        for m in (cat.get("data") or {}).get("models") or []:
            if m.get("id"):
                out[m["id"]] = (int(m.get("maxInputTokens") or 0),
                                int(m.get("maxOutputTokens") or 0),
                                bool(m.get("supportsImages")))
    except Exception as exc:
        print("读模型目录失败，用默认上限：%r" % (exc,))
    return out


def gen_entry(acc: str, mid: str, label: str, limits: dict, ctx: int | None = None) -> dict:
    """统一走 wb_hook 的实现：按原生模型目录逐字段复制。"""
    return _H.gen_entry(acc, mid, label, limits, ctx=ctx)


def build(existing: list, accounts: list[str]) -> list:
    limits = catalog_limits()
    ours = {"%s-%s" % (a, m) for a in accounts for m in MODELS}
    kept = [e for e in existing
            if isinstance(e, dict) and str(e.get("id")) not in ours]
    for acc in accounts:
        for mid, label in MODELS.items():
            kept.append(gen_entry(acc, mid, label, limits))
    return kept


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--remove", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    accounts = [n for n in wb.account_names() if n]
    existing = []
    if os.path.exists(TARGET):
        try:
            with open(TARGET, encoding="utf-8") as f:
                raw = json.load(f)
            existing = raw if isinstance(raw, list) else (raw.get("models") or [])
        except Exception as exc:
            print("现有 models.json 解析失败：%r" % (exc,))
            return 2

    ours_ids = {"%s-%s" % (acc, m) for acc in accounts for m in MODELS}
    if a.remove:
        out = [e for e in existing if str((e or {}).get("id")) not in ours_ids]
    else:
        out = build(existing, accounts)

    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    os.makedirs(os.path.dirname(TARGET), exist_ok=True)
    if os.path.exists(TARGET):
        bak = TARGET + ".bak-" + time.strftime("%Y%m%d-%H%M%S")
        shutil.copy2(TARGET, bak)
        print("备份：%s" % bak)
    tmp = TARGET + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, TARGET)
    print("已写入 %s：%d 条自定义模型" % (TARGET, len(out)))
    for e in out:
        print("  %-28s %s" % (e["id"], e["name"]))
    print("提示：轻量任务模型可能被写回 models.json，本脚本可重复执行补齐。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
