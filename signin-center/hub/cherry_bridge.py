# -*- coding: utf-8 -*-
"""挂件 → Cherry Studio 的桥。

三个挂件原本各自把 provider 写进 `~/.config/opencode/opencode.json`。
现在改成写 Cherry Studio 的 `cherrystudio.sqlite`（user_provider / user_model），
但**不改各挂件的业务代码**：它们已经把 provider / 模型算好了，这里只做转发。

为什么用「按路径加载」而不是 import：
  * 三个挂件目录里有两份同名 install_opencode.py，正常 import 会互相覆盖；
  * apps\\work\\_internal 里带着 python313.dll，把它加进 sys.path 会让
    Python 3.12 的 `import ctypes` 直接失败。

所以要同时在「源码运行（签到中心）」和「PyInstaller 冻结包（单个 exe）」
两种形态下都能用：只按相对路径找文件，不依赖 sys.path、不依赖打包内容。
"""
from __future__ import annotations

import importlib.util
import os
import sys

_cache = {}


def engine():
    """加载共享的同步引擎 hub/cherry_sync.py（找不到返回 None）。"""
    if "cs" in _cache:
        return _cache["cs"]
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [
        os.path.join(here, "cherry_sync.py"),                 # hub/ 里
        os.path.join(os.path.dirname(here), "hub", "cherry_sync.py"),   # 从 apps 上一级
        os.path.join(os.path.dirname(os.path.dirname(here)), "hub",
                     "cherry_sync.py"),
    ]
    for p in cands:
        if os.path.isfile(p):
            spec = importlib.util.spec_from_file_location("_cherry_sync", p)
            mod = importlib.util.module_from_spec(spec)
            sys.modules["_cherry_sync"] = mod
            spec.loader.exec_module(mod)
            _cache["cs"] = mod
            return mod
    _cache["cs"] = None
    return None


def sync(providers: dict, *, kind: str, port: int, dry_run: bool = False) -> dict:
    """写库。返回的报告与 install_opencode.install() 同构，调用点无需改动。

    返回：
        {"providers": [...], "targets": [{"path":..., "action": written|unchanged|error}],
         "models": n, "skipped": ""}
    """
    cs = engine()
    if cs is None:
        return {"providers": [], "targets": [], "models": 0,
                "skipped": "engine-missing"}
    rep = cs.sync(providers, kind=kind, port=port, dry_run=dry_run)
    out = {"providers": sorted(rep.get("providers") or {}),
           "models": sum(int(d.get("models") or 0)
                         for d in (rep.get("providers") or {}).values()
                         if isinstance(d, dict)),
           "targets": [], "skipped": rep.get("skipped") or ""}
    act = "unchanged"
    if rep.get("written"):
        act = "written"
    elif rep.get("updated"):
        act = "written"
    if out["skipped"]:
        out["targets"].append({"path": rep.get("db") or "", "error": out["skipped"]})
    else:
        out["targets"].append({"path": rep.get("db") or "", "action": act})
    out["backup"] = rep.get("backup")
    out["removed"] = rep.get("removed") or []
    return out


def available() -> bool:
    cs = engine()
    return bool(cs and cs.available())
