# -*- coding: utf-8 -*-
"""签到中心 · 一键把三套挂件的模型写进 Cherry Studio。

以前三个挂件各自往 `~/.config/opencode/opencode.json` 写 provider 和模型。
现在改成同样写入 Cherry Studio 的 `cherrystudio.sqlite`（user_provider / user_model），
OpenCode 那份保留不动（两个客户端可以并存）。

设计要点：
  * **不重算业务**：provider / 模型清单直接调各挂件自己的 build_provider()，
    上下文、倍率、推理档位、名字全部与 OpenCode 那份同源，不会两边漂移。
  * **互不干扰**：TRAE 写 trae*，千问写 qw_*，WorkBuddy 写 wb*，
    各自只处理自己前缀 + baseURL 指向自己端口的记录。
  * **可单独跑**：`python -m hub.cherry_sync_all --only trae` 只同步一类。
  * **先清除再写入**：每次同步都把本轮 provider 名下的旧模型行删掉再整批插，
    旧模型 / 旧能力标记不会残留；`--no-reset` 可关掉这个行为。
  * Cherry Studio 正在跑也照写（用户要求实时同步）；它有自己的内存态，
    库改完最好重开一次 Cherry 才能看到新的模型能力。

用法：
    python -m hub.cherry_sync_all                 # 三类全同步
    python -m hub.cherry_sync_all --only trae     # 只同步 TRAE
    python -m hub.cherry_sync_all --dry           # 只看会写什么
    python -m hub.cherry_sync_all --status        # 看当前库里的状态
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from hub import cherry_sync as CS          # noqa: E402
from hub import paths                      # noqa: E402

PORTS = {"trae": 8480, "qw": 8470, "wb": 8460}


# ------------------------------------------------------------------ 各挂件
# 三个挂件里有两份同名 install_opencode.py（TRAE / 千问），直接 import 会
# 被先入的 sys.path 抢走（实测两次拿到的是同一个 TRAE 版本），所以都用
# importlib 按文件路径加载，并给各自独立的模块名。同时**不能**把挂件目录
# 拷到 sys.path：apps\work\_internal 里带着 python313.dll，会让 Python 3.12 的
# `import ctypes` 直接失败（Module use of python313.dll conflicts）。

def _load(path: str, name: str):
    import importlib.util
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def plans_trae(port: int = 8480) -> dict:
    """TRAE：直接用 _internal/install_opencode.build_plans()。"""
    IO = _load(os.path.join(paths.TRAE_INTERNAL, "install_opencode.py"),
               "_io_trae")
    return IO.build_plans(port)


def plans_qwen(port: int = 8470) -> dict:
    """千问：按账号一个 provider，模型清单与 opencode 那份一致。"""
    qdir = os.path.join(paths.APPS, "qwen")
    IO = _load(os.path.join(qdir, "install_opencode.py"), "_io_qwen")
    # account_names() 里 `import qwenwork_accounts` 需要千问目录在 sys.path 上
    added = False
    if qdir not in sys.path:
        sys.path.insert(0, qdir)
        added = True
    try:
        out = {}
        for alias, display in IO.account_names():
            p = IO.build_provider(port, alias)
            p["name"] = "千问办公 · %s" % display
            out[IO.ACCOUNT_PREFIX + alias] = p
        # 账号池的「轮询模型」也一起带过去（选中即自动遍历账号）
        pool = _qwen_pool_provider(IO, port)
        if pool:
            out[IO.POOL_PROVIDER] = pool
        return out
    finally:
        if added:
            try:
                sys.path.remove(qdir)
            except ValueError:
                pass


def _qwen_pool_provider(IO, port: int):
    """把千问轮询池配置翻成 provider；没配轮询就返回 None。"""
    try:
        import qwenwork_pool as P
        cfg = P.load_config()
    except Exception:
        return None
    models = [str(m) for m in (cfg.get("models") or []) if str(m)]
    if not models:
        return None
    limits = {m[0]: (m[2], m[3]) for m in IO.MODELS}
    ms = {}
    for m in models:
        ctx, out = limits.get(m, (960000, 128000))
        ms["轮询模型_" + m] = {
            "name": "轮询模型_" + m,
            "tool_call": True,
            "attachment": False,
            "reasoning": True,
            "limit": {"context": ctx, "output": out},
        }
    return {
        "npm": "@ai-sdk/openai-compatible",
        "name": "千问办公 轮询",
        "options": {"baseURL": "http://127.0.0.1:%d/v1" % port,
                    "apiKey": "<REDACTED>"},
        "models": ms,
    }


def plans_work(port: int = 8460) -> dict:
    """WorkBuddy：按 ~/.workbuddy/models.json 的账号条目划分。"""
    # 不能把 apps\work\_internal 放进 sys.path：那里的 python313.dll 会让
    # Python 3.12 的 import ctypes 直接失败。按文件路径加载即可。
    H = _load(os.path.join(paths.WORK_INTERNAL, "wb_hook.py"), "_wb_hook")
    try:
        with open(H.MODELS_PATH, encoding="utf-8") as f:
            raw = json.load(f)
        entries = raw if isinstance(raw, list) else (raw.get("models") or [])
    except Exception:
        return {}
    by_acc = {}
    for e in entries:
        if not isinstance(e, dict):
            continue
        eid = str(e.get("id") or "")
        if "-" not in eid:
            continue
        by_acc.setdefault(eid.split("-")[0], []).append(e)
    out = {}
    for acc, items in by_acc.items():
        p = H._opencode_provider(acc, items)
        if p:
            out["wb" + acc] = p
    pool = _wb_pool_provider(H, port)
    if pool:
        out["workbuddy_pool"] = pool
    return out


def _wb_pool_provider(H, port: int):
    """WorkBuddy 轮询池（orch/pool_config.json 里的「轮询模型_xxx」）。

    WorkBuddy 没有 wb_pool.py，池配置是 relay 直接读的 JSON，这里照读即可。
    """
    try:
        with open(os.path.join(paths.WORK, "orch", "pool_config.json"),
                  encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        return None
    models = [str(m) for m in (cfg.get("models") or []) if str(m)]
    if not models:
        return None
    ms = {}
    for m in models:
        ms["轮询模型_" + m] = {
            "name": "轮询模型_" + m,
            "tool_call": True,
            "attachment": True,
            "reasoning": True,
            "limit": {"context": 960000, "output": 64000},
        }
    return {
        "npm": "@ai-sdk/openai-compatible",
        "name": "WorkBuddy 轮询",
        "options": {"baseURL": "http://127.0.0.1:%d/v1" % port,
                    "apiKey": "<REDACTED>"},
        "models": ms,
    }


BUILDERS = {"trae": plans_trae, "qw": plans_qwen, "wb": plans_work}


# ------------------------------------------------------------------ 入口
def run(kinds: list, *, dry: bool = False, force: bool = False,
        prune: bool = True, reset: bool = True) -> dict:
    out = {}
    for kind in kinds:
        port = PORTS[kind]
        try:
            plans = BUILDERS[kind](port)
        except Exception as exc:
            out[kind] = {"skipped": "build-failed: %s" % exc}
            continue
        out[kind] = CS.sync(plans, kind=kind, port=port,
                            dry_run=dry, force=force, prune=prune,
                            reset=reset)
    return out


def summary(rep: dict) -> str:
    """一句话结论，直接给挂件状态栏用。"""
    ok = [k for k, v in rep.items()
          if not v.get("skipped") and not str(v.get("skipped") or "").startswith("x")]
    n = sum(len(v.get("providers") or {}) for v in rep.values())
    m = sum(int(d.get("models") or 0)
            for v in rep.values()
            for d in (v.get("providers") or {}).values()
            if isinstance(d, dict))
    skip = {k: v.get("skipped") for k, v in rep.items() if v.get("skipped")}
    if skip:
        return "CherryStudio 已同步 %d 个账号 / %d 个模型；跳过：%s" % (
            n, m, "，".join("%s(%s)" % (k, s) for k, s in skip.items()))
    return "CherryStudio 已同步 %d 个账号 / %d 个模型" % (n, m)


def main(argv) -> int:
    ap = argparse.ArgumentParser(description="把三套挂件的模型写进 Cherry Studio")
    ap.add_argument("--only", default="", help="trae / qw / wb，逗号分隔；留空=全部")
    ap.add_argument("--dry", action="store_true", help="只预览，不写库")
    ap.add_argument("--force", action="store_true",
                    help="Cherry Studio 正在运行时也强写（不推荐）")
    ap.add_argument("--no-prune", action="store_true", help="不清理已下线账号")
    ap.add_argument("--no-reset", action="store_true",
                    help="不清除旧模型行，只做增量覆盖（默认是先清除再写入）")
    ap.add_argument("--status", action="store_true", help="只看库里现状")
    a = ap.parse_args(argv)

    if a.status:
        print(json.dumps(CS.probe(), ensure_ascii=False, indent=1))
        return 0

    kinds = [k.strip() for k in (a.only or "").split(",") if k.strip()] or \
        ["trae", "qw", "wb"]
    bad = [k for k in kinds if k not in BUILDERS]
    if bad:
        print("未知类别：%s（可选 trae / qw / wb）" % ", ".join(bad))
        return 2

    rep = run(kinds, dry=a.dry, force=a.force, prune=not a.no_prune,
              reset=not a.no_reset)
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    print("\n" + summary(rep))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
