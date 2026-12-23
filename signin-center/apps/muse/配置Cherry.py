# -*- coding: utf-8 -*-
"""把 Muse 多账号中转注册进 Cherry Studio。

约定（与千问中转一致）：
    provider: mu_<账号>
    baseURL : http://127.0.0.1:8490/v1
    apiKey  : acct<账号>     ← 中转据此选账号

用法：
    python 配置Cherry.py                 # 写入全部已绑定账号
    python 配置Cherry.py --dry            # 只看不写
    python 配置Cherry.py --remove         # 卸载本工具写入的 provider
"""
import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
PORT = 8490
PREFIX = "mu_"
MODEL = "muse-spark"


def _cherry():
    p = ROOT / "hub" / "cherry_sync.py"
    if not p.exists():
        return None
    spec = importlib.util.spec_from_file_location("_cherry_sync_muse", str(p))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def accounts() -> list:
    d = HERE / "accounts"
    if not d.exists():
        return []
    return sorted(x.name for x in d.iterdir()
                  if x.is_dir() and (x / "session.json").exists())


def plans(names):
    out = {}
    for name in names:
        out[PREFIX + name] = {
            "npm": "@ai-sdk/openai-compatible",
            "name": "Muse · %s" % name,
            "options": {
                "baseURL": "http://127.0.0.1:%d/v1" % PORT,
                "apiKey": "acct" + name,
            },
            "models": {
                MODEL: {
                    "name": "Muse Spark",
                    "tool_call": False,
                    "attachment": False,
                    "reasoning": True,
                    "variants": {"none": {}, "low": {}, "medium": {}, "high": {}},
                    "limit": {"context": 1048576, "output": 131072},
                }
            },
        }
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--remove", action="store_true")
    a = ap.parse_args()

    cs = _cherry()
    if cs is None or not cs.available():
        print("找不到 Cherry Studio 数据库或同步引擎")
        return 1
    if a.remove:
        n = cs.remove_kind("mu", PORT)
        print("已移除 %d 个 provider" % n)
        return 0

    names = accounts()
    if not names:
        print("没有已绑定账号，先运行 绑定账号.py")
        return 1
    p = plans(names)
    print("目标: %s" % cs.db_path())
    print("provider: %s" % ", ".join(p))
    if a.dry:
        first = sorted(p)[0]
        print(json.dumps({first: p[first]}, ensure_ascii=False, indent=2))
        return 0
    r = cs.sync(p, kind="mu", port=PORT)
    if r.get("skipped"):
        print("写入失败:", r["skipped"])
        return 1
    print("已写入 Cherry Studio：%d 个 provider（重开 Cherry 生效）" % len(p))
    return 0


if __name__ == "__main__":
    sys.exit(main())
