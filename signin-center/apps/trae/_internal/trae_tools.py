# -*- coding: utf-8 -*-
"""自动推导工具名双向映射：不写死任何工具名单。

## 为什么不再写死

以前用 TOOL_ALIASES / STANDARD_REVERSE 两张硬编码表把 bash↔Shell 对上。
问题：
  - 客户端升级、换名（比如 OpenCode 从 shell 改叫 bash）就失效
  - 新增 MCP 工具必须手动加表
  - TRAE 新增内置工具也认不出来

## 怎么自动推导

OpenCode 发来的 tools 里，每个工具都带 name 和 description。
TRAE 的内置工具名是 PascalCase，且其 112 个工具清单是固定的（模板里有）。

所以：
  上行：用「名字归一化后相等」或「首字母大写」去匹配 TRAE 的清单；
        匹配不到的，当作 MCP/自定义工具，原名透传。
  下行：反过来查同一张映射表。

映射表完全由「本次请求的 tools」+「TRAE 模板的 available_tool_list」
推导出来，不含任何手写的工具别名。
"""
from __future__ import annotations

import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import trae_agent_template as TPL   # noqa: E402

# 归一化：小写 + 去掉非字母数字
_norm = lambda s: re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def trae_builtin_names() -> dict:
    """TRAE 内置工具名的归一化索引：{归一化名: 原始 PascalCase 名}。

    来自模板里的 available_tool_list（112 个，真实抓包），不是手写的。
    """
    out = {}
    for n in (TPL.FULL_TOOL_LIST or []):
        out.setdefault(_norm(n), n)
    return out


def tool_aliases() -> dict:
    """读语义对照表（data/tool_aliases.json）。

    只收录「拼写不同但语义相同」的工具名（bash→Shell）。
    同名工具不在这里，由 build_tool_pairs 自动匹配。
    这是**配置**不是代码：客户端换名时改 JSON 即可，不用改程序。
    """
    p = pathlib.Path(__file__).resolve().parent.parent / "data" / "tool_aliases.json"
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        up = doc.get("up") or {}
        return {str(k).lower(): str(v) for k, v in up.items() if v}
    except Exception:
        return {}


def client_side_tools() -> set:
    """必须在客户端本地执行的工具名（小写）。

    来自 data/tool_aliases.json 的 client_side。这类工具不能改写成 TRAE
    内置工具：语义虽然同名，执行主体不同（OpenCode 的 skill 读本地
    SKILL.md，TRAE 的 Skill 读另一套库），改写会让结果错。
    原样透传 + 注册进 mcp_tool_list，交回客户端执行。
    """
    p = pathlib.Path(__file__).resolve().parent.parent / "data" / "tool_aliases.json"
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        return {str(x).lower() for x in (doc.get("client_side") or []) if x}
    except Exception:
        return set()


def build_tool_pairs(body: dict) -> dict:
    """推导本次请求的双向映射。

    返回 {
      "up":   {客户端名: TRAE 名},     # 上行用
      "down": {归一化 TRAE 名: 客户端名},  # 下行用
      "mcp":  [客户端 MCP 工具],        # 需注册进 mcp_tool_list
      "builtin": {归一化名: TRAE 名},
    }
    """
    builtin = trae_builtin_names()
    alias = tool_aliases()
    cside = client_side_tools()
    up, down, mcp = {}, {}, []

    for t in body.get("tools") or []:
        if not isinstance(t, dict):
            continue
        fn = t.get("function") or t
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        n = _norm(name)
        # 0) 必须由客户端本地执行的工具：不改名，原名透传 + 当客户端工具注册。
        #    这类工具和 TRAE 内置工具同名但执行主体不同，改名会拿到错的东西。
        if name.lower() in cside:
            up[name] = name
            down[n] = name
            mcp.append({
                "name": name,
                "description": str(fn.get("description") or "")[:900],
                "parameters": fn.get("parameters") or {},
            })
            continue
        # 1) 配置里的语义对照（bash → Shell）
        target = alias.get(name.lower())
        if target and _norm(target) not in builtin:
            target = None
        # 2) 同名自动匹配（read → Read）
        if not target:
            target = builtin.get(n)
        if not target:
            cap = name[:1].upper() + name[1:]
            if _norm(cap) in builtin:
                target = builtin[_norm(cap)]
        if target:
            up[name] = target
            down[_norm(target)] = name
            down[n] = name
        else:
            # 对不上：当作 MCP / 自定义工具，原名透传
            up[name] = name
            down[n] = name
            mcp.append({
                "name": name,
                "description": str(fn.get("description") or "")[:900],
                "parameters": fn.get("parameters") or {},
            })
    return {"up": up, "down": down, "mcp": mcp, "builtin": builtin}


def down_aliases() -> dict:
    """下行别名：上游吐出的名字 → 客户端真实工具名。

    上游偶尔会给出目录里没有的名字（实测吐过裸 "Task"，而客户端只有
    subagent）。不接住就只能丢弃整轮、让客户端重试，白烧一次。
    只接「客户端确实拥有」的那个名字，宁缺毋滥。
    """
    p = pathlib.Path(__file__).resolve().parent.parent / "data" / "tool_aliases.json"
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        down = doc.get("down") or {}
        return {str(k).lower(): str(v) for k, v in down.items() if v}
    except Exception:
        return {}


def resolve_down(trae_name: str, pairs: dict, known: set) -> str:
    """下行：TRAE 名 → 客户端名。

    只认本请求推导出的**精确**映射 + 客户端实际注册过的名字。
    翻不出来的一律返回空（调用方丢弃），避免客户端执行时报 no such tool。

    这里绝对不能用"名字包含关系"兜底：
      TodoWrite 归一化是 todowrite，客户端有 write，
      "write" in "todowrite" 成立 → 会把待办写入误判成文件写入，
      客户端于是报 Invalid arguments for tool "write": path/content Missing key。
      （实测：模型调 TodoWrite 的 todos 参数被发给了 write 工具）
    """
    nm = str(trae_name or "").strip()
    if not nm or _norm(nm) == "finish":
        return ""
    # 先看下行别名表（只认客户端真实拥有的名字）
    _al = down_aliases().get(_norm(nm))
    if _al:
        for _k in known or ():
            if _norm(_k) == _norm(_al):
                return _k
    d = pairs.get("down") or {}
    got = d.get(_norm(nm))
    if got:
        return got
    # 没有精确映射就是客户端没有这个工具 → 丢弃
    return ""


if __name__ == "__main__":
    demo = {"tools": [
        {"function": {"name": "bash", "parameters": {}}},
        {"function": {"name": "read", "parameters": {}}},
        {"function": {"name": "glob", "parameters": {}}},
        {"function": {"name": "iphone_screenshot",
                      "description": "iPhone 截图", "parameters": {}}},
    ]}
    p = build_tool_pairs(demo)
    print("上行:", json.dumps(p["up"], ensure_ascii=False))
    print()
    print("MCP:", [t["name"] for t in p["mcp"]])
    print()
    known = set(v.lower() for v in p["up"].values())
    print("下行:")
    for n in ("Shell", "Read", "Glob", "Edit", "iphone_screenshot",
              "browser_navigate", "finish"):
        print("  %-20s -> %r" % (n, resolve_down(n, p, known)))
