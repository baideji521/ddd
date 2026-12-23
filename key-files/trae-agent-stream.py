# -*- coding: utf-8 -*-
"""relay 的 agent 原生通道：走 create_agent_task，拿原生 tool_calls。

与旧的 /api/ide/v1/chat 通道并存：
  - 有 tools 且模型支持原生调用 → agent 通道（原生 tool_calls）
  - 否则 → 旧通道（文本解析兜底）
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import sys
import threading
import time

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(HERE))

import trae_api as API                      # noqa: E402
import trae_agent_client as AC              # noqa: E402

_log_lock = threading.Lock()

# 单个会话累积的历史 id 上限（仅在开启下发历史时生效）。
HISTORY_IDS_MAX = int(os.environ.get("TRAE_HISTORY_IDS_MAX", "1000") or "1000")

# 是否把上游会话历史 id（history_id_list）发回上游。
#
# 默认 auto：有记录就发，没记录不发。
# 安全前提是**会话键已按 账号+模型 隔离**（见 _conv_key_of），
# 所以这里记录的 id 一定是同一账号、同一模型下产生的，不会串线。
# 万一上游仍然拒绝（id 被清理），流式路径会自动去掉历史重试一次。
# TRAE_SEND_HISTORY=1 强制发，=0 强制不发。
SEND_HISTORY = os.environ.get("TRAE_SEND_HISTORY", "auto").strip().lower()


def _client_manages_context(body: dict) -> bool:
    """客户端是否自己带完整上下文（messages 里已经有 assistant 轮次）。

    OpenCode 就是这种：每次请求重发整个对话，所以不需要上游的
    history_id_list；而换成别的简单客户端（只发 system+user）时，
    它依赖上游记忆，这时必须把历史 id 传下去才能接着聊。
    """
    try:
        for m in (body.get("messages") or []):
            if isinstance(m, dict) and m.get("role") == "assistant":
                return True
    except Exception:
        pass
    return False


def _merge_arg(old, new):
    """把分片值合并进已有值。

    · 字符串：直接拼接（上游按字段增量下发）
    · 字典：递归合并
    · 数组：按下标逐项递归合并（不能整体覆盖！）

    为什么不能整体覆盖：实测 AskUserQuestion 的 questions 数组是分片来的：
        {"questions":[{"question":"...","header":"...","options":[...]}]}
        {"questions":[{"multiSelect":false}]}
    整体覆盖会只剩最后一片，客户端就报
        Invalid arguments for tool "question":
        - questions[0].question: Missing key
        - questions[0].header: Missing key
    """
    if isinstance(old, str) and isinstance(new, str):
        return old + new
    if isinstance(old, dict) and isinstance(new, dict):
        out = dict(old)
        for k, v in new.items():
            out[k] = _merge_arg(out[k], v) if k in out else v
        return out
    if isinstance(old, list) and isinstance(new, list):
        out = list(old)
        for i, v in enumerate(new):
            if i < len(out):
                out[i] = _merge_arg(out[i], v)
            else:
                out.append(v)
        return out
    return new


def log(msg: str) -> None:
    try:
        import trae_logs as LG
        API.LOGS.mkdir(parents=True, exist_ok=True)
        line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
        with _log_lock:
            LG.append_line(API.LOGS, "relay", ".log", line)
    except Exception:
        pass


# ------------------------------------------------------------------ 消息转换
def _json_ok(s: str) -> bool:
    try:
        json.loads(s)
        return True
    except Exception:
        return False


def _better_args(new: str, old: str) -> bool:
    """兼容旧调用：判断新片是否值得记录（保留，实际合并看 merge_args）。"""
    return bool(new) and new != old


def _esc(v: str) -> str:
    """取 JSON 字符串转义后的内部部分（不含两侧引号）。"""
    return json.dumps(v, ensure_ascii=False)[1:-1]


class ArgStreamer:
    """把 TRAE「按字段增量」实时转成 OpenAI「整串增量」。

    OpenAI 客户端对 arguments 做**字符串拼接**，所以只要求
    「所有 delta 拼起来 == 合法 JSON」，中间态可以不是合法 JSON。

    做法：手工拼 JSON 文本，按 key 出现顺序增量输出：
        {  "command":"<值增量连续追加>"  ,"description":"<值增量>"  }
        同名 key 的增量直接续写；新 key 先补 "," + "key":"
    结束时补 "} 收尾。
    """

    def __init__(self):
        self.started = False
        self.cur_key = None
        self.keys: list[str] = []
        self.merged: dict = {}

    def feed(self, obj: dict) -> str:
        out = []
        if not self.started:
            out.append("{")
            self.started = True
        for k, v in obj.items():
            raw = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
            if k == self.cur_key:
                # 同名 key：值增量续写
                out.append(_esc(raw))
            else:
                if self.cur_key is not None:
                    out.append('","')      # 关上一个值 + 逗号
                else:
                    out.append('"')        # 第一个 key 前的开引号
                out.append(_esc(str(k)))
                out.append('":"')
                out.append(_esc(raw))
                self.cur_key = k
                self.keys.append(k)
            if k in self.merged and isinstance(self.merged[k], str) \
                    and isinstance(raw, str):
                self.merged[k] += raw
            else:
                self.merged[k] = raw
        return "".join(out)

    def finish(self) -> str:
        if not self.started:
            return "{}"
        return '"}' if self.keys else "}"

    def result(self) -> str:
        """完整参数（非流式或兜底用）。"""
        if not self.keys:
            return "{}"
        return json.dumps(self.merged, ensure_ascii=False)


def merge_args(parts: list) -> str:
    """按 key 增量拼接 arguments 分片。

    TRAE agent 的 arguments 不是 OpenAI 那种「整串 delta」，
    而是「按字段的增量」：同名 key 的值要串接，新 key 直接新增。

    实测（Shell）：
      {"command":"uname -s 2"}
      {"command":">/dev/null; echo ..."}
      {"command":" ls -d ..."}
      → command = "uname -s 2>/dev/null; echo ...; ls -d ..."

    流式输出时不做合并，每片原样作为 delta 下发；
    只有非流式需要在这里拼成完整 JSON。
    """
    acc: dict = {}
    for raw in parts:
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue
        for k, v in obj.items():
            if isinstance(v, str):
                acc[k] = (acc.get(k) or "") + v
            else:
                acc[k] = v
    if not acc:
        return "{}"
    return json.dumps(acc, ensure_ascii=False)


def to_task_text(body: dict) -> str:
    """把 OpenAI messages 压成 TRAE agent 的单个 user_input 文本。

    agent 协议只吃一段 text_content + query，历史靠服务端会话，
    所以这里把 system / 历史轮次按对话形式拼进去。
    """
    msgs = body.get("messages") or []
    if not msgs:
        return str(body.get("prompt") or body.get("input") or "")
    system, parts = [], []
    for m in msgs:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "user")
        content = m.get("content")
        if isinstance(content, list):
            _txt, _imgs = [], []
            for c in content:
                if not isinstance(c, dict):
                    continue
                if c.get("type") == "text":
                    _txt.append(str(c.get("text") or ""))
                elif c.get("type") in ("image_url", "image", "input_image"):
                    # 图片统一落成本地文件、把路径告诉模型（和原生客户端
                    # render_context.upload_dir 的做法一致）。模型用 Read 看。
                    # 上游 agent 的图片分片要 image_id，那是客户端本地
                    # harness 的私有上传链路，中转够不着。
                    _p = ""
                    try:
                        import trae_relay as _R
                        _p = _R._img_to_file(c)
                    except Exception:
                        _p = ""
                    if _p:
                        _imgs.append("[附图：%s（可用 Read 工具查看）]" % _p)
            content = "".join(_txt)
            if _imgs:
                content = (content + "\n" + "\n".join(_imgs)).strip()
        content = str(content or "").strip()
        if not content:
            continue
        if role in ("system", "developer"):
            system.append(content)
        elif role == "assistant":
            parts.append("Assistant: " + content)
        elif role == "tool":
            parts.append("Tool result: " + content)
        else:
            parts.append(content)
    body_text = "\n\n".join(parts) if parts else ""
    return ("\n\n".join(system) + "\n\n" + body_text).strip() if system else body_text


# ------------------------------------------------------------------ 工具名映射
# 工具名的双向翻译完全交给 trae_tools（自动推导 + data/tool_aliases.json 配置）。
# 这里不再保留任何硬编码的工具名对照表 —— 客户端换名只需改 JSON。


def map_tool_name(name: str) -> str:
    """兼容旧调用：把客户端工具名映射到 TRAE 名。

    映射来源与主流程一致（trae_tools），不再用写死的表。
    """
    try:
        import trae_tools as TT
        pairs = TT.build_tool_pairs({"tools": [{"function": {"name": name}}]})
        return (pairs.get("up") or {}).get(name) or name
    except Exception:
        return str(name or "").strip()


def build_arg_maps(body: dict) -> dict:
    """建立每个工具的参数名映射：模型/上游可能给的键 → 客户端真实键。

    为什么必须做：
      工具名对上还不够，参数名也得对上。OpenCode 的 read 工具要
      {"path": ...}，但模型常按别的习惯给 {"file_path": ...}
      或 {"filePath": ...}，客户端就会报
      `Invalid arguments for tool "read": - path` 整轮失败。

    做法：用客户端 tools 里每个工具**真实的** properties 键建索引，
    并把常见别名归一化后指过去。不猜、不硬编码工具名。
    """
    out: dict = {}
    for t in body.get("tools") or []:
        if not isinstance(t, dict):
            continue
        fn = t.get("function") or t
        nm = str(fn.get("name") or "").strip()
        if not nm:
            continue
        params = fn.get("parameters") or {}
        props = params.get("properties") or {}
        if not isinstance(props, dict) or not props:
            continue
        index = {}
        # 递归收集所有层级里的属性名（含 items.properties）：
        # question 这类工具的 multiple 在 questions[].items 里，
        # 只收集顶层会导致嵌套字段改不了名。
        def _collect(props):
            for key, spec in (props or {}).items():
                if not isinstance(key, str):
                    continue
                index.setdefault(_norm_key(key), key)
                if isinstance(spec, dict):
                    sub = spec.get("properties")
                    if isinstance(sub, dict):
                        _collect(sub)
                    items = spec.get("items")
                    if isinstance(items, dict):
                        _collect(items.get("properties"))

        _collect(props)
        # 常见别名：模型习惯用 file_path / filename / file 表示路径
        for key in props:
            nk = _norm_key(key)
            if nk == "path":
                for alias in ("filepath", "filename", "file", "pathname"):
                    index.setdefault(alias, key)
            if nk == "filepath":
                for alias in ("path", "filename", "file"):
                    index.setdefault(alias, key)
            # 多选/选项这类字段，两边叫法不同：
            #   客户端 multiple / options   ←→  TRAE multiSelect / choices
            if nk == "multiple":
                for alias in ("multiselect", "multiselects", "multi",
                              "multiplechoice"):
                    index.setdefault(alias, key)
            if nk == "options":
                for alias in ("choices", "optionlist"):
                    index.setdefault(alias, key)
            if nk == "command":
                for alias in ("cmd", "commandline", "shellcommand"):
                    index.setdefault(alias, key)
        out[nm.lower()] = index
    return out


# 参数名别名兜底：当客户端 schema 里只有一个明显的“路径”参数时，
# 把模型给的各种写法都指过去（很多工具都只有一个路径参数）。
_PATH_ALIASES = ("path", "filepath", "file_path", "filename", "file",
                 "file_name", "name", "uri", "target")


def _norm_key(k: str) -> str:
    """归一化参数名：file_path / file-path / filePath → filepath。"""
    return re.sub(r"[^a-z0-9]", "", str(k or "").lower())


# 全局参数别名：这些字段在嵌套结构里也会出现（如 questions[].multiple），
# 不能只靠顶层 properties 建索引。只收录"语义明确、不会误伤"的项。
_GLOBAL_ARG_ALIASES = {
    "multiselect": "multiple",
    "multiselects": "multiple",
    "multiplechoice": "multiple",
    "choices": "options",
    "optionlist": "options",
}

# 模型常把「数组型必填参数」拆成单个对象发过来，客户端拿 required 一比就报
# Invalid arguments（缺 key）。这里按工具名给出「单数别名 → 复数真名」。
_SINGLETON_REQUIRED_ALIASES = {
    "edit": {"edit": "edits", "change": "edits", "changes": "edits",
             "replacement": "edits", "replacements": "edits"},
    "subagent": {"subagent": "prompt", "agent": "prompt", "task": "prompt",
                 "query": "prompt", "message": "prompt", "input": "prompt"},
}


def _edit_edits_from_flat(obj: dict):
    """edit 工具的语义级兜底。

    模型实测（2026-12-14）会发 Codex 风格的扁平参数：
        {"path": "...", "old_string": "...", "new_string": "..."}
    客户端 schema 要的是：
        {"path": "...", "edits": [{"oldText": "...", "newText": "..."}]}
    能拼出来就返回 [ {edit dict} ]，否则 None。
    """
    consumed = []

    def _grab(cands):
        for k in cands:
            if obj.get(k) is not None:
                consumed.append(k)
                return obj[k]
        return None

    old = _grab(("old_string", "oldText", "old_text", "search", "find", "old"))
    new = _grab(("new_string", "newText", "new_text", "replace", "replacement", "new"))
    if old is None or new is None:
        return None
    # 关键：消费掉的扁平键要从参数里删掉。客户端 schema 若是严格模式，
    # 多余的 old_string 会触发 "unrecognized key" —— 等于把「缺 edits」
    # 换成另一种 Invalid arguments，白修一场。
    for k in consumed:
        obj.pop(k, None)
    return [{"oldText": old, "newText": new}]


def _singleton_alias(cname: str, missing: list, obj: dict):
    """缺的必填字段能否从「单数别名 / 同义键」里搬出来？

    返回 (目标字段名, 值)；找不到返回 None。
    """
    table = dict(_SINGLETON_REQUIRED_ALIASES.get(str(cname or "").lower()) or {})
    for k in (missing or []):
        want = str(k)
        # 1) 显式表：edit→edits、task/query→prompt
        for alt, real in table.items():
            if real == want and alt in obj:
                val = obj[alt]
                # 消费即删除：别名键留在参数里会被严格 schema 当多余键报错
                obj.pop(alt, None)
                return want, val
        # 2) 通用：去掉复数 s 找单数（questions→question）
        if want.endswith("s") and want[:-1] in obj:
            v = obj.pop(want[:-1])
            return want, v
        # 3) 通用：加 s 找复数
        if want + "s" in obj:
            v = obj.pop(want + "s")
            return want, v
    return None


def fix_args(args, client_tool: str, arg_maps: dict):
    """把模型给的参数键改回客户端认识的键（递归）。

    只改键名不动值；映射不到的键原样保留（客户端可能容忍额外字段）。

    必须递归：question 这类工具的参数是嵌套的
        {"questions":[{"multiSelect":false, ...}]}
    客户端要的是 questions[0].multiple，只在顶层改键根本碰不到它。
    """
    if not arg_maps:
        return args
    index = arg_maps.get(str(client_tool or "").lower()) or {}

    def walk(v):
        if isinstance(v, dict):
            out = {}
            for k, val in v.items():
                nk = _norm_key(k)
                real = index.get(nk) if index else None
                if not real:
                    real = _GLOBAL_ARG_ALIASES.get(nk)
                out[real or k] = walk(val)
            return out
        if isinstance(v, list):
            return [walk(x) for x in v]
        return v

    return walk(args) if isinstance(args, dict) else args


def collect_tool_names(body: dict) -> list:
    """从 OpenAI tools 推导 TRAE 侧的工具清单。

    映射完全自动（见 trae_tools.build_tool_pairs）：
      · 与 TRAE 内置工具同名的自动匹配（read → Read）
      · 语义不同但等价的查 data/tool_aliases.json（bash → Shell）
      · 客户端专用工具（skill）原名透传
      · 都匹配不到的当作 MCP/自定义工具
    只转客户端实际提供的工具，不额外补任何工具名 ——
    补了模型就会调用客户端没有的工具，最后只能丢弃，白跑一轮。
    """
    try:
        import trae_tools as TT
        pairs = TT.build_tool_pairs(body)
        up = pairs.get("up") or {}
        names = list(dict.fromkeys(up.values()))
    except Exception:
        names = []
        for t in body.get("tools") or []:
            if isinstance(t, dict):
                fn = t.get("function") or t
                nm = str(fn.get("name") or "").strip()
                if nm and nm not in names:
                    names.append(nm)
    # finish 是 TRAE agent 协议的收尾信号，不属于客户端工具，必须保留。
    if "finish" not in names:
        names.append("finish")
    return names


def mcp_tools_of(body: dict) -> list:
    """从 OpenCode 的 tools 里找出 MCP 类工具（匹配不到 TRAE 内置的）。

    判断完全由 trae_tools 自动完成，不再靠硬编码的别名表。
    """
    try:
        import trae_tools as TT
        return list((TT.build_tool_pairs(body) or {}).get("mcp") or [])
    except Exception:
        return []


def build_mcp_tool_list(mcp_tools: list, server: str = "opencode") -> list:
    """把 OpenCode 的 MCP 工具转成 TRAE 的 mcp_tool_list 结构。

    仅靠文字提示不够：模型会先看 available_tool_list / mcp_tool_list，
    发现里面没有这个工具就直接回「会话里没有该工具」。
    必须真正注册进 mcp_tool_list，它才会当作可调用工具。

    结构（来自真实抓包）：
      [{"server_name": "...", "defer_loading_server_name": "...",
        "tools": [{"name": "...", "full_label": "...",
                   "description": "...", "input_schema": "<JSON 字符串>"}]}]
    """
    if not mcp_tools:
        return []
    tools = []
    for t in mcp_tools:
        nm = str(t.get("name") or "").strip()
        if not nm:
            continue
        schema = t.get("parameters") or {"type": "object", "properties": {}}
        tools.append({
            "name": nm,
            "full_label": "%s_%s" % (server, nm),
            "description": str(t.get("description") or "")[:900],
            "input_schema": json.dumps(schema, ensure_ascii=False,
                                       separators=(",", ":")),
        })
    if not tools:
        return []
    return [{
        "server_name": server,
        "defer_loading_server_name": server,
        "tools": tools,
    }]


def build_name_map(body: dict) -> dict:
    """下行回译表：归一化 TRAE 名 → 客户端名。由 trae_tools 自动推导。"""
    try:
        import trae_tools as TT
        return dict((TT.build_tool_pairs(body) or {}).get("down") or {})
    except Exception:
        m = {}
        for t in body.get("tools") or []:
            if isinstance(t, dict):
                fn = t.get("function") or t
                nm = str(fn.get("name") or "").strip()
                if nm:
                    m[nm.lower()] = nm
        return m


# ------------------------------------------------------------------ 流式
class AgentStream:
    """把 TRAE agent 的 SSE 事件翻译成 OpenAI chat.completion.chunk。

    tool_call 的 arguments 每次都是完整 JSON 快照（不是累积），
    所以只在值变化时下发增量，客户端按 SSE 语义拼接也能得到正确结果。
    """

    def __init__(self, account: str, model: str = "",
                 name_map: dict | None = None, effort: str = "",
                 arg_maps: dict | None = None, conversation_id: str = "",
                 history_ids: list | None = None,
                 request_body: dict | None = None,
                 session_id: str = "",
                 parallel_tools: bool = True):
        self.account = account
        # 「trae-auto」是我们自己造的虚拟模型 id（/v1/models 用来表示"服务端自选"）。
        # 上游没有这个 config_name：AgentClient 把它原样塞进 config_name，
        # 上游回 "config item is empty for config opt ... ConfigName:trae-auto"。
        # 简单通道（upstream_chat）是靠 `if model != DEFAULT_MODEL` 跳过 model 字段
        # 来兼容的，但 agent 通道没有这层判断 —— 所以 2026-12-15 实测三个账号
        # 请求 trae-auto 全部失败，而 /v1/models 又确实把它列在第一位。
        # 这里统一折算成真实可用的默认模型；对客户端仍回显它请求的 trae-auto，
        # 不影响 model 字段语义与用量统计。
        _m = (model or "").strip()
        if _m.lower() in ("", "trae-auto", "auto"):
            _m = "deepseek-v4.1-flash"
        self.model = _m
        self.effort = effort or ""
        # 参数名映射：TRAE 给的键 → 客户端要的键
        self.arg_maps = dict(arg_maps or {})
        # 客户端工具的参数 schema（用于发出前校验必填字段）
        self.schemas: dict = {}
        try:
            for t in (request_body or {}).get("tools") or []:
                fn = (t or {}).get("function") or (t or {})
                nm2 = str(fn.get("name") or "").strip().lower()
                if not nm2:
                    continue
                params = fn.get("parameters") or {}
                self.schemas[nm2] = {
                    "required": [str(x) for x in (params.get("required") or [])],
                    "props": params.get("properties") or {},
                }
        except Exception:
            self.schemas = {}
        # 参数缺必填字段的工具调用（供监控告警）
        self.bad_args: list = []
        # 原始请求体：下行翻译时用它重新推导工具映射（自动，不靠硬编码）
        self._body_for_pairs = dict(request_body or {})
        self._pairs = None
        # session_id 必须整条会话固定（原生客户端就是这样）：
        # 每轮换一个的话，上游前缀缓存永远对不上，cache_hit 恒 0、首字全靠冷启动。
        self.session_id = session_id or ""
        # parallel_tool_calls=false 时只保留第一个工具调用
        self.parallel_tools = bool(parallel_tools)
        # 会话复用：同一 OpenCode 会话固定用同一个 conversation_id，
        # 上游才能延续上下文（否则每次都是全新会话，模型完全不记事）。
        self.conversation_id = conversation_id or ""
        # 服务端返回的历史 id 累积（下一轮放进 history_id_list 才能续上下文）
        #
        # 原生客户端只声明 server_history_cache_limit/history_message_limit=1000。
        # 实测固定 session_id 才是 4000105 的根因；历史 id 累积到 50 条
        # 并且每轮换 session_id 时全部正常。所以这里按原生声明保留最多 1000 条，
        # 不再自造 20/47 的截断。
        hids = list(history_ids or [])
        if len(hids) > HISTORY_IDS_MAX:
            hids = hids[-HISTORY_IDS_MAX:]
        # 是否下发上游历史 id：
        #   auto  → 有就发（键已按 账号+模型 隔离，不存在串线）
        #   1 / 0 → 强制发 / 强制不发
        # 兜底：如果上游仍返回空流，流式路径会自动去掉历史重试一次。
        send = SEND_HISTORY in ("1", "true", "on", "yes")
        if SEND_HISTORY in ("auto", ""):
            send = bool(hids)
        self.history_ids: list = hids if send else []
        # 这一轮的账单 session_id（查真实用量/缓存命中用）
        self.usage_session_id = ""
        self.calls: dict[str, dict] = {}
        self.order: list[str] = []
        self.streamers: dict[str, "ArgStreamer"] = {}
        self.text_parts: list[str] = []
        self.reasoning_parts: list[str] = []
        self.usage: dict = {}
        # TRAE 工具名 → 客户端工具名；没有映射就原样
        self.name_map: dict = dict(name_map or {})
        # 客户端这一轮到底注册了哪些工具（小写）。
        # 标准名也纳入：TRAE 返回 Read/Glob 时要能翻成 read/glob。
        self.known: set = set(v.lower() for v in self.name_map.values())
        # 本轮是否以 TRAE 的 finish 工具结束
        self.finished = False
        # 被丢掉的外部工具调用（如 browser_navigate），只记日志用
        self.dropped: list = []
        # 下行需要告诉用户的「适配说明」（如上游调了客户端没有的工具）
        self._notes: list = []
        # 上游结束原因（stop / length / tool_calls），用于 finish_reason 透传
        self.upstream_finish: str = ""
        # 上游排队位置（request_wait_in_queue）。0 表示没排队。
        self.queue_position = 0
        self._last_qpos = None
        # 上游这一轮的 task_id / agent_run_id（commit 工具结果时必须原样回传）
        self.task_id = ""
        self.run_id = ""
        # 被中转截下、由中转自己 commit 的工具调用（图片 Read 见 take_held）
        self.hold_images = False
        self.held: list = []
        # 已经下发给客户端的工具调用：一次请求里可能跑多轮（图片 commit 后续跑），
        # 每轮末尾都会 _emit_tools —— 没有这个集合就会把同一次调用重复下发，
        # 客户端把两段参数拼起来就变成 "{\"a\":1}{\"a\":1}"，报「参数不是合法 JSON」。
        self._emitted: set = set()
        # thought / reasoning_content 哪个是正文，首次出现内容时定调。
        # None = 还没定；"thought" / "reasoning"（见 run() 里的判定）。
        self._content_field = None

    def client_name(self, trae_name: str) -> str:
        """下行：TRAE 工具名 → OpenCode 认识的名字（自动推导，无硬编码表）。"""
        nm = str(trae_name or "").strip()
        if not nm:
            return ""
        if nm.lower() == "finish":
            self.finished = True
            return ""
        try:
            import trae_tools as TT
            pairs = getattr(self, "_pairs", None)
            if pairs is None:
                pairs = TT.build_tool_pairs(self._body_for_pairs or {})
                self._pairs = pairs
            got = TT.resolve_down(nm, pairs, self.known)
            if got:
                return got
            self.dropped.append(nm)
            return ""
        except Exception:
            pass
        mapped = self.name_map.get(nm.lower())
        if mapped:
            return mapped
        if self.known:
            self.dropped.append(nm)
            return ""
        return nm

    def _call_index(self, tid: str) -> int:
        if tid not in self.order:
            self.order.append(tid)
        return self.order.index(tid)

    def run(self, task: str, tools: list, extra_kw: dict | None = None,
            mcp_tools: list | None = None, resume: dict | None = None):
        """逐条 yield (kind, payload)。

        kind:
          text      -> 正文增量
          reasoning -> 思考增量
          tool      -> (index, id, name, args_delta)
          usage     -> usage dict
          error     -> 错误 dict

        resume：工具结果回传。给了就**不新建任务**，而是把结果 commit 到
        上游那一次 agent run 上，继续读这条续跑的流（原生客户端就是这么做的）。
        """
        client = AC.AgentClient(self.account, self.model, effort=self.effort)
        # ── 总时长硬顶（墙钟）────────────────────────────────
        # httpx 的 read 超时是**分块级**的：上游只要每隔不到 120 秒吐一个
        # 不带换行的碎片，iter_sse 就既不 yield 也不报错，整条流能挂到天荒地老。
        # 实测 2026-12-14 一条请求挂了 16893s（4h41m）才以 read timeout 收场。
        # 这里加一层与 socket 无关的墙钟上限：从本轮开始计时，每处理一个事件
        # 检查一次，超了主动断开并报错，让客户端重试，而不是把会话吊死。
        # 设 TRAE_TURN_MAX_SECONDS=0 关闭。默认 900 秒（15 分钟）。
        try:
            _turn_cap = float(os.environ.get("TRAE_TURN_MAX_SECONDS",
                                           "900") or 0)
        except Exception:
            _turn_cap = 900.0
        _turn_t0 = time.time()
        kw = dict(extra_kw or {})
        if resume:
            try:
                _st, src = client.commit_stream(
                    resume.get("run_id") or "", resume.get("task_id") or "",
                    resume.get("conversation_id") or "",
                    resume.get("results") or [])
                src = AC.iter_sse(src)
            except Exception as exc:
                yield "error", {"message": "commit 工具结果失败：%s" % str(exc)[:200]}
                return
        else:
            _st, src = None, None
            if self.session_id:
                # 整条会话固定，和原生客户端一致（缓存命中的前提）
                kw["session_id"] = self.session_id
            if self.conversation_id:
                kw["conversation_id"] = self.conversation_id
                # 上一次服务端回过哪些历史 id，这次带上才知道"接着聊"
                if self.history_ids:
                    kw["history_ids"] = list(self.history_ids)
            if mcp_tools:
                kw["mcp_tools"] = mcp_tools
            # 登记本轮原始消息：trae_agent_client 要用它把
            # render_context.variables（工作区/时间/平台/项目名）对齐到真实环境。
            try:
                AC.set_turn((self._body_for_pairs or {}).get("messages") or [],
                            getattr(self, "_conv_name", "") or
                            (self.conversation_id or "opencode")[:24],
                            getattr(self, "_started_at", None))
            except Exception:
                pass
            try:
                src = client.stream(task, tools=tools, **kw)
            except Exception as exc:
                yield "error", {"message": str(exc)[:300]}
                return
        try:
            for ev, d in src:
                if _turn_cap > 0 and (time.time() - _turn_t0) > _turn_cap:
                    log("[%s] 本轮超过总时长上限 %.0fs → 主动断开上游" %
                        (self.account, time.time() - _turn_t0))
                    yield "error", {
                        "message": ("上游本轮挂死，已主动断开（用时 %.0fs，"
                                    "上限 %.0fs）。请直接重试。" %
                                    (time.time() - _turn_t0, _turn_cap)),
                        "type": "upstream_timeout"}
                    return
                if ev == "task_created":
                    # commit 工具结果要原样回传这两个 id
                    self.task_id = str(d.get("task_id") or self.task_id)
                    self.run_id = str(d.get("agent_run_id") or self.run_id)
                elif ev == "thought":
                    # ── thought / reasoning_content 的语义判定 ──
                    # 实测（逐事件抓包）上游是这样发的：
                    #
                    #   第一阶段（思考）：thought=''  reasoning_content='The user asks...'
                    #   第二阶段（正文）：thought='二分查找是...'  reasoning_content=''
                    #
                    # 也就是两个字段**按阶段分工**，不是"哪个字段存在就代表什么"：
                    #   · reasoning_content 有值 -> 思考
                    #   · thought 有值           -> 正文
                    #
                    # 旧逻辑用"有 reasoning_content 字段 => thought 是正文"来判，
                    # 遇到只有 reasoning_content 有内容的流，正文就全空，
                    # 客户端只看到空白（fr=3、txt=0）。
                    # 反过来把规则改死成"reasoning_content 一定是正文"，
                    # 又会把真正的思考混进正文。
                    #
                    # 正确做法：每个事件独立判断，两个字段各自归位。
                    rc = str(d.get("reasoning_content")
                             or d.get("reasoningContent") or "")
                    th = str(d.get("thought") or "")
                    if rc:
                        self.reasoning_parts.append(rc)
                        yield "reasoning", rc
                    if th:
                        self.text_parts.append(th)
                        yield "text", th
                elif ev == "tool_call":
                    tid = str(d.get("toolcall_id") or "")
                    name = str(d.get("tool_name") or "")
                    args = d.get("arguments")
                    if not tid:
                        continue
                    # ── 参数是「按字段增量」流式下发的，必须缓冲 ──
                    # 实测上游把同一个 key 的值切成多片：
                    #   {"pattern":"c:\\Use"}
                    #   {"pattern":"rs\\Administrator\\.trae-cn\\memory"}
                    # 每片单独看都是"合法 JSON"，但值是断的。
                    # 旧逻辑把每片当完整参数下发，客户端就拿到
                    #   Glob  path="D"        ← 少了盘符后半截
                    #   Grep  path=".md"      ← 只剩后缀
                    # 于是满屏 "Search path does not exist"。
                    # 正确做法：按字段累加，流结束时再一次性给出完整 JSON。
                    idx = self._call_index(tid)
                    slot = self.calls.setdefault(
                        tid, {"name": "", "acc": {}, "index": idx})
                    if not isinstance(args, dict):
                        try:
                            args = json.loads(args or "{}")
                        except Exception:
                            args = {}
                    if not isinstance(args, dict):
                        continue
                    acc = slot.setdefault("acc", {})
                    for k, v in args.items():
                        acc[k] = _merge_arg(acc[k], v) if k in acc else v
                    if name and name != "run_mcp":
                        slot["name"] = name
                    elif name == "run_mcp":
                        slot["outer"] = True
                elif ev in ("history",):
                    # 服务端每完成一步就回一条 history，带 history_id。
                    # 真实客户端会把这些 id 累积起来，下次请求放进
                    # history_id_list，服务端才认这是同一个会话的延续。
                    try:
                        hd = d.get("history_data") or {}
                        hid = str(hd.get("history_id") or "")
                        if hid:
                            if hid not in self.history_ids:
                                self.history_ids.append(hid)
                            # 按原生客户端声明的上限保留（1000）。
                            # 实测 4000105 与历史条数无关，根因是固定 session_id。
                            if len(self.history_ids) > HISTORY_IDS_MAX:
                                self.history_ids = \
                                    self.history_ids[-HISTORY_IDS_MAX:]
                            cid = str(hd.get("conversation_id") or "")
                            if cid:
                                self.conversation_id = cid
                        # 这一轮的「账单 session_id」：查真实用量（含缓存）要用它。
                        # 注意不是 user_input.id，那个查出来是全 0。
                        usid = str(hd.get("session_id") or "")
                        if usid:
                            self.usage_session_id = usid
                    except Exception:
                        pass
                elif ev == "token_usage":
                    u = d if isinstance(d, dict) else {}
                    if u:
                        self.usage = u
                        yield "usage", u
                elif ev == "request_wait_in_queue":
                    # 上游排队（免费模型 / 高并发时常见）。
                    # 之前完全没处理这个事件：上游一直发 request_wait_in_queue，
                    # 位置不动，最后收到 turn_completion 就 return，
                    # 客户端只看到 2 帧空白 —— 用户以为中转挂了。
                    # 现在把队列位置报给客户端，并记进日志。
                    try:
                        qpos = int(d.get("position") or 0)
                    except (TypeError, ValueError):
                        qpos = 0
                    self.queue_position = qpos
                    if qpos and qpos != getattr(self, "_last_qpos", None):
                        self._last_qpos = qpos
                        log("[%s] 上游排队 第 %d 位 model=%s"
                            % (self.account, qpos, self.model))
                    yield "queue", {"position": qpos,
                                    "message": str(d.get("message") or "")[:200]}
                elif ev == "error":
                    yield "error", d
                    return
                elif ev in ("turn_completion", "done"):
                    # 上游自己声明的结束原因（长度截断时是 length）
                    try:
                        self.upstream_finish = str(d.get("finish_reason") or "")
                    except Exception:
                        pass
                    break
        except Exception as exc:
            yield "error", {"message": str(exc)[:300]}
            return
        # 流结束：把缓冲的工具调用一次性给出完整 JSON。
        # 不能边收边发 —— 上游参数是「按字段增量」的，单片不是合法完整参数。
        yield from self._emit_tools()
        # 适配说明放最后：告诉用户「上游要了什么、客户端没有、已跳过」，
        # 免得出现「模型突然自己停下」这种看不懂的情况。
        if self._notes:
            note = chr(10).join(self._notes)
            self.text_parts.append(note)
            yield "text", note

    _IMG_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")
    _READ_NAMES = ("read", "viewfiles", "readfile", "read_file")

    def _image_target(self, slot: dict) -> str:
        """这个工具调用是不是「读一张本地图片」？是就返回路径。"""
        nm = str(slot.get("name") or "").strip().lower()
        if nm not in self._READ_NAMES:
            return ""
        acc = slot.get("acc")
        if not isinstance(acc, dict):
            return ""
        p = ""
        for k in ("file_path", "path", "uri", "file", "abs_path",
                  "target_file", "filePath"):
            v = acc.get(k)
            if isinstance(v, str) and v.strip():
                p = v.strip().strip('"').strip("'")
                break
        if not p or not p.lower().endswith(self._IMG_EXT):
            return ""
        try:
            return p if os.path.isfile(p) else ""
        except Exception:
            return ""

    def _emit_tools(self):
        """把缓冲的工具调用一次性下发（图片 Read 可以由中转截下自己 commit）。"""
        emitted = 0
        for tid in self.order:
            if tid in self._emitted:
                continue
            slot = self.calls.get(tid) or {}
            fin = self._finalize(slot)
            if not fin:
                continue
            if not self.parallel_tools and emitted >= 1:
                # 客户端声明不支持并行工具：多余调用丢弃，
                # 同时从 self.calls 移除，否则 final_tool_calls 会再补一遍。
                self.calls.pop(tid, None)
                self._emitted.add(tid)
                continue
            cname, arg_json = fin
            if not cname:
                # 上游点名了客户端没有的工具（Task/Exec/Schedule…）。
                # 静默丢掉会让这一轮「什么都没发生、模型自己停了」，用户完全
                # 看不懂。这里给客户端一句能看懂的话，同时把可用工具告诉它 ——
                # 协调者的职责是把两边的话都翻译成人能听懂的。
                self.dropped.append(str(slot.get("name") or "?"))
                self._notes.append(
                    "（上游请求了当前客户端不存在的工具 %s，已跳过；"
                    "可用工具：%s）" % (
                        slot.get("name") or "?",
                        ", ".join(sorted(self.known)[:12]) or "-"))
                self.calls.pop(tid, None)
                self._emitted.add(tid)
                continue
            if self.hold_images:
                p = self._image_target(slot)
                if p:
                    # 原生客户端也是自己读图、自己上传、自己 commit：
                    # 这次调用不给客户端，交给中转按 ImageX 链路回传。
                    self.held.append({"id": tid,
                                      "name": str(slot.get("name") or ""),
                                      "cname": cname, "args": arg_json,
                                      "index": slot.get("index", 0),
                                      "path": p})
                    self.calls.pop(tid, None)
                    self._emitted.add(tid)
                    continue
            emitted += 1
            self._emitted.add(tid)
            yield "tool", (slot.get("index", 0), tid, cname, arg_json)

    def take_held(self) -> list:
        """取走被截下的图片 Read（含完整参数，失败可原样下发给客户端）。"""
        got, self.held = self.held, []
        return got


    def _finalize(self, slot: dict):
        """把缓冲的字段增量拼成最终 (客户端工具名, 完整参数 JSON)。"""
        if not isinstance(slot, dict):
            return None
        acc = dict(slot.get("acc") or {})
        name = str(slot.get("name") or "")
        if slot.get("outer"):
            # run_mcp 外壳：真实工具名和参数都在字段里
            inner = str(acc.get("tool_name") or "").strip()
            raw = acc.get("args")
            if isinstance(raw, str):
                try:
                    inner_obj = json.loads(raw)
                except Exception:
                    inner_obj = {}
            elif isinstance(raw, dict):
                inner_obj = raw
            else:
                inner_obj = {}
            if not inner:
                return None
            name = inner
            acc = inner_obj
        if not name:
            return None
        cname = self.client_name(name)
        if not cname:
            return None
        obj = fix_args(acc, cname, self.arg_maps)
        obj = self._repair_args(cname, obj)
        return cname, json.dumps(obj, ensure_ascii=False)

    def _repair_args(self, cname: str, obj):
        """按客户端 schema 补齐/校验必填参数。

        客户端收到缺字段的参数会直接报
            Invalid arguments for tool "x": - a: Missing key
        并终止这一轮。与其等它报错，不如这里先处理：

        · 必填字段缺失但值能从别的键找到（别名）→ 补上
        · 布尔/数组字段类型不对 → 纠正成 schema 要求的类型
        · 实在补不出来 → 记进 bad_args，供监控告警
        """
        try:
            sch = self.schemas.get(str(cname or "").lower()) or {}
            required = sch.get("required") or []
            props = sch.get("props") or {}
            if not isinstance(obj, dict):
                return obj
            # 类型纠正（值类型和 schema 不符时，客户端也会报错）
            for k, v in list(obj.items()):
                spec = props.get(k)
                if not isinstance(spec, dict):
                    continue
                t = str(spec.get("type") or "")
                if t == "boolean" and not isinstance(v, bool):
                    if isinstance(v, str) and v.strip().lower() in (
                            "true", "false"):
                        obj[k] = v.strip().lower() == "true"
                elif t == "array" and not isinstance(v, list):
                    obj[k] = [v] if v not in (None, "") else []
                elif t == "string" and not isinstance(v, str):
                    if isinstance(v, (int, float, bool)):
                        obj[k] = str(v)
            missing = [k for k in required if k not in obj]
            # 缺的字段如果能从别名搬出来，就地补上 —— 补成功就不算异常，
            # 省掉一次「客户端报错 → 重试 → 白烧一轮上下文」。
            while missing:
                got = _singleton_alias(cname, missing, obj)
                if not got and str(cname).lower() == "edit" and "edits" in missing:
                    _ed = _edit_edits_from_flat(obj)
                    if _ed is not None:
                        got = ("edits", _ed)
                if not got:
                    break
                key, val = got
                obj[key] = val if isinstance(val, list) else [val]                     if (self.schemas.get(str(cname or "").lower()) or {})                         .get("props", {}).get(key, {}).get("type") == "array"                     else val
                log("工具参数补齐 tool=%s 由别名补出 %s" % (cname, key))
                missing = [k for k in required if k not in obj]
            if missing:
                self.bad_args.append({"tool": cname, "missing": missing})
                log("工具参数缺必填字段 tool=%s missing=%s 现有键=%s（已按原样下发，"
                    "客户端可能报 Invalid arguments）"
                    % (cname, missing, sorted(obj.keys())))
            return obj
        except Exception:
            return obj

    def tool_closers(self) -> list:
        """turn 结束时补 JSON 收尾字符。

        现在参数是缓冲后一次性下发完整 JSON，不再有半截参数，
        所以这里不需要补任何收尾字符。
        """
        return []

    def tool_events(self) -> list:
        """turn 结束后一次性生成 tool_calls 的完整 delta。"""
        out = []
        for i, tid in enumerate(self.order):
            slot = self.calls.get(tid) or {}
            fin = self._finalize(slot)
            if not fin:
                continue
            cname, arg_json = fin
            out.append({
                "index": i, "id": tid, "type": "function",
                "function": {"name": cname, "arguments": arg_json},
            })
        return out

    def final_tool_calls(self) -> list:
        """非流式汇总：用与流式完全相同的逻辑（缓冲 + 改键名）。"""
        out = []
        for tid in self.order:
            slot = self.calls.get(tid) or {}
            fin = self._finalize(slot)
            if not fin:
                continue
            cname, arg_json = fin
            out.append({
                "id": tid,
                "type": "function",
                "function": {"name": cname, "arguments": arg_json},
            })
        return out

    def text(self) -> str:
        return "".join(self.text_parts)

    def reasoning(self) -> str:
        return "".join(self.reasoning_parts)


# ------------------------------------------------------------------ 兼容旧接口
def extract_tool_calls(text: str):
    """旧文本解析保留，用于 /api/ide/v1/chat 兜底。"""
    import trae_relay as R
    return R.extract_tool_calls(text)


if __name__ == "__main__":
    acc = sys.argv[1] if len(sys.argv) > 1 else "<acct>"
    task = sys.argv[2] if len(sys.argv) > 2 else "列出桌面文件"
    s = AgentStream(acc)
    for kind, payload in s.run(task, AC.DEFAULT_TOOLS):
        if kind == "text":
            sys.stdout.write(payload)
        elif kind == "reasoning":
            sys.stderr.write(payload)
        elif kind == "tool":
            print("\n[tool]", payload)
        elif kind == "error":
            print("\n[error]", payload)
    print("\n最终 tool_calls:", json.dumps(s.final_tool_calls(),
                                          ensure_ascii=False)[:300])
