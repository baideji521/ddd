# -*- coding: utf-8 -*-
"""把所有 WorkBuddy 账号的 provider 同步进 Cherry Studio（旧命令的兼容入口）。

真正的实现在 `_internal/wb_hook.py`：它读 `~/.workbuddy/models.json`，
按账号生成 `wb<账号>` + `workbuddy_pool`，写进 Cherry Studio 的
user_provider / user_model。挂件运行期间每 60 秒、以及 models.json 一变
（2 秒粒度）都会自动同步，这里只是给命令行留一个手动触发入口。

用法：
    python sync_accounts.py              # 立即同步一次
    python sync_accounts.py --dry-run    # 只看账号和模型数
    python sync_accounts.py --remove     # 卸掉本工具写的全部 wb* provider
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)                      # ...\apps\work
HOOK = os.path.join(BASE, "_internal", "wb_hook.py")


def _hook():
    """按文件路径加载 wb_hook（不能把 _internal 加进 sys.path：
    那里带 python313.dll，会让 3.12 的 import ctypes 直接失败）。"""
    spec = importlib.util.spec_from_file_location("_wb_hook", HOOK)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["_wb_hook"] = mod
    spec.loader.exec_module(mod)
    return mod


def _cherry(hook):
    try:
        return hook._cherry()
    except Exception:
        return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--remove", action="store_true")
    a = ap.parse_args()

    hook = _hook()
    cs = _cherry(hook)
    if cs is None or not cs.available():
        print("找不到 Cherry Studio（数据库或同步引擎缺失）。")
        print("模型落点已统一到 Cherry Studio，不再写 opencode.json。")
        return 1

    plans = hook._build_plans()
    names = sorted(plans)
    print("账号 %d 个 / provider %d 个：%s"
          % (len(hook.account_names()), len(names), "、".join(names) or "-"))
    for pid in names:
        print("  %-16s %2d 个模型" % (pid, len(plans[pid].get("models") or {})))
    if a.dry_run:
        return 0

    if a.remove:
        n = cs.remove_kind("wb", hook.PORT)
        print("已从 CherryStudio 移除 %d 个 provider" % n)
        return 0

    n = hook.sync_opencode()
    print("已同步到 CherryStudio：%d 个 provider" % n)
    if not n:
        print("（没有可写的 provider，检查 ~/.workbuddy/models.json）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())