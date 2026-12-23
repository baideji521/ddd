# -*- coding: utf-8 -*-
"""把 render_context.variables / client_context / extra_config 对齐到原生客户端。

背景（2026-12-13 取证，原生 Trae CN 3.4.32）：

  原生请求体里有 56 个 render 变量，服务端拿它们**渲染 Solo 的系统提示**。
  其中 workspace_path / current_time / os_version / terminal_shell_type /
  workspace_rule / project_name 等直接决定模型「知道自己在哪里、在干什么」。

  中转以前是把 12-10 抓包模板整份 deepcopy，只改 input，于是模型收到的是：
      workspace_path = C:/Users/Administrator/Documents/Trae-CN/default
      current_time   = 20261010 ...（模板冻结日）
      project_name   = empty
  也就是说：**模型以为自己在别人的空工程里、活在过去**。这会直接表现成
  「不认路、重复读文件、反复问同样的问题」——正是用户说的『不像原生那么聪明』。

本模块只做一件事：按当前这一轮的真实环境重算这些变量，值域/键名与原生完全一致，
改造点收敛在一个函数里，方便回滚。
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import time

ALIGN_VERSION = "2026-12-13.2"

# 原生 3.4.32 的 extra_config 完整键（从 harness.dll 明文提取）。
# 模板缺的几项在原生是默认开启的能力开关，缺失时服务端按「旧客户端」降级。
# 只允许改「模板里已经存在、且实测是 bool」的键。
# 2026-12-13 09:26 实测：多塞一个 visible_session_ids:false，上游直接回
#   HTTP 400 code=4001 "cannot unmarshal bool into Go struct field
#   CreateAgentTaskExtraConfig.extra_config.visible_session_ids of type ..."
# 说明服务端用 Go 强类型结构体校验收到的每个键，凭空补键 = 整轮空流。
# 所以这里不"补齐"，只调整已知键；要试新键用 TRAE_EXTRA_EXTRA 显式开启。
EXTRA_CONFIG_KEYS = (
    "disable_parallel_agent", "enable_todo_list", "enable_core_memory",
    "enable_init_command_user_config", "enable_chat_memory_user_config",
    "enable_cloud_memory_client_config", "disable_exit_plan_mode_tool",
    "hooks_configured", "enable_ask_user_question_tool_user_config",
)


_ENV_RE = {
    "cwd": re.compile(r"Working directory:\s*(.+)"),
    "root": re.compile(r"Workspace root folder:\s*(.+)"),
    "git": re.compile(r"Is directory a git repo:\s*(\w+)"),
    "platform": re.compile(r"Platform:\s*(\w+)"),
}


def _text_of(msgs) -> str:
    """把本轮 messages 里的文本拼起来（只用于嗅探 <env>，不进上下文）。"""
    buf = []
    for m in msgs or []:
        if not isinstance(m, dict):
            continue
        c = m.get("content")
        if isinstance(c, str):
            buf.append(c)
        elif isinstance(c, list):
            for part in c:
                if isinstance(part, dict) and part.get("type") == "text":
                    buf.append(str(part.get("text") or ""))
    return "\n".join(buf)


def parse_env(msgs) -> dict:
    """从 OpenCode 的 system 提示里取 <env> 块（原生靠 IDE，中转只能靠这个）。"""
    _sys = [m for m in (msgs or [])
            if isinstance(m, dict)
            and str(m.get("role") or "") in ("system", "developer")]
    blob = _text_of(_sys)
    out = {}
    for k, rx in _ENV_RE.items():
        m = rx.search(blob)
        if m:
            out[k] = m.group(1).strip().strip('"')
    return out


# 脏路径的两种实证（2026-12-13 14:20 align_probe.txt）：
#   ws=\s*(.+)<"),     ← 客户端 <env> 里的 cwd 被写成了正则字面量
#   ws=D:<TAB>ool        ← JSON 单反斜杠 "D:\tool" 被解码成 TAB
# 这类值一旦写进 workspace_path，模型的地图就是错的，还会连带算错
# project_name / 记忆 slug，所以必须先验证目录真实存在再采用。
_JUNK_CUT = re.compile(r'["\'`()\[\]{}<>|,;]')
# JSON 只写一个反斜杠时，"\t" 会被解码成 TAB 并吞掉字母 t：
#   "D:\tool" → "D:<TAB>ool"。还原时必须把 TAB 补回 "\t" 两个字符，只补 "\" 会得到 "D:\ool"。
_ESC_FIX = {"\t": "\\t", "\r": "\\r", "\n": "\\n", "\b": "\\b", "\f": "\\f"}
_CURRENT_MSGS = []       # 本次请求的 messages（供工作区反推使用）


_ROOT_SRC = ""


def _variants(p) -> list:
    """把一个可疑路径展开成候选（可信度降序）：原样 → 还原被吃掉的转义 → 截断垃圾尾巴。"""
    if not isinstance(p, str):
        return []
    raw = p.strip()
    out, seen = [], set()
    bases = [raw]
    _CTRL = [chr(9), chr(13), chr(10), chr(8), chr(12)]
    if any(ch in raw for ch in _CTRL):
        # 用 _ESC_FIX 把被吃掉的控制字符还原成「反斜杠+字母」两个字符：
        #   D:<TAB>ool  ->  D:<BS>tool  （只补一个反斜杠会得到 D:<BS>ool，字母丢了）
        fixed = raw
        for ch, esc in _ESC_FIX.items():
            fixed = fixed.replace(ch, esc)
        bases.append(fixed)
    for b in bases:
        for cand in (b, _JUNK_CUT.split(b, 1)[0]):
            cand = cand.strip().rstrip("\\/")
            if cand and cand not in seen:
                seen.add(cand)
                out.append(cand)
    return out


_BS = chr(92)   # 反斜杠：用 chr 构造，避免源码里的转义歧义
_ABS_PATH = re.compile("[A-Za-z]:[" + _BS + _BS + "/][^" + _BS + "s\"'<>|:*?]+")


def _infer_root(msgs) -> str:
    """从对话里的绝对路径反推工作区（取出现最多、且够“深”的目录）。

    为什么需要：Cherry Studio 的 system 提示里没有 <env> 块，
    之前只能退回模板值（Trae-CN/default），实测 76% 的真实请求都用了错的工作区。

    两条硬约束（都是实测踩出来的）：
      · 不能落到盘符根（D:\）—— 那样比模板值更糟；
      · 不能把 URL 里的 p://127.0.0.1 当成盘符路径。
    """
    try:
        parts = [_text_of(msgs or "")]
        for m in (msgs or []):
            if isinstance(m, dict):
                for c in (m.get("tool_calls") or []):
                    fn = (c or {}).get("function") or {}
                    parts.append(str(fn.get("arguments") or ""))
        blob = chr(10).join(parts)
    except Exception:
        return ""
    _BAD = ("windows", "program files", "programdata", "appdata",
            "temp", "users")
    cnt = {}
    for mt in _ABS_PATH.finditer(blob or ""):
        p = mt.group(0).rstrip(".,;)]}")
        if p[1:3] == "//":          # http:// / p:// 这类伪路径
            continue
        cur = p
        for _ in range(4):
            if os.path.isdir(cur):
                break
            parent = os.path.dirname(cur)
            if not parent or parent == cur:
                cur = ""
                break
            cur = parent
        if not cur:
            continue
        drive, rest = os.path.splitdrive(cur)
        segs = [x for x in rest.strip(chr(92) + "/").split(chr(92)) if x]
        if len(segs) < 2:           # 盘符根 / 一级目录：不当工作区
            continue
        if segs[0].lower() in _BAD:
            continue
        cnt[cur] = cnt.get(cur, 0) + 1
    if not cnt:
        return ""
    # 往上一层层找“像项目根”的目录（有 .git / 包清单 / README 就算）
    _MARK = (".git", "package.json", "pyproject.toml", "go.mod",
             "Cargo.toml", "pom.xml", "README.md", "requirements.txt")
    def _project_root(d: str) -> str:
        cur = d
        for _ in range(4):
            try:
                if any(os.path.exists(os.path.join(cur, x)) for x in _MARK):
                    return cur
            except Exception:
                pass
            up = os.path.dirname(cur)
            if not up or up == cur:
                break
            drive, rest = os.path.splitdrive(up)
            if len([x for x in rest.strip(chr(92) + "/").split(chr(92)) if x]) < 2:
                break
            cur = up
        return d

    # 次数优先；同票取更深（更贴近项目）
    best = max(cnt.items(), key=lambda kv: (kv[1], len(kv[0])))[0]
    return _project_root(best)


def _pick_root(env: dict, base_vars: dict) -> str:
    """取真实存在的目录当工作区，并记下来源（探针里可见）。

    候选顺序：<env> 的 root / cwd → TRAE_WORKSPACE → 模板值。
    模板值是 12-10 抓包时别人的空工程，只作最后的兜底（保持旧行为，不制造回归）。
    """
    global _ROOT_SRC
    for src, p in (("env-root", env.get("root")), ("env-cwd", env.get("cwd")),
                   ("env-var", os.environ.get("TRAE_WORKSPACE")),
                   ("inferred", _infer_root(_CURRENT_MSGS)),
                   ("template", base_vars.get("workspace_path"))):
        for i, cand in enumerate(_variants(p)):
            try:
                if os.path.isdir(cand):
                    _ROOT_SRC = src if i == 0 else src + "*"   # * = 脏值已修复
                    return cand
            except Exception:
                pass
    _ROOT_SRC = "none"
    return ""


def _win_os_name() -> str:
    try:
        v = platform.version()            # 10.0.22631
        build = int(v.split(".")[-1])
        if build >= 22000:
            return "Windows 11 Pro"
    except Exception:
        pass
    return (platform.system() or "Windows") + " " + (platform.release() or "")


_OS_NAME = None


def _slug(path: str) -> str:
    """native 的 chat memory 目录命名：路径压平 + --p2-<hash>。

    ⚠ 必须先归一化再算哈希：同一个目录被写成 `D:/a` 和 `D:\a` 时，
    以前会得出两个不同的 slug —— 记忆文件写在一个 key 上、运行时却按另一个
    去读，结果永远是「未注入」。2026-12-13 实测踩到这个坑。
    """
    path = os.path.normcase(os.path.normpath(path or ""))
    s = re.sub(r"[^A-Za-z0-9]+", "-", path).strip("-")
    h = hashlib.sha1(path.encode("utf-8")).hexdigest()[:16]
    return "-%s--p2-%s" % (s, h)


# ---------------------------------------------------------------- 记忆 / 环境
# 原生 Solo 的「记得住 + 不乱翻」有两条硬支撑，中转以前两条都是空的：
#   1) external_memory_context：服务端把这段文本注入提示词（跨会话长期记忆）；
#   2) environment_context / runtime_environment_context：仓库结构、分支、运行时。
# 中转里这两个字段被硬写成 disabled / 空字符串，所以模型只剩「用户刚说的那句话」，
# 表现就是反复问同一件事、反复读同一批文件。
_MEM_CACHE: dict = {}
_ENV_CACHE: dict = {}


def _memory_file(root: str) -> str:
    """记忆文件位置：优先环境变量，否则 <trae_relay>/data/memory/<slug>.md。"""
    p = os.environ.get("TRAE_MEMORY_FILE")
    if p:
        return p
    base = os.environ.get("TRAE_HOME") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
    return os.path.join(base, "memory", _slug(root).strip("-") + ".md")


def memory_context(root: str, conv_name: str) -> dict:
    """按会话稳定的 external_memory_context（内容不变 → 前缀缓存不被打穿）。"""
    path = _memory_file(root)
    try:
        st = os.stat(path)
        key = (path, st.st_mtime, st.st_size, conv_name)
        hit = _MEM_CACHE.get("k")
        if hit == key:
            return _MEM_CACHE["v"]
        text = open(path, encoding="utf-8", errors="replace").read()
    except Exception:
        return {"schemaVersion": 1, "requestId": conv_name,
                "settingsRevision": 0, "enabled": False,
                "status": "disabled", "text": ""}
    text = text.strip()
    if not text:
        return {"schemaVersion": 1, "requestId": conv_name,
                "settingsRevision": 0, "enabled": False,
                "status": "disabled", "text": ""}
    limit = int(os.environ.get("TRAE_MEMORY_CHARS", "6000"))
    val = {"schemaVersion": 1, "requestId": conv_name, "settingsRevision": 0,
           "enabled": True, "status": "ready", "text": text[:limit]}
    _MEM_CACHE.clear()
    _MEM_CACHE.update({"k": key, "v": val})
    return val


def repo_context(root: str) -> dict:
    """轻量「仓库地图」：原生靠 ckg 代码图谱/RAG，中转没有，那就给目录+分支。

    这不是代替 RAG，只是让模型不用先花十几轮 ls/grep 才找到起点。
    只读目录名与前两层文件名，总长度封顶，且按 root+mtime 缓存。
    """
    if not root or not os.path.isdir(root):
        return {"context": "", "runtime": ""}
    try:
        mt = os.stat(root).st_mtime
        key = (root, mt)
        if _ENV_CACHE.get("k") == key:
            return _ENV_CACHE["v"]
    except Exception:
        pass
    skip = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist",
            "build", ".idea", ".next", "target", ".cache"}
    lines, budget = [], int(os.environ.get("TRAE_REPO_MAP_LINES", "80"))
    try:
        for name in sorted(os.listdir(root))[:60]:
            if name in skip:
                continue
            full = os.path.join(root, name)
            if os.path.isdir(full):
                try:
                    kids = [x for x in sorted(os.listdir(full)) if x not in skip][:8]
                except Exception:
                    kids = []
                lines.append("%s/  (%s)" % (name, ", ".join(kids)))
            else:
                lines.append(name)
            if len(lines) >= budget:
                lines.append("…")
                break
    except Exception:
        pass
    branch = ""
    try:
        head = os.path.join(root, ".git", "HEAD")
        if os.path.exists(head):
            ref = open(head, encoding="utf-8", errors="replace").read().strip()
            branch = ref.split("/")[-1] if ref.startswith("ref:") else ref[:12]
    except Exception:
        pass
    env_ctx = ""
    if lines:
        env_ctx = "Repository map (%s%s):\n%s" % (
            root, (" @ " + branch) if branch else "", "\n".join(lines))
    if env_ctx:
        env_ctx = ("Shell actually used by this client: %s "
                   "(do not mix PowerShell cmdlets with POSIX commands)." + chr(10)
                   % _shell_of(None)) + env_ctx
    runtime = "%s | Python %s | shell %s" % (
        platform.platform(terse=True), platform.python_version(),
        _shell_of(None))
    val = {"context": env_ctx, "runtime": runtime}
    _ENV_CACHE.clear()
    _ENV_CACHE.update({"k": (root, os.stat(root).st_mtime), "v": val})
    return val


_SKILL_RE = re.compile(
    r"<skill>\s*<id>(.*?)</id>\s*<name>(.*?)</name>\s*<description>(.*?)</description>",
    re.S)


def skills_of(msgs, limit: int = 12) -> list:
    """从客户端 system 提示里抽出技能清单（Cherry Studio / OpenCode 都这么发）。

    为什么要抽：技能工具（skill）虽然已经注册成 MCP 工具给上游，但模型还要
    知道"有哪些 id 可调"。客户端把这些写在 system 提示里，而 system 在增量
    模式下只在首轮发一次；一旦换了上游会话/被裁剪，技能清单就丢了。
    抽出来放进 environment_context，等于每次都给一份名单。
    """
    blob = _text_of(msgs or [])
    out = []
    for m in _SKILL_RE.finditer(blob):
        sid = (m.group(1) or "").strip()
        nm = (m.group(2) or "").strip()
        ds = re.sub(r"\s+", " ", (m.group(3) or "")).strip()[:80]
        if sid and sid not in [x["id"] for x in out]:
            out.append({"id": sid, "name": nm or sid, "desc": ds})
        if len(out) >= limit:
            break
    return out


def _shell_of(msgs) -> str:
    """客户端真实在用哪个 shell —— 从它自己的报错里看，别猜。

    OpenCode 的 shell 工具描述写着 "Commands run on Windows using pwsh"，
    但实际执行器是 Git Bash：模型照着描述写 PowerShell 就报
    /usr/bin/bash: line 1: Get-ChildItem: command not found（exit 127）。
    """
    low = _text_of(msgs or "").lower() if isinstance(msgs, list) else str(msgs).lower()
    if "/usr/bin/bash" in low or "bash: line" in low or "command not found" in low:
        return "bash"
    if "is not recognized as the name of a cmdlet" in low:
        return "powershell7+"
    return "bash"


def build_vars(base_vars: dict, *, task: str, msgs=None, conv_name: str = "opencode",
               started_at: float | None = None, user_data_dir: str = "") -> dict:
    """在原生模板变量之上，用真实环境覆盖掉「别人的机器/过去的时间」。

    base_vars：模板里的 56 个键（保证键集不丢，值域不漂移）
    started_at：会话开始时刻。时间只在会话起点取一次 —— 每轮都取会让
                prompt 前缀每次不同，前缀缓存永远命中不了（实测 cache_read=0）。
    """
    global _OS_NAME
    v = dict(base_vars or {})
    if _OS_NAME is None:
        _OS_NAME = _win_os_name()

    env = parse_env(msgs)
    root = _pick_root(env, v)
    is_git = str(env.get("git") or "").lower() in ("yes", "true")
    t = started_at or time.time()
    now = time.strftime("%Y%m%d %H:%M:%S", time.localtime(t)) + ", " + \
        time.strftime("%A", time.localtime(t)) + ", UTC+8"
    udd = user_data_dir or v.get("user_data_dir") or \
        os.path.join(os.path.expanduser("~"), ".trae-cn")

    v.update({
        # ---- 环境：模型的「地图」 ----
        "current_time": now,
        "date": time.strftime("%Y-%m-%d", time.localtime(t)),
        "os_version": _OS_NAME,
        "system_type": "Windows" if os.name == "nt" else platform.system(),
        "home_dir": os.path.expanduser("~"),
        "user_data_dir": udd,
        "upload_dir": os.path.join(udd, "attachments", conv_name),
        "user_timezone": "Asia/Shanghai",
        "terminal_shell_type": _shell_of(msgs),
        "has_terminal_info": True,
        "max_terminals_count": 5,
        "available_terminals": "",
        "available_terminals_count": 0,
        # ---- 工作区：换掉模板里别人的空工程 ----
        "workspace_path": root,
        "workspace_folder": root,
        "workspace_folders": root,
        "project_name": os.path.basename(root.rstrip("\\/")) or "empty",
        "workspace_id": hashlib.sha1(root.encode("utf-8")).hexdigest()[:13],
        "is_git_sandbox": is_git,
        "is_worktree": False,
        "is_workspace_folder_changed": False,
        # ---- chat memory 目录按工作区派生（原生就是这么分项目的） ----
        "chat_memory_folder": os.path.join(udd, "memory"),
        "project_id_for_chat_memory": _slug(root),
        "project_chat_memory_folder": os.path.join(udd, "memory", "projects", _slug(root)),
        # ---- 本轮输入 ----
        "input": task,
        "raw_input": _first_user_text(msgs) or task[:200],
        "is_command": False,
        "is_inline_chat": False,
        "is_remote_req": False,
        "response_can_be_text": False,
        "empty_todo_list": True,
        "enable_todo_list": True,
        "sandbox_mode_enabled": False,
        "conversation_name": conv_name,
        "agent_type": v.get("agent_type") or "solo_agent",
        "is_solo_mode": True,
        "finish_tool_name": "finish",
        "approvals_reviewer": "user",
        "language_settings": v.get("language_settings") or "zh-cn",
        "locale": v.get("locale") or "zh-cn",
    })
    return v


def _first_user_text(msgs) -> str:
    """本轮用户真正敲进去的第一句（原生 raw_input 就是这个）。"""
    for m in reversed(msgs or []):
        if isinstance(m, dict) and str(m.get("role")) == "user":
            c = m.get("content")
            if isinstance(c, str):
                return c.strip()[:2000]
            if isinstance(c, list):
                for part in c:
                    if isinstance(part, dict) and part.get("type") == "text":
                        return str(part.get("text") or "").strip()[:2000]
    return ""


def align_extra_config(base: dict | None) -> dict:
    """只调整模板里已知的布尔开关，绝不凭空补键（见 EXTRA_CONFIG_KEYS 注释）。

    disable_exit_plan_mode_tool：模板里是 True（plan mode 被关掉）。原生 Solo 有
    TRAE-plan-mode / TRAE-spec-mode 技能，先出计划再动手 —— 默认打开；
    设 TRAE_KEEP_PLAN_MODE=0 可回退成模板原值。
    """
    cfg = {k: v for k, v in (base or {}).items()
           if k in EXTRA_CONFIG_KEYS or k == "visible_session_ids"}
    cfg.setdefault("enable_todo_list", True)
    # 默认「保留 plan mode」= disable 置 False；设 TRAE_KEEP_PLAN_MODE=0 可回退
    cfg["disable_exit_plan_mode_tool"] =         os.environ.get("TRAE_KEEP_PLAN_MODE", "1") in ("0", "false", "False")
    # 显式试验开关：想试额外开关时填逗号分隔的键名，未验证前不要默认开
    for k in (os.environ.get("TRAE_EXTRA_EXTRA") or "").split(","):
        k = k.strip()
        if k:
            cfg[k] = True
    return cfg


def fill_client_context(base: dict | None, msgs) -> dict:
    """client_context 不是装饰：原生把「提到哪些文件/选中哪段/哪个终端」放这里，
    服务端据此决定要不要主动读文件。全空 = 模型没有起点，只能自己乱找。"""
    cc = dict(base or {})
    if not isinstance(cc.get("mentioned_files"), list):
        cc["mentioned_files"] = []
    if not isinstance(cc.get("code_selections"), list):
        cc["code_selections"] = []
    blob = _text_of(msgs)
    # 只认绝对路径形态，避免把正文里的普通单词当文件
    paths = re.findall(r"[A-Za-z]:\\[^\s\"'<>|]+|/[A-Za-z0-9_./-]{6,}", blob)
    seen = []
    for p in paths:
        p2 = p.rstrip(".,;:)]}")
        if p2 not in seen:
            seen.append(p2)
        if len(seen) >= 12:
            break
    if seen:
        cc["mentioned_files"] = [{"path": p, "name": os.path.basename(p)}
                                 for p in seen]
        cc["workspace_mentioned"] = True
    return cc


_PROBE_MAX = 200        # 探针只留最近 200 行，避免无限增长


def _probe(root: str, conv_name: str, n_msgs: int) -> None:
    """每次调用记一行：时间 / 版本 / 会话 / 工作区 / 消息数。

    排查「改了 .py 或换了 exe 到底生效没有」时，直接看
    data/align_probe.txt 的最后一行即可 —— 它记录的就是真正发给上游的工作区。
    """
    try:
        base = os.environ.get("TRAE_HOME") or os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
        os.makedirs(base, exist_ok=True)
        path = os.path.join(base, "align_probe.txt")
        lines = []
        if os.path.exists(path):
            try:
                lines = open(path, encoding="utf-8", errors="replace").read().splitlines()
            except Exception:
                lines = []
        lines.append("%s  %s  %-16s msgs=%-3d ws=%s src=%s" % (
            time.strftime("%Y-%m-%d %H:%M:%S"), ALIGN_VERSION,
            (conv_name or "-")[:16], n_msgs, root or "<none>", _ROOT_SRC))
        open(path, "w", encoding="utf-8").write(chr(10).join(lines[-_PROBE_MAX:]) + chr(10))
    except Exception:
        pass


def apply_to_body(body: dict, *, task: str, msgs, conv_name: str,
                  started_at: float | None) -> dict:
    """就地改写请求体（调用点在 trae_agent_client._body_from_template）。"""
    rc = body.get("render_context") or {}
    try:
        vars_ = json.loads(rc.get("variables") or "{}")
    except Exception:
        vars_ = {}
    global _CURRENT_MSGS
    _CURRENT_MSGS = list(msgs or [])      # 供 _pick_root 反推工作区
    vars_ = build_vars(vars_, task=task, msgs=msgs, conv_name=conv_name,
                       started_at=started_at)
    # 记忆 / 仓库地图：原生有 ckg + memory，中转补上等价信息量
    root = vars_.get("workspace_path") or ""
    try:
        mem = memory_context(root, conv_name)
        vars_["external_memory_context"] = json.dumps(
            mem, ensure_ascii=False, separators=(",", ":"))
        vars_["enable_core_memory"] = bool(mem.get("enabled"))
    except Exception:
        pass
    try:
        repo = repo_context(root)
        _parts = []
        # ① 壳规则 + 真实 shell：模型最常翻车的地方（PowerShell 语法/转义）
        _parts.append(chr(10).join([
            "Shell actually used by this client: %s" % _shell_of(msgs),
            "Shell rules:",
            "  - POSIX commands only (ls/find/grep/cat/rm), no PowerShell cmdlets.",
            "  - Prefer the dedicated tools (read/write/glob/grep) over shell.",
            "  - Never inline Python/JS in double-quoted shell strings; write a",
            "    temp script with the write tool, then run it.",
        ]))
        # ② 技能清单：客户端把技能写在 system 里，换会话后会丢，这里每轮都给
        try:
            _sk = skills_of(msgs)
            if _sk:
                _parts.append("Available skills (call the `skill` tool with the id):"
                              + chr(10)
                              + chr(10).join("  - %s: %s" % (x["id"], x["desc"][:60])
                                             for x in _sk))
        except Exception:
            pass
        # ③ 仓库地图（有就加）
        if repo.get("context"):
            _parts.append(repo["context"])
        vars_["environment_context"] = chr(10).join(_parts)
        if repo.get("runtime"):
            vars_["runtime_environment_context"] = repo["runtime"]
    except Exception:
        pass
    rc["variables"] = json.dumps(vars_, ensure_ascii=False)
    if not isinstance(rc.get("references"), dict):
        rc["references"] = {}
    body["render_context"] = rc
    body["extra_config"] = align_extra_config(body.get("extra_config"))
    body["client_context"] = fill_client_context(body.get("client_context"), msgs)
    # session_type：模板里是抓包时的 side_chat，而 3.4.32 原生 Solo 的枚举是
    # solo_agent / builder_v3 / chat_v3 / code_reviewer…（harness.dll 明文可见）。
    # 服务端按 session_type 选 execution_profile，所以这一项可能决定「用哪套
    # 系统提示」。默认不动（保持现网已验证可用的值），可用环境变量做 A/B：
    #   TRAE_SESSION_TYPE=solo_agent  → 试原生 Solo 档案
    st = (os.environ.get("TRAE_SESSION_TYPE") or "").strip()
    if st:
        body["session_type"] = st
    body["_align"] = ALIGN_VERSION     # 出站日志里能一眼看出打过补丁
    _probe(root, conv_name, len(msgs or []))
    return body