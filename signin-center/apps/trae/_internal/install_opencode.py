# -*- coding: utf-8 -*-
"""把 TRAE 中转注册进 Cherry Studio（1:1 对齐 WorkBuddy 的 wb_hook.sync_opencode）。

写入格式（与 WorkBuddy 完全一致）：
    provider.<trae前缀+账号> = {
        "npm": "@ai-sdk/openai-compatible",
        "name": "TRAE CN · <acct>",
        "options": {"baseURL": "http://127.0.0.1:8480/v1",
                    "apiKey": "<REDACTED>"},
        "models": {<该账号勾选的模型>}
    }

要点：
  - 一个账号一个 provider，模型只放该账号在「配置模型」里勾选的
  - apiKey 带 acct:<账号>，中转据此锁定账号（同 WorkBuddy 的 acct:483）
  - 只动本工具生成的 provider，其它 provider 一字不动
  - 写前自动备份，内容没变就不写盘

用法：
    python install_opencode.py                 # 按配置模型窗口的选择写
    python install_opencode.py --dry-run
    python install_opencode.py --all           # 强制暴露全部模型
    python install_opencode.py --only a,b,c    # 只暴露这几个
    python install_opencode.py --port 8480
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import trae_models as M  # noqa: E402
import trae_names as N  # noqa: E402
import trae_api as API  # noqa: E402

PROVIDER_NAME = "TRAE CN"
STATE_FILE = HERE.parent / "accounts" / "model_state.json"
DEFAULT_IDS = ["Kuka-T", "deepseek-v4.1-flash"]


def _log(msg: str) -> None:
    """同步过程写一行日志。

    以前这里全静默：install() 参数写错抛 TypeError 被上层 `except: pass`
    吞掉，表现成"挂件看着没事，但 OpenCode 里一直是旧配置（显示 UUID）"。
    同步出问题必须留痕，否则根本查不到。
    """
    try:
        API.LOGS.mkdir(parents=True, exist_ok=True)
        with open(API.LOGS / "hook.log", "a", encoding="utf-8") as f:
            f.write("%s [cherry] %s\n"
                    % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


# ------------------------------------------------------------------ 模型选择
def load_state() -> dict:
    """读「配置模型」窗口写入的每账号选择。"""
    try:
        d = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("accounts"), dict):
            return d
    except Exception:
        pass
    return {"version": 1, "accounts": {}}


def selected_for(acc: str, st: dict | None = None) -> list:
    """某账号勾选的模型 id；没配过用默认两个。"""
    st = st if st is not None else load_state()
    val = (st.get("accounts") or {}).get(acc) or {}
    ids = val.get("models")
    if isinstance(ids, list) and ids:
        return [str(x) for x in ids if str(x)]
    return list(DEFAULT_IDS)


def provider_id(acc: dict | str) -> str:
    """provider id：trae + 账号（对齐 WorkBuddy 的 wb+账号）。"""
    name = acc.get("name") if isinstance(acc, dict) else acc
    raw = str(name or "").strip()
    safe = "".join(c for c in raw if c.isalnum() or c in "-_")
    return "trae" + safe


# ------------------------------------------------------------------ provider
def build_provider(port: int, acc: dict, ids: list,
                   ctx_override: int = 0) -> dict | None:
    """按该账号勾选的模型生成 provider；一个模型都没有返回 None。

    模型的倍率、上下文、推理档位全部取客户端真实值
    （trae_modelinfo 直接读 state.vscdb），不再用写死的常量，
    否则客户端调价/改档位后 OpenCode 里就对不上了。
    """
    try:
        import trae_modelinfo as MI
        info = MI.read(str(acc.get("user_id") or ""))
    except Exception:
        info = {}
    models = {}
    for mid in ids:
        m = M.by_id(mid)
        live = info.get(mid) or {}
        if not m and not live:
            continue
        base = dict(m or {})
        # 以客户端真实信息为准
        if live:
            base["rate"] = live.get("rate")
            base["free"] = live.get("free")
            if live.get("ctx"):
                base["ctx"] = live["ctx"]
            if live.get("out"):
                base["out"] = live["out"]
            if live.get("name"):
                base["name"] = live["name"]
            base["vision"] = live.get("vision", base.get("vision"))
            base["reason"] = live.get("reasoning", base.get("reason"))

        ctx = int(base.get("ctx") or 200000)
        # 「上下文」框只作为上限：不放大模型真实上限，只允许往下压
        if ctx_override > 0:
            ctx = min(ctx, int(ctx_override))
        # ★ 模型标称窗口（400k / 1M）是「模型能力」，不是「这条通道能吃多少」。
        # agent 通道实测 ~8.6 万 token 起回空流，把标称值写进客户端只会让它
        # 以为"才用了 15%"，永远不会自己压缩。这里按真实可用窗口封顶，
        # 客户端据此自动压缩（compaction.buffer 见 install()）。
        _cap = int(os.environ.get("TRAE_AGENT_CTX_CAP", "90000") or "0")
        if _cap > 0:
            ctx = min(ctx, _cap)
        entry = {
            "name": M.label({**base, "rate": base.get("rate")}),
            "tool_call": True,
            "attachment": bool(base.get("vision")),
            "reasoning": bool(base.get("reason")),
            "limit": {
                "context": ctx,
                "output": int(base.get("out") or 32000),
            },
        }
        # 推理档位：必须严格按 OpenCode 的 schema 写。
        #   variants: 对象（不是数组！），key 是档位名，
        #             值可以是 {} 或 {"disabled": true}
        #   绝不能写 defaultVariant —— schema 里 additionalProperties:false，
        #   多一个字段会让整个 provider 校验失败，模型直接不显示。
        # 档位名用 OpenCode 认的 low / medium / high / xhigh
        # （客户端原生的 light/high/extra_high 已映射过）。
        levels = live.get("levels") or []
        if levels:
            entry["variants"] = {lv: {} for lv in levels}
        models[mid] = entry
    if not models:
        return None
    return {
        "npm": "@ai-sdk/openai-compatible",
        "name": "%s · %s" % (PROVIDER_NAME, N.display_of(acc) or acc.get("name")),
        # 让 Cherry Studio 把本 provider 当 OpenCode 预设派生，自动为每个对话
        # 发 x-opencode-session（窗口唯一值），配合中转 TRAE_STRICT_WINDOW 实现
        # 「同窗口连续、跨窗口全新」。cherry_sync.to_rows 会读此字段写入
        # user_provider.preset_provider_id。
        "presetProviderId": "opencode",
        "options": {
            "baseURL": "http://127.0.0.1:%d/v1" % port,
            "apiKey": "acct:%s" % acc.get("name"),
        },
        "models": models,
    }


def build_plans(port: int, only: list | None = None,
                use_all: bool = False) -> dict:
    """给每个账号生成 provider。

    only   给了就所有账号都用这几个（调试用）
    use_all 忽略选择，暴露全部模型
    """
    st = load_state()
    plans = {}
    accounts = [e for e in API.load_registry().get("accounts", []) if e.get("name")]
    if not accounts:
        return plans
    for e in accounts:
        acc = API.entry(e["name"])
        ctx_override = 0
        if use_all:
            ids = [m["id"] for m in M.MODELS]
        elif only:
            ids = list(only)
        else:
            ids = selected_for(acc.get("name"), st)
            val = (st.get("accounts") or {}).get(acc.get("name")) or {}
            try:
                ctx_override = int(val.get("context") or 0)
            except Exception:
                ctx_override = 0
        want = build_provider(port, acc, ids, ctx_override)
        if want is None:
            continue
        plans[provider_id(acc)] = want
    return plans


def _cherry():
    """取 Cherry Studio 同步引擎（找不到返回 None）。

    2026-12-13 变更：模型的落点从 opencode.json 改成 Cherry Studio。
    引擎放在签到中心 hub/cherry_sync.py；找不到就是「装错位置」，
    由调用方报错，绝不再退回写 opencode.json。
    """
    try:
        root = HERE.parents[2] if len(HERE.parents) >= 3 else HERE.parent
        cands = [root / "hub" / "cherry_sync.py",
                 HERE.parent / "hub" / "cherry_sync.py",
                 HERE.parents[1] / "hub" / "cherry_sync.py"]
        import importlib.util
        for c in cands:
            if c.is_file():
                if "_cherry_sync" in sys.modules:
                    return sys.modules["_cherry_sync"]
                spec = importlib.util.spec_from_file_location("_cherry_sync", str(c))
                mod = importlib.util.module_from_spec(spec)
                sys.modules["_cherry_sync"] = mod
                spec.loader.exec_module(mod)
                return mod
    except Exception:
        pass
    return None


def install(port: int = 8480, dry_run: bool = False,
            only: list | None = None, use_all: bool = False,
            per_account: bool = True) -> dict:
    """按账号把模型写进 Cherry Studio。返回报告。

    per_account 仅为兼容旧调用点保留：本工具的 provider 天然就是
    一账号一个（trae<acct> / trae<acct>），没有"合并成单账号"的模式，
    传 False 也照旧按账号写。
    """
    plans = build_plans(port, only, use_all)

    cs = _cherry()
    if cs is not None and cs.available():
        rep = cs.sync(plans, kind="trae", port=port, dry_run=dry_run)
        n_mod = sum(int(d.get("models") or 0)
                    for d in (rep.get("providers") or {}).values()
                    if isinstance(d, dict))
        act = "unchanged"
        if rep.get("written") or rep.get("updated"):
            act = "written"
        target = {"path": rep.get("db") or "", "action": act}
        if rep.get("skipped"):
            target = {"path": rep.get("db") or "", "error": rep["skipped"]}
        report = {"providers": sorted(rep.get("providers") or {}),
                  "targets": [target], "models": n_mod,
                  "url": "http://127.0.0.1:%d/v1" % port,
                  "removed": rep.get("removed") or []}
        _log("CherryStudio 同步 providers=%s models=%d %s"
             % (",".join(report["providers"]) or "-", n_mod,
                target.get("action") or target.get("error")))
        return report

    # 找不到 CherryStudio 同步引擎（通常是挂件被单独拷出去了）。
    # 这里不再退回写 opencode.json —— 落点已经统一到 Cherry Studio。
    _log("CherryStudio 同步引擎不可用，跳过（目标 %d 个 provider）" % len(plans))
    return {"providers": sorted(plans), "targets": [], "models": 0,
            "url": "http://127.0.0.1:%d/v1" % port,
            "skipped": "engine-missing"}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="把 TRAE 中转到 Cherry Studio")
    ap.add_argument("--port", type=int, default=8480)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--all", action="store_true", help="暴露全部模型")
    ap.add_argument("--only", default="", help="逗号分隔的模型 id")
    a = ap.parse_args()
    only = [x.strip() for x in a.only.split(",") if x.strip()]
    print(json.dumps(install(a.port, a.dry_run, only, a.all),
                     ensure_ascii=False, indent=1))
