# -*- coding: utf-8 -*-
"""同步 WorkBuddy 模型目录 → relay 白名单（orch/models_catalog.json）。

模型进客户端这件事已经由挂件自动完成：
    ~/.workbuddy/models.json 一变 → 2 秒内写进 Cherry Studio 的
    user_provider / user_model（wb_hook.sync_opencode）。

所以这个脚本只干一件事：用任一账号 token 拉
GET /v2/enterprises/personal/models，落盘给 relay 做白名单。
不再读写 opencode.json。

用法：
    python sync_models.py            # 拉目录并落盘
    python sync_models.py --dry-run  # 只看会写哪些模型
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import wb  # noqa: E402

CATALOG = os.path.join(HERE, "models_catalog.json")
API = "https://copilot.tencent.com/v2/enterprises/personal/models"
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# 明确要排除的非文本模型（按 id 关键字）
SKIP_KEYWORDS = ("image", "video", "kling", "tts", "asr")


def fetch(account: str = "483") -> dict:
    tok, _ = wb.get_token(account)
    req = urllib.request.Request(API, method="GET")
    req.add_header("Authorization", "Bearer " + tok)
    req.add_header("User-Agent", "codebuddy-cli/5.12.3")
    with OPENER.open(req, timeout=30) as r:
        return json.load(r)


def pick_models(catalog: dict) -> list[dict]:
    out = []
    for m in (catalog.get("data") or {}).get("models") or []:
        mid = (m.get("id") or "").strip()
        if not mid or any(k in mid.lower() for k in SKIP_KEYWORDS):
            continue
        if not m.get("maxInputTokens") or not m.get("maxOutputTokens"):
            continue
        out.append(m)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--account", default="483")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    cat = fetch(a.account)
    models = pick_models(cat)
    print("拉到 %d 个模型，其中文本对话 %d 个" % (
        len((cat.get("data") or {}).get("models") or []), len(models)))
    for m in models:
        print("  %-24s %s" % (m["id"], m.get("name")))
    if a.dry_run:
        return 0

    with open(CATALOG, "w", encoding="utf-8") as f:
        json.dump(cat, f, ensure_ascii=False, indent=1)
    print("已写入 %s" % CATALOG)
    print("客户端模型由挂件自动同步到 Cherry Studio（models.json 一变就同步），"
          "本脚本不再写 opencode.json。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())