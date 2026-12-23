# -*- coding: utf-8 -*-
"""TRAE agent 客户端：加密请求 + 解析原生 tool_call。

协议见 _docs/trae_agent_protocol.md。
加密见 trae_agent_crypto.py。

用法：
    from trae_agent_client import AgentClient
    c = AgentClient('<acct>')
    for ev in c.stream("列出桌面文件"):
        print(ev)
"""
from __future__ import annotations

import json
import os
import pathlib
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(HERE))

import trae_api as API                      # noqa: E402
import trae_agent_crypto as CR              # noqa: E402
import trae_agent_template as TPL          # noqa: E402

BASE = "https://api5-normal.mchost.guru"
CHAT_PATH = "/api/agent/v3/create_agent_task"
SYNC_PATH = "/api/agent/v3/sync_history_state"
COMMIT_PATH = "/api/agent/v3/commit_toolcall_result"
APP_ID = "6eefa01c-1036-4c7e-9ca5-d891f63bfcd8"
IDE_VERSION = "3.4.30"
VERSION_CODE = "20261124"

# 官方 SOLO agent 支持的工具（112 个里的常用子集）
DEFAULT_TOOLS = [
    "Shell", "Read", "Write", "Glob", "Grep", "LS", "Edit", "MultiEdit",
    "Exec", "RunCommand", "ApplyPatch", "SearchReplace", "DeleteFile",
    "TaskCreate", "TaskGet", "TaskList", "TaskUpdate", "TodoWrite",
    "WebFetch", "WebSearch", "ViewFiles", "GetDiagnostics",
    "AskUserQuestion", "NotifyUser", "ReplyUser", "CreateTask",
    "EnterPlanMode", "finish",
]

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

_host_cache: dict = {}
# 会话级时间戳缓存：让 prompt 前缀稳定，前缀缓存才能命中
_CONV_TIME: dict = {}

# ---- 本轮上下文（线程局部）：render_context 变量对齐用 ----
# 不塞进 build_body 签名，是为了不动 stream()/build_body() 的既有调用方。
_TURN = threading.local()


def set_turn(msgs=None, conv_name: str = "opencode", started_at=None):
    """由流式层在发起请求前登记「本轮真实消息」，供变量对齐使用。"""
    _TURN.msgs = list(msgs or [])
    _TURN.conv = conv_name or "opencode"
    _TURN.at = started_at


def _turn():
    return (getattr(_TURN, "msgs", None) or [],
            getattr(_TURN, "conv", "opencode"),
            getattr(_TURN, "at", None))



def _host_brand() -> str:
    """本机主板/整机厂商，对应客户端的 x-device-brand。"""
    if "brand" in _host_cache:
        return _host_cache["brand"]
    val = ""
    try:
        import subprocess
        out = subprocess.run(
            ["wmic", "baseboard", "get", "manufacturer"],
            capture_output=True, text=True, timeout=8,
            encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for line in (out.stdout or "").splitlines():
            s = line.strip()
            if s and s.lower() != "manufacturer":
                val = s
                break
    except Exception:
        val = ""
    if not val:
        val = "HUANANZHI"
    _host_cache["brand"] = val
    return val


def _host_cpu() -> str:
    """CPU 厂商，对应 x-device-cpu（客户端只发 'Intel'/'AMD' 这种粗粒度）。"""
    if "cpu" in _host_cache:
        return _host_cache["cpu"]
    val = ""
    try:
        import platform
        p = (platform.processor() or "") + " " + (platform.machine() or "")
        p = p.lower()
        if "amd" in p:
            val = "AMD"
        elif "intel" in p or "x86" in p or "x64" in p:
            val = "Intel"
    except Exception:
        val = ""
    if not val:
        val = "Intel"
    _host_cache["cpu"] = val
    return val


def _host_os() -> str:
    """系统版本串，对应 x-os-version（形如 'Windows 11 Pro'）。

    wmic 在中文系统上会输出 GBK，直接读会乱码；改用 platform + 注册表
    的英文产品名，保证各账号发出去的串一致且干净。
    """
    if "os" in _host_cache:
        return _host_cache["os"]
    val = ""
    try:
        import platform
        rel = platform.release() or "10"
        # 客户端发的是 "Windows 11 Pro" 这种：版本号 + 英文版本标识
        edition = ""
        try:
            import winreg
            with winreg.OpenKey(
                    winreg.HKEY_LOCAL_MACHINE,
                    r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as k:
                edition = str(winreg.QueryValueEx(k, "EditionID")[0] or "")
        except Exception:
            edition = ""
        # EditionID 形如 Professional / Core / Enterprise
        nice = {"professional": "Pro", "professionaln": "Pro N",
                "core": "Home", "corecountryspecific": "Home",
                "enterprise": "Enterprise", "education": "Education",
                "serverrdsh": "Enterprise"}.get(edition.lower(), "")
        val = ("Windows " + rel + ((" " + nice) if nice else "")).strip()
    except Exception:
        val = ""
    if not val:
        val = "Windows 11 Pro"
    _host_cache["os"] = val
    return val

_log_lock = threading.Lock()


def log(msg: str) -> None:
    try:
        import trae_logs as LG
        API.LOGS.mkdir(parents=True, exist_ok=True)
        line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
        with _log_lock:
            LG.append_line(API.LOGS, "relay", ".log", line)
    except Exception:
        pass

# ------------------------------------------------------------------ 长连接池
# TRAE 客户端和上游之间是 HTTP/2 长连接；用 urllib 每次新建连接
# 既慢又容易被上游按异常连接处理。这里对齐 WorkBuddy 的做法：
#   httpx.Client(http2=True) 全局单例 + keepalive 连接池
_H2_CLIENT = None
_H2_LOCK = threading.Lock()


def h2_client():
    """全局 HTTP/2 长连接客户端（惰性创建）。"""
    global _H2_CLIENT
    if _H2_CLIENT is not None:
        return _H2_CLIENT
    with _H2_LOCK:
        if _H2_CLIENT is not None:
            return _H2_CLIENT
        try:
            import httpx
            _H2_CLIENT = httpx.Client(
                http2=True,
                timeout=httpx.Timeout(600.0, connect=20.0),
                limits=httpx.Limits(max_connections=16,
                                    max_keepalive_connections=8,
                                    keepalive_expiry=300.0),
                trust_env=False,
                follow_redirects=False,
            )
            log("已启用 HTTP/2 长连接池")
        except Exception as exc:
            log("HTTP/2 不可用，回退 urllib：%r" % (exc,))
            _H2_CLIENT = False
    return _H2_CLIENT


def post_stream(url: str, body: bytes, headers: dict, timeout: float = 600.0):
    """POST 并流式读回。

    ## 为什么每次新建连接，而不用全局连接池

    实测（同账号并发 2 个请求）：

        共用全局 httpx.Client（HTTP/2 单连接） → 两个都被断
            RemoteProtocolError: Server disconnected（1~3 秒）
        每个请求独立 httpx.Client            → 两个都成功

    原因是多个并发请求挤在同一条 HTTP/2 连接上时，上游会把连接断掉。
    所以并发必须走**各自独立的连接**，不能复用。

    代价是每个请求多一次 TLS 握手（约 0.1~0.3 秒），换来的是并发稳定。
    中转启动时的预热已经把这部分成本前移了。

    返回 (status, iterator_of_bytes)。
    """
    import httpx

    # 读写超时分开设：
    #   · read 是最长静默时间。上游偶尔会挂住几分钟不吐任何事件
    #     （实测一次 430 秒、0 内容），用户只能干等。
    #     这里限制静默上限，超了就断开重试。
    #   · 排队时上游会持续发 request_wait_in_queue，属于有数据，
    #     不会误伤正常排队。
    read_to = float(os.environ.get("TRAE_UPSTREAM_READ_TIMEOUT", "120") or 120)
    cli = httpx.Client(
        http2=True, trust_env=False, follow_redirects=False,
        timeout=httpx.Timeout(connect=15.0, read=read_to,
                              write=60.0, pool=15.0))
    try:
        req = cli.build_request("POST", url, content=body, headers=headers)
        resp = cli.send(req, stream=True)
    except Exception:
        try:
            cli.close()
        except Exception:
            pass
        raise
    if resp.status_code >= 400:
        raw = resp.read()
        resp.close()
        cli.close()
        raise RuntimeError("HTTP %s: %s"
                           % (resp.status_code,
                              raw[:300].decode("utf-8", "replace")))

    def gen():
        """读完/中途断开都要把连接和 client 一起关掉。"""
        try:
            for chunk in resp.iter_bytes():
                yield chunk
        finally:
            try:
                resp.close()
            except Exception:
                pass
            try:
                cli.close()
            except Exception:
                pass

    return resp.status_code, gen()


def iter_sse(it):
    """把上游 SSE 字节流翻译成 (event, data)。

    create_agent_task 和 commit_toolcall_result 都是同一种 SSE，
    解析逻辑只留这一份。
    """
    buf = b""
    event = ""
    try:
        for chunk in it:
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    event = ""
                    continue
                if line.startswith("event:"):
                    event = line[6:].strip()
                    continue
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                try:
                    obj = json.loads(payload)
                except Exception:
                    obj = {"raw": payload}
                yield event or "message", obj
    finally:
        try:
            if hasattr(it, "close"):
                it.close()
        except Exception:
            pass


def _sid_like() -> str:
    """生成与客户端同形态的 session_id（毫秒时间前缀 + 随机）。"""
    return "%014x" % int(time.time() * 1000) + secrets.token_hex(5)


def _build_vars(sid: str, task: str, conv_name: str = "opencode") -> dict:
    # 这些值会进入 prompt 前缀。若每次请求都带当前时间，
    # 前缀就永远不同 → 缓存永远命中不了。所以按会话固定到「首次建会话」那一刻。
    _t = _CONV_TIME.get(conv_name)
    if not _t:
        _t = time.time()
        _CONV_TIME[conv_name] = _t
    now = time.strftime("%Y%m%d %H:%M:%S", time.localtime(_t))
    return {
        "agent_type": "solo_agent",
        "approvals_reviewer": "user",
        "assistant_onboarding_first_user_input": False,
        "assistant_onboarding_messages": "",
        "available_terminals": "",
        "available_terminals_count": 0,
        "badge_clickable": True,
        "chat_memory_folder": "c:\\Users\\Administrator\\.trae-cn\\memory",
        "conversation_name": conv_name,
        "current_time": now + ", Thursday, UTC+8",
        "date": time.strftime("%Y-%m-%d", time.localtime(_t)),
        "disable_prompt_selected_code": False,
        "empty_todo_list": True,
        "enable_dynamic_ui": True,
        "enable_dynamic_ui_with_user_preference": True,
        "enable_todo_list": True,
        "environment_context": "",
        "external_memory_context": json.dumps({
            # requestId 必须用固定的会话 id：它每次变化会让服务端
            # 视为不同的 prompt 前缀，**前缀缓存永远命中不了**
            # （表现为 cache_read_input_tokens 恒为 0）。
            "schemaVersion": 1, "requestId": conv_name, "settingsRevision": 0,
            "enabled": False, "status": "disabled", "text": ""},
            separators=(",", ":")),
        "finish_tool_name": "finish",
        "global_rule": "",
        "has_terminal_info": True,
        "home_dir": "C:\\Users\\Administrator",
        "input": task,
        "is_solo_mode": True,
        "os": "windows",
        "platform": "win32",
        "workspace_folder": "",
        "workspace_folders": "",
    }


def effort_to_upstream(effort: str) -> str:
    """OpenCode/Cherry 的档位名 → TRAE 上游认的档位名。

    TRAE 上游只有三档：light / high / extra_high，**没有"关闭思考"这一档**。
    这一点很关键：`none`（用户想关掉思考）如果映射成空串＝不传该字段＝
    上游走默认 high，实测反而思考最长（261 字符 vs high 的 113）。
    所以 none/minimal 只能映射到最浅的 light —— 这是「最接近关闭」的一档，
    不是真的关掉。想要真关掉，只能在客户端别选"思考"或用非推理模型。
    """
    e = str(effort or "").strip().lower()
    return {"none": "light", "off": "light", "minimal": "light", "min": "light",
            "low": "light", "light": "light",
            "medium": "high",
            "high": "high",
            "xhigh": "extra_high", "extra_high": "extra_high",
            "extra-high": "extra_high", "x-high": "extra_high",
            "max": "extra_high"}.get(e, "")


class AgentClient:
    def __init__(self, account: str, model: str = "deepseek-v4.1-flash",
                 effort: str = ""):
        self.account = account
        self.auth_headers = (API.load_auth(account).get("headers") or {})
        authz = (self.auth_headers.get("Authorization")
                 or self.auth_headers.get("authorization") or "")
        self.token = authz.split(" ", 1)[-1]
        reg = API.entry(account)
        self.uid = str(reg.get("user_id") or "")
        # 设备号优先用账号自己的快照头，其次 registry，最后设备身份文件
        self.device = str(
            self.auth_headers.get("x-device-id")
            or self.auth_headers.get("X-Device-Id")
            or reg.get("device_id")
            or "")
        self.model = model
        self.model_name = model if model.endswith("__dev") else model
        # 推理档位：OpenCode 传 low/medium/high/xhigh，上游认 light/high/extra_high
        self.effort = effort_to_upstream(effort) or ""

    # ------------------------------------------------------------ 请求头
    def headers(self, pin: str, at: str, sid: str) -> dict:
        """按账号拼请求头。

        设备指纹（x-device-cpu / x-os-version / x-machine-id / x-lscbd-aid …）
        每个账号都不一样，硬编码成常量会让上游把它当成异常设备直接拒掉
        （典型表现：另一个账号能聊，这个账号一直 4011）。

        所以这里先铺一层通用必需头，再把该账号**刷新凭据时抓到的真实头**
        原样叠上去；`x-request-pin` / `x-requested-at` 这类每次请求都要变的
        字段最后覆盖。
        """
        h = {
            "Authorization": "<REDACTED>" + self.token,
            "x-ide-token": self.token,
            "x-app-id": APP_ID,
            "x-app-version": IDE_VERSION,
            "x-app-version-code": VERSION_CODE,
            "x-ide-version": IDE_VERSION,
            "x-ide-version-code": VERSION_CODE,
            "x-ide-version-type": "stable",
            "package-type": "stable_cn",
            "x-user-region": "CN",
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "User-Agent": "TraeClient/TTNet",
            "app-version": IDE_VERSION,
        }
        # 该账号自己的设备指纹（刷新凭据时抓到的），键名大小写保持原样
        SKIP = {"authorization", "content-type", "accept", "cookie",
                "content-length", "host", "connection", "accept-encoding",
                "x-request-pin", "x-requested-at", "x-requested-at-ms",
                "x-trae-request-id", "x-request-id", "traceparent",
                "x-flow-traceparent", "x-tt-trace-id", "x-custom-trace-id",
                "referer"}
        for k, v in self.auth_headers.items():
            if str(k).lower() in SKIP or v in (None, ""):
                continue
            h[k] = v
        # 设备指纹：直接读客户端本地（aha/TinyStorage + 日志），
        # 毫秒级、每账号各取各的；不再靠 CDP 抓包（慢且常缺字段）。
        try:
            import trae_device as DEV
            dev_headers = DEV.headers_for(self.account)
        except Exception:
            dev_headers = {}
        for k, v in dev_headers.items():
            if v:
                h[k] = v
        if self.device:
            h["x-device-id"] = self.device
        # 剩下的必需头兜底（万一本地日志还没生成）
        low = {k.lower() for k in h}
        if "x-device-type" not in low:
            h["x-device-type"] = "windows"
        if "x-device-brand" not in low:
            h["x-device-brand"] = _host_brand()
        if "x-device-cpu" not in low:
            h["x-device-cpu"] = _host_cpu()
        if "x-os-version" not in low:
            h["x-os-version"] = _host_os()
        h["x-request-pin"] = pin
        h["x-requested-at"] = at
        h["x-requested-at-ms"] = str(int(time.time() * 1000))
        h["x-trae-request-id"] = "req_" + sid[:24]
        h["referer"] = "https://trae-api-cn.mchost.guru" + CHAT_PATH
        return h

    # ------------------------------------------------------------ 请求体
    def build_body(self, task: str, conversation_id: str = "",
                   session_id: str = "", history_ids: list | None = None,
                   tools: list | None = None,
                   mcp_tools: list | None = None,
                   global_rule: str = "",
                   attachments: list | None = None,
                   max_tokens: int = 0) -> tuple[dict, str]:
        """构造请求体。

        优先用抓包得到的完整模板（40 字段 / 112 工具 / 52 skill）。
        精简字段虽然能过校验，但上游会把缺字段的请求判成异常流量并限流（4011），
        所以必须用完整结构。

        global_rule：系统规则文本。TRAE 客户端把系统提示放在
        render_context.variables.global_rule，这是正规下发位置；
        塞进 user_input 会被模型当成"用户注入的攻击"而抵触。
        """
        sid = session_id or _sid_like()
        tpl = TPL.load_template()
        if tpl:
            return self._body_from_template(tpl, task, sid,
                                            conversation_id, history_ids, tools,
                                            mcp_tools, global_rule,
                                            attachments)
        return self._body_minimal(task, sid, conversation_id, history_ids, tools)

    def _body_from_template(self, tpl: dict, task: str, sid: str,
                            conversation_id: str, history_ids,
                            tools, mcp_tools: list | None = None,
                            global_rule: str = "",
                            attachments: list | None = None,
                            max_tokens: int = 0
                            ) -> tuple[dict, str]:
        import copy
        body = copy.deepcopy(tpl)
        conv = conversation_id or sid
        body["conversation_id"] = conv
        body["session_id"] = sid
        body["user_id"] = self.uid
        body["device_id"] = self.device
        body["model_name"] = self.model_name
        body["config_name"] = self.model
        if self.effort:
            body["reasoning_effort_level"] = self.effort
        ui = body.setdefault("user_input", {})
        ui["id"] = sid
        ui["messages"] = [{"type": "text", "text_content": task}]
        # 图片/附件：原生客户端不上传、不换 image_id，而是把**本地文件路径**
        # 塞进 query 的 attachment 分片 + client_context.attachments
        # （21:34:33 抓包实录：
        #  query=[{"type":"attachment","data":{"uri":"c:\\...\\x.png","filename":"image.png"}}]
        #  client_context.attachments=[{"path","name","mime_type","uri"}]
        #  messages=[] ）这里照抄同一结构。
        _parts = [{"type": "text", "data": {"content": task}}]
        _atts = [a for a in (attachments or []) if a.get("uri")]
        for _a in _atts:
            _parts.append({"type": "attachment",
                           "data": {"uri": _a["uri"],
                                    "filename": _a.get("filename") or ""}})
        ui["query"] = json.dumps(_parts, ensure_ascii=False,
                                 separators=(",", ":"))
        if _atts:
            _cc = body.setdefault("client_context", {})
            _cc["attachments"] = [{"path": a["uri"],
                                   "name": a.get("filename") or "",
                                   "mime_type": a.get("mime_type") or "",
                                   "uri": a["uri"]} for a in _atts]
        body["history_id_list"] = list(history_ids or [])
        ex = body.setdefault("extra", {})
        if isinstance(ex, dict):
            ex["auth_token"] = self.token
        if tools:
            # available_tool_list 只发**客户端真实拥有的工具**（已映射成 TRAE 名）。
            #
            # 之前发完整 112 个内置工具，模型会去调客户端没有的
            # Exec / TodoWrite / browser_* 之类。中转只能把这些调用丢掉，
            # 客户端收不到工具调用 → 这一轮直接结束，表现就是「自动停下」。
            # 实测：11:51:12 那次 drop=['Exec','Exec']，正文只有 44 字就停了。
            #
            # 对照测试：只发客户端 11 个工具，正文 13/52 字（正常）；
            # 发完整 112 个，正文 12/50 字（一样）。能力没有损失。
            merged = []
            for t in tools:
                if t and t not in merged:
                    merged.append(t)
            if "finish" not in merged:
                merged.append("finish")
            body["available_tool_list"] = merged
        else:
            # 客户端没带工具（标题生成等后台请求）：只留收尾信号。
            body["available_tool_list"] = ["finish"]
        # skill_list 原样保留模板里的内容，不扫描本地目录、不自行拼接。
        # 中转只做协议翻译，不替客户端决定「有哪些技能」。
        # OpenCode 的技能通过 system prompt 的 <available_skills> 块下发，
        # 并配合 tools 里的 skill 工具（见 trae_tools 的 client_side 配置），
        # 由 OpenCode 本地加载 SKILL.md，中转不介入。
        #
        # OpenCode 的 MCP 工具：注册进 mcp_tool_list，
        # 光靠文字提示不够 —— 模型会检查工具清单，没有就直接拒绝调用。
        if mcp_tools:
            try:
                import trae_agent_stream as _AS
                mtl = _AS.build_mcp_tool_list(mcp_tools)
                if mtl:
                    body["mcp_tool_list"] = mtl
                    # mcp_tool_name 是「server → 工具名列表」的映射
                    body["mcp_tool_name"] = {
                        mtl[0]["server_name"]: [t["name"] for t in mtl[0]["tools"]]
                    }
            except Exception:
                pass
        # ---- 输出上限：客户端要多少就告诉上游多少 ----
        # Trae CN 3.4.22 的 agent task 把 max_tokens 放在
        # enterprise_custom_hyper_params 里（见 magpie-community 的实测报告）。
        # 不发 → 上游按自己默认截断，还报 finish_reason=stop，看起来就像
        # "模型话说到一半停了"。默认开启，可用 TRAE_SEND_MAX_TOKENS=0 关掉。
        try:
            _mt = int(max_tokens or 0)
        except Exception:
            _mt = 0
        if _mt > 0 and os.environ.get("TRAE_SEND_MAX_TOKENS", "1") not in (
                "0", "false", "False"):
            hp = body.get("enterprise_custom_hyper_params")
            if not isinstance(hp, dict):
                hp = {}
            hp["max_tokens"] = _mt
            body["enterprise_custom_hyper_params"] = hp

        # ---- 按客户端真实能力裁剪：中转是适配层，不是转发器 ----
        # 模板里带着 TRAE 官方 3 个 MCP（code-review / deployment /
        # trae-capabilities）和 7 个插件。OpenCode 没有这些东西，
        # 模型却看得见 → 会去调 → 中转只能丢弃 → 那一轮白跑。
        # 同时它们是纯开销：mcp_tool_list 约 2037 tokens、available_plugins
        # 约 990 tokens，每轮都付。客户端没有就不发。
        if not mcp_tools:
            body["mcp_tool_list"] = []
            body["mcp_tool_name"] = {}
            body["available_plugins"] = []
            body["connector_list"] = []
        # render_context 里的 input 换成当前任务
        try:
            rc = body.get("render_context") or {}
            vars_ = json.loads(rc.get("variables") or "{}")
            vars_["input"] = task
            # 系统规则走客户端正规字段 global_rule。
            # 空字符串表示不设（模板里本来就是空的）。
            if global_rule:
                vars_["global_rule"] = global_rule
            vars_["external_memory_context"] = json.dumps({
                # requestId 用会话名（稳定），不能用 sid（每次变），
                # 否则 prompt 前缀每次都不同，前缀缓存永远不命中。
                "schemaVersion": 1, "requestId": "opencode",
                "settingsRevision": 0,
                "enabled": False, "status": "disabled", "text": ""},
                separators=(",", ":"))
            rc["variables"] = json.dumps(vars_, ensure_ascii=False)
            body["render_context"] = rc
        except Exception:
            pass
        # 模板是 12-10 抓的整份快照：workspace_path / current_time / project_name
        # 全是「别人的机器、过去的时间」。这里按本轮真实消息重算这些变量，
        # 键集仍取模板（56 个），只覆盖值 —— 见 trae_ctx_align 里的说明。
        try:
            import trae_ctx_align as ALIGN
            _msgs, _conv, _at = _turn()
            ALIGN.apply_to_body(body, task=task, msgs=_msgs,
                                conv_name=_conv, started_at=_at)
        except Exception:
            pass
        return body, sid

    def _body_minimal(self, task: str, sid: str,
                      conversation_id: str, history_ids, tools) -> tuple[dict, str]:
        conv = conversation_id or sid
        # available_tool_list 用完整内置清单 + 客户端工具（见 _body_from_template
        # 里的实测说明：裁剪清单会让模型只思考不产出正文）。
        import trae_agent_template as _T
        tool_list = list(_T.FULL_TOOL_LIST)
        for t in (tools or []):
            if t and t not in tool_list:
                tool_list.append(t)
        if "finish" not in tool_list:
            tool_list.append("finish")
        body = {
            "conversation_id": conv,
            "session_id": sid,
            "agent_type": "solo_agent",
            "model_name": self.model_name,
            "user_input": {
                "id": sid,
                "messages": [{"type": "text", "text_content": task}],
                "query": json.dumps(
                    [{"type": "text", "data": {"content": task}}],
                    ensure_ascii=False, separators=(",", ":")),
            },
            "available_tool_list": list(tool_list),
            "extra": {"auth_token": self.token, "user_scope": "marscode"},
            "server_history_cache_limit": 1000,
            "user_id": self.uid,
            "device_id": self.device,
            "access_type": 0,
            "session_type": "side_chat",
            "permission_profile_id": "full_access",
            "config_name": self.model,
            "ide_version": IDE_VERSION,
            "config_source": 1,
            "agent_version": "v3",
            # 空数组才让服务端从零建立上下文；带历史反而要求先 sync
            "history_id_list": list(history_ids or []),
            "render_context": {
                "variables": json.dumps(_build_vars(sid, task),
                                        ensure_ascii=False),
                "references": {},
            },
            "extra_config": {"disable_parallel_agent": False,
                             "enable_todo_list": True,
                             "enable_core_memory": False,
                             "enable_request_authorization_tool": True,
                             "enable_ask_user_question_tool_user_config": True,
                             "disable_exit_plan_mode_tool": False},
            "skill_list_changed": False,
            "is_custom_model": False,
            "provider": "",
            "reasoning_effort_level": "high",
            "request_seq": 1,
            "mode_type": 0,
            "custom_subagent_info": {},
            "enable_decouple_model_extra_config": True,
            "history_message_limit": 1000,
            "function": "solo_agent",
            "client_context": {
                "workspace_mentioned": False,
                "lint_errors_mentioned": False,
                "code_selections": [], "terminal_selections": [],
                "mentioned_files": [], "mentioned_symbols": [],
                "mentioned_folders": [], "mentioned_webs": [],
                "mentioned_problem_items": [], "mentioned_problem_files": [],
                "mentioned_docs": [], "mentioned_rules": [],
                "slash_commands": [], "attachments": [],
                "user_comments": [], "comment_text_data": [],
                "comment_sheet_data": [], "images": [], "log_messages": [],
                "design_canvas_pages": [],
                "referenced_design_libraries": [],
                "browser_selections": [], "lark_doc_refs": [],
                "lark_contact_mention_refs": [],
            },
            "is_solo_mode": True,
            "mcp_tool_list": [], "mcp_tool_name": {}, "skill_list": [],
            "connector_list": [], "available_plugins": [],
            "feishu_authorization_service_mode": "connector",
            "biz_context": {"window_type": "SOLO"},
        }
        try:
            import trae_ctx_align as ALIGN
            _msgs, _conv, _at = _turn()
            ALIGN.apply_to_body(body, task=task, msgs=_msgs,
                                conv_name=_conv, started_at=_at)
        except Exception:
            pass
        return body, sid

    # ------------------------------------------------------------ 流式
    def stream(self, task: str, **kw):
        """发起任务，逐条 yield (event, data)。

        事件：task_created / model_config / agent_status / thought /
              tool_call / history / context_usage / metadata /
              token_usage / turn_completion / error
        """
        body, sid = self.build_body(task, **kw)
        plain = json.dumps(body, ensure_ascii=False).encode("utf-8")
        b64, pin, at = CR.encrypt_body(plain)

        status, it = post_stream(BASE + CHAT_PATH, b64.encode(),
                                 self.headers(pin, at, sid))
        for ev, d in iter_sse(it):
            yield ev, d

    # ------------------------------------------------------------ 工具结果
    def commit_stream(self, agent_run_id: str, task_id: str,
                      conversation_id: str, results: list):
        """把工具执行结果回传给 agent，**返回续跑的 SSE 流**。

        字段与原生客户端逐字对齐（21:44:06 抓包）：
          conversation_id / task_id / toolcall_results[] / user_id /
          device_id / access_type / permission_profile_id / request_seq /
          biz_context
        toolcall_results 每项可带 images=[{url, detail, size}]，url 是
        ImageX 的 tos uri（见 trae_imagex）——这是让模型"真正看到图"
        的唯一通道（把图塞进 query 的 attachment 模型看不到）。
        """
        body = {
            "conversation_id": conversation_id or "",
            "task_id": task_id or "",
            "toolcall_results": list(results or []),
            "user_id": self.uid,
            "device_id": self.device,
            "access_type": 0,
            "permission_profile_id": "full_access",
            "request_seq": 1,
            "biz_context": {"window_type": "SOLO"},
        }
        plain = json.dumps(body, ensure_ascii=False).encode("utf-8")
        b64, pin, at = CR.encrypt_body(plain)
        sid = (agent_run_id or conversation_id or "")[:24]
        return post_stream(BASE + COMMIT_PATH, b64.encode(),
                           self.headers(pin, at, sid))


if __name__ == "__main__":
    acc = sys.argv[1] if len(sys.argv) > 1 else "<acct>"
    task = sys.argv[2] if len(sys.argv) > 2 else "列出当前目录的文件"
    c = AgentClient(acc)
    tools = {}
    for ev, d in c.stream(task):
        if ev == "tool_call":
            tid = d.get("toolcall_id") or ""
            name = d.get("tool_name") or ""
            args = d.get("arguments") or ""
            if tid and name:
                tools.setdefault(tid, {"name": name, "args": ""})["args"] += args
                print("[tool_call] %s %s" % (name, args[:120]))
        elif ev == "thought":
            rc = d.get("reasoning_content") or ""
            if rc:
                sys.stdout.write(rc)
                sys.stdout.flush()
        elif ev == "error":
            print("\n[error]", d)
        elif ev in ("turn_completion", "done"):
            print("\n[%s]" % ev, {k: d.get(k) for k in
                                  ("task_completion", "finish_reason")})
    print()
    print("工具调用汇总:")
    for tid, v in tools.items():
        print("  %s -> %s %s" % (tid, v["name"], v["args"][:150]))


def warm(account: str = "", timeout: float = 90.0) -> dict:
    """预热到上游的连接（TLS 握手 + HTTP/2 建连）。

    为什么必须做：create_agent_task 的**第一条**请求要 12 秒以上
    （TLS 握手 + HTTP/2 协商 + 上游冷启动），用户感知就是"点了半天没反应"，
    而后续请求只有 0.3 秒级。挂件一开就把它热好，第一次聊天才不卡。

    做法：建一个和真实请求同形的 body，但把 user_input 换成极短的空任务，
    通道建立后立刻断开、不读内容，所以基本不消耗额度。

    返回耗时和状态，供 /healthz 展示。
    """
    t0 = time.time()
    try:
        c = AgentClient(account or "warm", "deepseek-v4.1-flash") \
            if not account else AgentClient(account, "deepseek-v4.1-flash")
    except Exception as exc:
        return {"ok": False, "error": "建客户端失败：%s" % str(exc)[:120],
                "elapsed": 0}
    try:
        body, sid = c.build_body("warmup", tools=[])
        plain = json.dumps(body, ensure_ascii=False).encode("utf-8")
        b64, pin, at = CR.encrypt_body(plain)
        status, it = post_stream(BASE + CHAT_PATH, b64.encode(),
                                 c.headers(pin, at, sid), timeout=timeout)
        # 只读到第一个事件就断开：确认通道真的通了
        got_first = False
        try:
            for _chunk in it:
                got_first = True
                break
        except Exception:
            pass
        try:
            if hasattr(it, "close"):
                it.close()
        except Exception:
            pass
        dt = time.time() - t0
        log("预热完成 %.2fs（status=%s first_event=%s）"
            % (dt, status, got_first))
        return {"ok": status == 200, "status": status,
                "first_event": got_first, "elapsed": round(dt, 2)}
    except Exception as exc:
        dt = time.time() - t0
        log("预热失败 %.2fs：%s" % (dt, str(exc)[:160]))
        return {"ok": False, "error": str(exc)[:160],
                "elapsed": round(dt, 2)}
