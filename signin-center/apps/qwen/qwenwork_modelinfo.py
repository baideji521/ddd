# -*- coding: utf-8 -*-
"""从千问办公客户端读取**真实的模型配置**，供同步进 Cherry Studio。

与 TRAE 的 trae_modelinfo.py 同思路：客户端显示什么，我们就同步什么，
不再用 install_opencode.py / qwenwork_relay.py 里写死的 MODELS 常量。

数据来源（按可靠性排序）：
  1. 客户端运行日志 logs/<ts>/main.log 里的
     "Chat modes v2 catalog fetched" —— 这是客户端每次启动从服务端拉的
     权威清单，含每个模型的 max_input_tokens / context_config（默认档 +
     可选窗口）/ price_factor / promotion(会员限免) / is_vl / is_reasoning。
  2. 拿不到日志时返回空 dict，调用方自行回退到硬编码表。

为什么是日志而不是数据库：千问客户端把 catalog 打进 main.log，不落 sqlite；
TRAE 是落 state.vscdb。两边都是「客户端自己的真实配置」，只是载体不同。

对外接口：
    read(force=False) -> {model_key: {...}}   # 带 mtime 缓存
    get(model_key, force=False) -> {...}
    windows(model_key) -> [token_count...]     # 该模型可选上下文档位
"""
from __future__ import annotations

import glob
import json
import os
import pathlib
import time

HERE = pathlib.Path(__file__).resolve().parent

# 客户端日志目录（Roaming\QwenWorkCN\logs\<YYYYMMDDHHMM>\main.log）
LOG_ROOTS = [
    os.path.join(os.environ.get("APPDATA", ""), "QwenWorkCN", "logs"),
    r"C:/Users/Administrator/AppData/Roaming/QwenWorkCN/logs",
]

MARKER = "Chat modes v2 catalog fetched"

_cache = {"map": {}, "sig": None}


def _log_files() -> list:
    files = []
    for root in LOG_ROOTS:
        if not root or not os.path.isdir(root):
            continue
        files += glob.glob(os.path.join(root, "*", "main.log"))
    return files


def _latest_catalog_text() -> str:
    """取最近一次写入 catalog 的 main.log 文本（按 mtime 倒序试）。"""
    files = _log_files()
    if not files:
        return ""
    files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    for f in files[:6]:
        try:
            txt = open(f, encoding="utf-8", errors="replace").read()
        except Exception:
            continue
        if MARKER in txt:
            return txt
    return ""


def _extract_response_body(txt: str) -> dict | None:
    """从最后一处 marker 行里括号配平截出 responseBody 的 JSON。"""
    idx = txt.rfind(MARKER)
    if idx < 0:
        return None
    seg = txt[idx:]
    start = seg.find('"responseBody":')
    if start < 0:
        return None
    j = seg.find("{", start)
    if j < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    end = None
    for k in range(j, len(seg)):
        c = seg[k]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        else:
            if c == '"':
                in_str = True
            elif c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    end = k + 1
                    break
    if end is None:
        return None
    try:
        return json.loads(seg[j:end])
    except Exception:
        return None


def _default_window(cc: dict) -> int | None:
    if not isinstance(cc, dict):
        return None
    for v in cc.values():
        if isinstance(v, dict) and v.get("is_default"):
            tc = v.get("token_count")
            if isinstance(tc, (int, float)) and tc > 0:
                return int(tc)
    return None


def _windows_list(cc: dict) -> list:
    out = []
    if isinstance(cc, dict):
        for v in cc.values():
            if isinstance(v, dict):
                tc = v.get("token_count")
                if isinstance(tc, (int, float)) and tc > 0:
                    out.append(int(tc))
    return sorted(set(out), reverse=True)


def _zh_name(entry: dict) -> str:
    i18n = entry.get("i18n") or {}
    dn = i18n.get("display_name") or {}
    return str(dn.get("zh") or dn.get("en") or entry.get("key") or "")


def _is_free(entry: dict) -> bool:
    promo = entry.get("promotion")
    if isinstance(promo, dict) and promo.get("active"):
        return True
    return float(entry.get("price_factor") or 0) <= 0


def parse_catalog(obj: dict) -> dict:
    cat = (obj or {}).get("catalog") or []
    out = {}
    for e in cat:
        if not isinstance(e, dict):
            continue
        key = str(e.get("key") or "").strip()
        if not key:
            continue
        cc = e.get("context_config") or {}
        maxin = e.get("max_input_tokens")
        dflt = _default_window(cc)
        wins = _windows_list(cc) or ([int(maxin)] if isinstance(maxin, (int, float)) else [])
        # ctx 以客户端默认档为准，缺省回退 max_input_tokens
        ctx = dflt or (int(maxin) if isinstance(maxin, (int, float)) else None)
        out[key] = {
            "id": key,
            "name": _zh_name(e),
            "ctx": ctx,
            "default_ctx": dflt,
            "max_ctx": int(maxin) if isinstance(maxin, (int, float)) else None,
            "windows": wins,
            "out": None,                       # catalog 不报输出上限，交给 relay/回退值
            "rate": e.get("price_factor"),
            "free": _is_free(e),
            "vision": bool(e.get("is_vl")),
            "reasoning": bool(e.get("is_reasoning")),
            "enable": bool(e.get("enable", True)),
            "is_default_mode": bool(e.get("is_default")),
        }
    return out


def read(force: bool = False) -> dict:
    """返回 {model_key: {...}}；读不到客户端日志时返回上次缓存或空 dict。"""
    files = _log_files()
    newest = max((os.path.getmtime(f) for f in files), default=0)
    sig = newest
    if not force and _cache["map"] and _cache["sig"] == sig:
        return _cache["map"]
    txt = _latest_catalog_text()
    obj = _extract_response_body(txt) if txt else None
    parsed = parse_catalog(obj) if obj else {}
    if parsed:
        _cache["map"] = parsed
        _cache["sig"] = sig
        return parsed
    return _cache["map"] or {}


def get(model_key: str, force: bool = False) -> dict:
    return read(force).get(str(model_key or "").strip()) or {}


def windows(model_key: str) -> list:
    return list(get(model_key).get("windows") or [])


if __name__ == "__main__":
    m = read(force=True)
    print("detected models:", len(m))
    for k, v in sorted(m.items(), key=lambda x: -(x[1].get("ctx") or 0)):
        print("%-22s name=%-16s ctx=%-9s max=%-9s free=%-5s vision=%-5s rate=%s" % (
            k, v["name"], v["ctx"], v["max_ctx"], v["free"], v["vision"], v["rate"]))
