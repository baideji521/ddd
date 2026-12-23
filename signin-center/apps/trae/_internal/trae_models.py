# -*- coding: utf-8 -*-
"""TRAE 模型清单（从客户端 state.vscdb 的 model_list_map 导出，见 export_models.py）。

字段：
  id      传给上游的 name（TRAE 的模型名大小写混用，原样保留）
  rate    消耗倍率（0.00 = 免费）
  free    是否限时免费/活动免费
  ctx     上下文窗口 token
  reason  是否推理模型
  vision  是否多模态

重新导出：python _internal/export_models.py
"""
from __future__ import annotations

import json
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
CACHE = HERE.parent / "accounts" / "models_export.json"

# 客户端里的完整清单（2026-12-10 导出，35 个）
FALLBACK = [
    {"id": "Kuka-T", "name": "Kuka-T", "rate": 0.0, "free": True, "ctx": 1000000, "out": 64000, "reason": False, "vision": True},
    {"id": "minimax-m4", "name": "MiniMax-M4", "rate": 0.0, "free": False, "ctx": 1000000, "out": 64000, "reason": True, "vision": False},
    {"id": "Doubao-Seed-Code", "name": "Seed-Code", "rate": 0.06, "free": False, "ctx": 256000, "out": 32000, "reason": True, "vision": False},
    {"id": "mimo-v2.6-flash", "name": "MiMo-V2.6-Flash", "rate": 0.06, "free": False, "ctx": 981504, "out": 64000, "reason": True, "vision": False},
    {"id": "glm-5.3-flash", "name": "GLM-5.3-Flash", "rate": 0.08, "free": False, "ctx": 1000000, "out": 64000, "reason": True, "vision": False},
    {"id": "qwen3.8-flash", "name": "Qwen3.8-Flash", "rate": 0.08, "free": False, "ctx": 1000000, "out": 64000, "reason": True, "vision": False},
    {"id": "minimax-m3.1-flash", "name": "MiniMax-M3.1-Flash", "rate": 0.09, "free": False, "ctx": 1000000, "out": 64000, "reason": True, "vision": False},
    {"id": "deepseek-v4.1-flash", "name": "DeepSeek-V4.1-Flash", "rate": 0.12, "free": False, "ctx": 1000000, "out": 64000, "reason": True, "vision": False},
    {"id": "mimo-v2.6-pro", "name": "MiMo-V2.6-Pro", "rate": 0.15, "free": False, "ctx": 981504, "out": 64000, "reason": True, "vision": False},
    {"id": "DeepSeek-V4-Flash", "name": "DeepSeek-V4-Flash", "rate": 0.2, "free": False, "ctx": 200000, "out": 32000, "reason": True, "vision": False},
    {"id": "Doubao-Seed-2.1-Turbo", "name": "Seed-2.1-Turbo", "rate": 0.2, "free": False, "ctx": 256000, "out": 32000, "reason": True, "vision": False},
    {"id": "qwen-3.7-plus", "name": "Qwen3.7-Plus", "rate": 0.25, "free": False, "ctx": 200000, "out": 32000, "reason": True, "vision": False},
    {"id": "minimax-m3", "name": "MiniMax-M3", "rate": 0.26, "free": False, "ctx": 1000000, "out": 64000, "reason": True, "vision": False},
    {"id": "qwen-3.5", "name": "Qwen3.5-Plus", "rate": 0.26, "free": False, "ctx": 200000, "out": 32000, "reason": True, "vision": False},
    {"id": "qwen-3.6-plus", "name": "Qwen3.6-Plus", "rate": 0.26, "free": False, "ctx": 200000, "out": 32000, "reason": True, "vision": False},
    {"id": "minimax-m2.7", "name": "MiniMax-M2.7", "rate": 0.27, "free": False, "ctx": 200000, "out": 32000, "reason": True, "vision": False},
    {"id": "glm-5.3-flashx", "name": "GLM-5.3-FlashX", "rate": 0.31, "free": False, "ctx": 1000000, "out": 64000, "reason": True, "vision": False},
    {"id": "Doubao-Seed-2.0-Code", "name": "Doubao-Seed-2.0-Code", "rate": 0.39, "free": False, "ctx": 184000, "out": 16000, "reason": True, "vision": False},
    {"id": "kimi-k2.5", "name": "Kimi-K2.5", "rate": 0.48, "free": False, "ctx": 200000, "out": 32000, "reason": True, "vision": False},
    {"id": "glm-5v-turbo", "name": "GLM-5V-Turbo", "rate": 0.51, "free": False, "ctx": 200000, "out": 32000, "reason": True, "vision": True},
    {"id": "step-5-preview", "name": "Step-5", "rate": 0.61, "free": False, "ctx": 1000000, "out": 64000, "reason": True, "vision": False},
    {"id": "qwen4-max", "name": "Qwen4-Max", "rate": 0.69, "free": False, "ctx": 1000000, "out": 64000, "reason": True, "vision": False},
    {"id": "glm-5", "name": "GLM-5", "rate": 0.7, "free": False, "ctx": 200000, "out": 32000, "reason": True, "vision": False},
    {"id": "DeepSeek-V4-Pro", "name": "DeepSeek-V4-Pro", "rate": 0.72, "free": False, "ctx": 200000, "out": 32000, "reason": True, "vision": False},
    {"id": "DeepSeek-V4-Pro-Official", "name": "DeepSeek-V4-Pro (官方)", "rate": 0.72, "free": False, "ctx": 1000000, "out": 64000, "reason": True, "vision": False},
    {"id": "kimi-k2.6", "name": "Kimi-K2.6", "rate": 0.75, "free": False, "ctx": 200000, "out": 32000, "reason": True, "vision": False},
    {"id": "glm-5.3", "name": "GLM-5.3", "rate": 0.78, "free": False, "ctx": 1000000, "out": 64000, "reason": True, "vision": False},
    {"id": "glm-5.4", "name": "GLM-5.4", "rate": 0.78, "free": False, "ctx": 1000000, "out": 64000, "reason": True, "vision": False},
    {"id": "Doubao-Seed-2.1-Pro", "name": "Seed-2.1-Pro-0915", "rate": 0.8, "free": False, "ctx": 1000000, "out": 64000, "reason": True, "vision": False},
    {"id": "Doubao-Seed-Evolving", "name": "Seed-Evolving", "rate": 0.8, "free": False, "ctx": 1000000, "out": 64000, "reason": True, "vision": False},
    {"id": "glm-5.1", "name": "GLM-5.1", "rate": 0.83, "free": False, "ctx": 200000, "out": 32000, "reason": True, "vision": False},
    {"id": "kimi-k3.1-pro", "name": "Kimi-K3.1-Pro", "rate": 1.2, "free": False, "ctx": 1000000, "out": 64000, "reason": True, "vision": False},
    {"id": "qwen3.8-max", "name": "Qwen3.8-Max", "rate": 1.5, "free": False, "ctx": 1000000, "out": 64000, "reason": True, "vision": False},
    {"id": "kimi-k3", "name": "Kimi-K3", "rate": 1.83, "free": False, "ctx": 1000000, "out": 64000, "reason": True, "vision": False},
    {"id": "kimi-k3.1-pro-highspeed", "name": "Kimi-K3.1-Pro-Highspeed", "rate": 1.91, "free": False, "ctx": 1000000, "out": 64000, "reason": True, "vision": False},
]


def _from_cache():
    try:
        raw = json.loads(CACHE.read_text(encoding="utf-8"))
    except Exception:
        return None
    out = []
    for m in raw:
        if not isinstance(m, dict) or not m.get("id"):
            continue
        out.append({
            "id": m["id"],
            "name": m.get("display_name") or m["id"],
            "rate": m.get("rate"),
            "free": bool(m.get("free")),
            "ctx": m.get("context"),
            "out": m.get("max_tokens"),
            "reason": bool(m.get("reasoning")),
            "vision": bool(m.get("multimodal")),
        })
    return out or None


MODELS = _from_cache() or FALLBACK
# 虚拟的「让服务端自选」模型，放最前面
MODELS = [{"id": "trae-auto", "name": "TRAE 自动（服务端选）",
           "rate": None, "free": False, "ctx": 1000000, "out": 64000,
           "reason": True, "vision": True}] + MODELS


def _apply_live_rates() -> int:
    """用服务端实时倍率覆盖写死的值。

    客户端左下角显示的倍率是服务端下发的（consumption_rate），会调价；
    我们早期把倍率硬编码在 FALLBACK 里，服务端一降价就对不上
    （如 DeepSeek-V4.1-Flash 0.12 → 0.06）。这里以实时值为准。
    """
    try:
        import trae_rates as R
        table = R.load() or {}
    except Exception:
        return 0
    if not table:
        return 0
    n = 0
    for m in MODELS:
        mid = m.get("id")
        if not mid:
            continue
        # 用 rate_of 而不是直接查表：它能处理别名
        # （库里叫 DeepSeek-V4-Pro-Official，对外叫 DeepSeek-V4-Pro）
        try:
            rate = R.rate_of(mid)
        except Exception:
            rate = None
        if rate is not None:
            if m.get("rate") != rate:
                n += 1
            m["rate"] = rate
        try:
            if R.is_free(mid):
                m["free"] = True
        except Exception:
            pass
    return n


RATE_UPDATED = _apply_live_rates()


def by_id(mid: str):
    for m in MODELS:
        if m["id"] == mid:
            return m
    return None


def label(m: dict) -> str:
    """OpenCode 里显示的名字：带倍率/免费标记。"""
    if m["rate"] is None:
        return m["name"]
    if m["free"] or m["rate"] == 0:
        tag = " · 限时免费"
    else:
        tag = " · %.2fx" % m["rate"]
    return m["name"] + tag


if __name__ == "__main__":
    print("%-30s %-10s %-6s %s" % ("id", "倍率", "免费", "显示名"))
    for m in MODELS:
        print("%-30s %-10s %-6s %s"
              % (m["id"], ("%.2fx" % m["rate"]) if m["rate"] is not None else "-",
                 "是" if m["free"] else "", label(m)))
    print("共", len(MODELS), "个")
