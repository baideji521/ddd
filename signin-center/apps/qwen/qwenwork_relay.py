# -*- coding: utf-8 -*-
"""千问办公 → 本地 OpenAI 兼容中转。

## 架构

    OpenCode / 任何 OpenAI 客户端
              │  (http://127.0.0.1:8470/v1)
              ▼
        qwenwork_relay.py          ← 本文件
              │  换成上游需要的凭据
              ▼
      https://maas.xiaoluozi.cn/v1/chat/completions

## 凭据来源

按优先级自动挑选（见 `pick_token()`）：
  1. 环境变量 QWENWORK_TOKEN（手动指定，最高优先）
  2. auth-v2.dat 里的 OAuth token
  3. device_token（用 refreshToken 现换）

## 支持的接口

    GET  /v1/models                 模型列表
    POST /v1/chat/completions       对话（支持 stream）
    GET  /healthz                   健康检查（含余额）

## 启动

    python qwenwork_relay.py                 # 默认 127.0.0.1:8470
    python qwenwork_relay.py --port 8470
    python qwenwork_relay.py --list          # 打印模型后退出
"""

import argparse
import json
import os
import sys
import threading
import time
import urllib.error


def bj_str(fmt: str, t=None) -> str:
    """按北京时间(UTC+8)格式化，不依赖系统时区。

    2026-12-18: 系统时区曾被临时改到 UTC-5，进程锁死旧时区导致日志慢 13h。
    日志/文件名统一走这里，避免重蹈覆辙（业务调度仍用本地 time）。
    """
    return time.strftime(fmt, time.gmtime((time.time() if t is None else t) + 8 * 3600))
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import qwenwork_auth as A
import qwenwork_poja as POJA

try:
    import qwenwork_pool as POOL
except Exception:
    POOL = None

try:
    import qwenwork_accounts as ACC
except Exception:
    ACC = None

HERE = os.path.dirname(os.path.abspath(__file__))

# 上游推理网关（从客户端 asar 里确认）
UPSTREAM = os.environ.get("QWENWORK_MAAS_BASE", "https://maas.xiaoluozi.cn").rstrip("/")
CHAT_PATH = "/v1/chat/completions"

# 可用模型（2026-12-10 实测 200，其余一律 404）
# 注：claude-sonnet-4.5 / opus-4.5 / haiku-4.5 返回 403 permission_denied
#     —— 模型存在但当前账号无权使用，故不列入。
# 注：千问自家模型命名**没有连字符**（qwen4-max / qwen3.8-max），
#     写成 qwen-4-max 会 404。
MODELS = [
    # 客户端「标准」档（实测不扣积分）与「高级」档
    # ctx 对齐客户端默认档：flash/pro 客户端 context_config 默认 1M
    # （可选 200K/400K/1M，1M 为 is_default），2026-12-14 从 catalog 日志确认。
    {"id": "flash",               "name": "标准（会员限免）",    "ctx": 1000000},
    {"id": "pro",                 "name": "高级",              "ctx": 1000000},
    # 千问系列
    {"id": "qwen4-max",           "name": "Qwen4-Max",            "ctx": 1000000},
    {"id": "qwen3.8-max",         "name": "Qwen3.8-Max",          "ctx": 1000000},
    {"id": "qwen3.8-max-preview", "name": "Qwen3.8-Max-Preview",  "ctx": 1000000},
    {"id": "qwen3.8-flash",       "name": "Qwen3.8-Flash",        "ctx": 1000000},
    {"id": "qwen3.7-plus",        "name": "Qwen3.7-Plus",         "ctx": 200000},
    # DeepSeek 系列
    {"id": "deepseek-flash",      "name": "DeepSeek-Flash",       "ctx": 200000},
    {"id": "deepseek-v4-pro",     "name": "DeepSeek-V4-Pro",      "ctx": 200000},
    {"id": "deepseek-v4-flash",   "name": "DeepSeek-V4-Flash",    "ctx": 200000},
    {"id": "deepseek-v4.1-flash", "name": "DeepSeek-V4.1-Flash",  "ctx": 1000000},
    # GLM 系列
    {"id": "glm-5.2",             "name": "GLM-5.2",              "ctx": 1000000},
    {"id": "glm-5.3",             "name": "GLM-5.3",              "ctx": 1000000},
    {"id": "glm-5.3-flash",       "name": "GLM-5.3-Flash",        "ctx": 1000000},
    {"id": "glm-5.4",             "name": "GLM-5.4",              "ctx": 1000000},
    # MiniMax 系列
    {"id": "minimax-m4",          "name": "MiniMax-M4",           "ctx": 1000000},
    {"id": "minimax-m3.1-flash",  "name": "MiniMax-M3.1-Flash",   "ctx": 1000000},
    # Step / Ling / Kimi
    {"id": "step-5",              "name": "Step-5",               "ctx": 200000},
    {"id": "ling-3.1-flash",      "name": "Ling-3.1-Flash",       "ctx": 200000},
    {"id": "kimi-k3.1-pro",       "name": "Kimi-K3.1-Pro",        "ctx": 200000},
]
DEFAULT_MODEL = "deepseek-flash"

_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_log_lock = threading.Lock()
LOG_DIR = os.path.join(HERE, "logs")
LOG_KEEP_DAYS = int(os.environ.get("QWENWORK_LOG_KEEP_DAYS") or 3)

# flash（客户端「标准（会员限免）」）实测限 4 次/分钟，超了上游直接 429。
# 这里自己计数，超了就静默换成 pro，客户端不会报错。
# ── 标准模式必须关掉思考（2026-12-13 用户明确要求）──
# 千问办公「标准模式」是会员限免（计费系数 0.0×），但**一旦开思考就转为收费**。
# 所以凡是走免费档的模型，一律强制关思考；用户就算在客户端选了思考强度，
# 也不让它传上去 —— 省下的不是几毛钱，是"本来免费却莫名扣积分"。
THINKING_FREE_MODELS = {m.strip() for m in (
    os.environ.get("QWENWORK_FREE_MODELS") or "flash").split(",") if m.strip()}
# 关思考的三套写法一起发：不同上游版本认不同的字段，多发给无关字段会被忽略
THINKING_OFF_KEYS = ("enable_thinking", "enableThinking", "thinking_budget")
FORCE_NO_THINKING = (os.environ.get("QWENWORK_FORCE_NO_THINKING") or "1") != "0"
# 免费档（标准模式）里，哪些 effort 值才算"用户明确要思考"。
# 客户端（Cherry）会带默认 effort=high，如果把它也当"要思考"，
# 用户什么都没选就被计费了。所以只有那些**明显更强**的档才算：
#   none/low/medium/high  → 视为未明确要求 → 关思考（免费）
#   xhigh/max/extra_high  → 用户主动调高了 → 真开思考（会计费，日志留痕）
FREE_THINK_EFFORTS = {x.strip().lower() for x in (
    os.environ.get("QWENWORK_FREE_THINK_EFFORTS")
    or "xhigh,max,extra_high,extra-high,x-high,highest").split(",") if x.strip()}

FLASH_RPM = int(os.environ.get("QWENWORK_FLASH_RPM") or 0)
FLASH_FALLBACK = os.environ.get("QWENWORK_FLASH_FALLBACK") or "pro"

# ── 标准模型（flash）专用：上游 402 insufficient_quota / 429 直接无视、原地重发 ──
# 2026-12-14 用户要求：标准模型遇到这两种错就「不理他，重新进行访问」。
# 免费档的额度/限流抖动常常几秒就恢复，没必要把错误抛给客户端。
# 仅限 flash：pro 等模型的 402 通常是真的余额不足，重发只会让用户多等。
FLASH_RETRY = int(os.environ.get("QWENWORK_FLASH_RETRY") or 3)
FLASH_RETRY_DELAY = float(os.environ.get("QWENWORK_FLASH_RETRY_DELAY") or 2.0)
_flash_lock = threading.Lock()
_flash_swapped: list = [None]
_flash_hits = []


def flash_guard(model: str) -> str:
    """返回实际要用的模型：flash 超额就换 fallback。

    2026-12-13 修：以前超额就硬换 pro，但 pro 在个人基础版账号上
    经常余额不足（402/429），客户端只看到「AI 返回的内容格式无效」
    或干脆空白 —— 用户完全不知道是被自动换模型了。
    现在把「换过模型」这件事记下来，由调用方在响应里明确告知；
    并且允许用 QWENWORK_FLASH_FALLBACK= （空）关掉这个自动切换。
    """
    # FLASH_RPM<=0 表示关掉自动换模型：宁可让客户端看到真实的 429，
    # 也不要偷偷换成收费的 pro（那条路会直接扣积分）。
    if model != "flash" or not FLASH_FALLBACK or FLASH_RPM <= 0:
        return model
    now = time.time()
    with _flash_lock:
        _flash_hits[:] = [t for t in _flash_hits if now - t < 60]
        if len(_flash_hits) >= FLASH_RPM:
            log("flash 已达 %d 次/分钟 → 本次改用 %s（若上游余额不足会报 402）"
                % (FLASH_RPM, FLASH_FALLBACK))
            _flash_swapped[0] = (model, FLASH_FALLBACK, now)
            return FLASH_FALLBACK
        _flash_hits.append(now)
        _flash_swapped[0] = None
        return "flash"


def log(msg: str) -> None:
    line = "%s %s" % (bj_str("%Y-%m-%d %H:%M:%S"), msg)
    # stdout 常被挂件接成 DEVNULL，Windows 默认 cp1252/gbk 编不了中文，
    # 12-16 凌晨 456 次 UnicodeEncodeError 就崩在这里；文件日志已是 utf-8，
    # print 只为控制台可见性：编不了就跳过，绝不让日志拖垮中转。
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        day = bj_str("%Y-%m-%d")
        with _log_lock, open(os.path.join(LOG_DIR, "relay-%s.log" % day), "a",
                             encoding="utf-8") as f:
            f.write(line + "\n")
        # 顺手清掉过期日志
        cutoff = time.time() - LOG_KEEP_DAYS * 86400
        for n in os.listdir(LOG_DIR):
            if not n.startswith("relay-"):
                continue
            p = os.path.join(LOG_DIR, n)
            try:
                if os.path.getmtime(p) < cutoff:
                    os.remove(p)
            except OSError:
                pass
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 用量统计（对齐 WorkBuddy 挂件的「今日 / 本月消耗」）
# ---------------------------------------------------------------------------
USAGE_FILE = os.path.join(HERE, "data", "usage.json")


def _usage_load() -> dict:
    try:
        with open(USAGE_FILE, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def record_usage(model: str, account: str, usage: dict) -> None:
    """记一次调用的 token 用量，按天累计到 data/usage.json。"""
    if not isinstance(usage, dict):
        return
    pt = int(usage.get("prompt_tokens") or 0)
    ct = int(usage.get("completion_tokens") or 0)
    tt = int(usage.get("total_tokens") or (pt + ct))
    if tt <= 0:
        return
    day = bj_str("%Y-%m-%d")
    with _log_lock:
        doc = _usage_load()
        days = doc.setdefault("days", {})
        d = days.setdefault(day, {"tokens": 0, "prompt": 0, "completion": 0,
                                  "calls": 0, "models": {}, "accounts": {},
                                  "pairs": {}})
        if "pairs" not in d:      # 兼容旧数据
            d["pairs"] = {}
        d["tokens"] += tt
        d["prompt"] += pt
        d["completion"] += ct
        d["calls"] += 1
        for key, bucket in ((model, d["models"]), (account, d["accounts"])):
            if key:
                row = bucket.setdefault(key, {"tokens": 0, "calls": 0})
                row["tokens"] += tt
                row["calls"] += 1
        # 账号×模型明细（额度窗口按模型展开用）
        if model and account:
            pair_key = "%s@%s" % (account, model)
            prow = d["pairs"].setdefault(
                pair_key, {"tokens": 0, "calls": 0, "prompt": 0, "completion": 0})
            prow["tokens"] += tt
            prow["calls"] += 1
            prow["prompt"] += pt
            prow["completion"] += ct
        try:
            os.makedirs(os.path.dirname(USAGE_FILE), exist_ok=True)
            tmp = USAGE_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False)
            os.replace(tmp, USAGE_FILE)
        except Exception:
            pass


def usage_summary() -> dict:
    days = _usage_load().get("days") or {}
    today = days.get(bj_str("%Y-%m-%d")) or {}
    mk = bj_str("%Y-%m")
    m_tok = m_calls = 0
    for k, v in days.items():
        if k.startswith(mk):
            m_tok += int(v.get("tokens") or 0)
            m_calls += int(v.get("calls") or 0)
    return {
        "today": {"tokens": today.get("tokens", 0), "calls": today.get("calls", 0),
                  "prompt": today.get("prompt", 0),
                  "completion": today.get("completion", 0),
                  "models": today.get("models") or {},
                  "accounts": today.get("accounts") or {},
                  "pairs": today.get("pairs") or {}},
        "month": {"tokens": m_tok, "calls": m_calls},
        "days": sorted(days.keys())[-14:],
    }


# ---------------------------------------------------------------------------
# 凭据
# ---------------------------------------------------------------------------
_TOKEN_CACHE = {"tok": None, "at": 0.0, "kind": ""}
_TOKEN_TTL = 600

# maas token 缓存（按账号分开，签发出来的）
_MAAS_CACHE = {}          # account -> {"tok","at","ttl","base"}
_DEFAULT_ACCOUNT = ""     # 空串表示「当前登录的账号」
MINT_PATH = "/api/desktop-sessions"


def resolve_account(account: str):
    """把账号名解析成凭据 dict。

    account 为空 = 用客户端当前登录的凭据（auth-v2.dat）；
    否则用 accounts/ 里的快照。
    """
    account = (account or "").strip()
    if not account:
        return A.load_identity()
    if ACC is None:
        raise RuntimeError("没有 qwenwork_accounts 模块，无法按账号取凭据")
    entry = ACC.find_account(account)
    if not entry:
        raise RuntimeError("没有账号「%s」" % account)
    ident = ACC.load_account_identity(entry)
    # 快照的 auth 目录可能已失效，端点仍用当前安装的
    try:
        cur = A.load_identity()
        ident["endpoints"] = cur.get("endpoints") or ident.get("endpoints")
    except Exception:
        pass
    return ident


def mint_maas_token(account: str = "", force=False) -> tuple:
    """签发 maas token（这才是 maas 网关认的凭据）。

    协议（从客户端 asar 逆向）：
        POST {apiOrigin}/api/desktop-sessions
        Authorization: Bearer <OAuth token>
        {"session_id": "<uuid>"}
        → {"access_token": ..., "base_url": ..., "ttl_ms": ..., "session_id": ...}
    """
    key = (account or "").strip()
    now = time.time()
    slot = _MAAS_CACHE.get(key)
    if not force and slot and now - slot["at"] < slot["ttl"]:
        return slot["tok"], slot["base"]

    ident = resolve_account(key)
    ep = A.endpoints(ident)
    code, body = A.http_json(
        ep["api"] + MINT_PATH,
        {"Authorization": "Bearer " + ident["token"],
         "Content-Type": "application/json",
         "Accept": "application/json",
         "User-Agent": "QwenWorkCN/2.5.1"},
        "POST", {"session_id": str(uuid.uuid4())})

    if code not in (200, 201) or not isinstance(body, dict):
        raise RuntimeError("签发 maas token 失败 HTTP %s: %s" % (code, str(body)[:200]))

    tok = body.get("access_token")
    if not tok:
        raise RuntimeError("签发响应里没有 access_token")

    ttl_ms = body.get("ttl_ms")
    ttl = max(60, int(ttl_ms) // 1000 - 60) if ttl_ms else 3000
    base = (body.get("base_url") or UPSTREAM).rstrip("/")

    _MAAS_CACHE[key] = {"tok": tok, "at": now, "ttl": ttl, "base": base}
    log("签发 maas token 成功（账号=%s, ttl=%ds, base=%s）"
        % (key or "当前", ttl, base))
    return tok, base


def pick_token(account: str = "", force=False) -> tuple:
    """返回 (maas_token, base_url)。带缓存，自动续签。"""
    env = (os.environ.get("QWENWORK_MAAS_TOKEN") or "").strip()
    if env:
        base = (os.environ.get("QWENWORK_MAAS_BASE") or UPSTREAM).rstrip("/")
        return env, base
    return mint_maas_token(account, force)


def upstream_headers(token: str) -> dict:
    return {
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "QwenWorkCN/2.5.1",
        "X-QwenWork-Version": "2.5.1",
        "X-QwenWork-Platform": "win32",
        "X-QwenWork-Arch": "x64",
        "X-QwenWork-Channel": "stable",
        "X-QwenWork-App-Mode": "cloud",
    }


# ---------------------------------------------------------------------------
# 上游调用
# ---------------------------------------------------------------------------
def apply_poja(body: dict, account: str) -> dict:
    """把该账号的破甲档位文案作为 system 消息注入到最前面。"""
    text = ""
    try:
        text = POJA.inject_text(account)
    except Exception as e:
        log("破甲读取失败：%r" % e)
        return body
    if not text:
        return body

    msgs = list(body.get("messages") or [])
    # 已经有同一条就不重复注入（避免多轮叠加）
    for m in msgs[:2]:
        if m.get("role") == "system" and m.get("content") == text:
            return body

    body = dict(body)
    if msgs and msgs[0].get("role") == "system":
        # 合并到已有 system 前面，保持用户自己的 system 也生效
        merged = text + "\n\n" + (msgs[0].get("content") or "")
        msgs[0] = dict(msgs[0], content=merged)
    else:
        msgs.insert(0, {"role": "system", "content": text})
    body["messages"] = msgs
    return body


def _flash_quota_or_limited(code: int, text: str) -> bool:
    """判断这次上游失败是否属于「标准模型可以无视、直接重打」的那类。"""
    low = (text or "").lower()
    if code == 429:
        return True
    if code == 402:
        return ("insufficient_quota" in low or "quota" in low
                or "insufficient balance" in low or "balance_insufficient" in low)
    return False


def call_upstream_flash_retry(payload: dict, stream: bool, account: str = ""):
    """调用上游；**仅当模型是 flash（标准）时**，402/429 原地重发几次。

    返回 (code, headers, resp, detail)：
        code == 200 → detail 为空串，resp 是还没读过的原生响应；
        code != 200 → 错误体已被读走，原文放在 detail 里（调用方直接用）。
    非 flash 的模型只调用一次，行为与以前完全一致。
    """
    model = str((payload or {}).get("model") or "")
    is_std = (model == "flash")
    total = max(1, FLASH_RETRY + 1) if is_std else 1
    code, hdrs, resp, detail = -1, {}, None, ""
    for i in range(total):
        code, hdrs, resp = call_upstream(payload, stream, account)
        if code == 200:
            return code, hdrs, resp, ""
        try:
            detail = (resp.read().decode("utf-8", "replace")
                      if hasattr(resp, "read") else str(resp))
        except Exception:
            detail = str(resp)
        if not is_std or not _flash_quota_or_limited(code, detail) or i >= total - 1:
            break
        delay = FLASH_RETRY_DELAY * (i + 1)
        log("标准模型 flash 上游 %s（%s）→ 不理它，%.1fs 后原地重发（第 %d/%d 次）"
            % (code, (detail or "").strip()[:80], delay, i + 1, total - 1))
        time.sleep(delay)
    return code, hdrs, resp, detail


# 防御性剔除回传的思考草稿（与 WorkBuddy 中转 WB_STRIP_REASONING 对齐）。
# 千问是无状态透传，正常情况下 Cherry 不会回传 reasoning_content；这里只是
# 保险：万一哪天客户端/其它工具把上轮思考发回来，长会话会撞爆上游上下文。
# 只删 assistant 的 reasoning_content/reasoning，保留 content + tool_calls，
# 不影响记忆与跨模型切换。默认开，QWENWORK_STRIP_REASONING=0 可关。
_STRIP_REASONING = os.environ.get("QWENWORK_STRIP_REASONING", "1") not in ("0", "false", "False")


def strip_reasoning(body: dict) -> None:
    """就地剔除入站 assistant 消息里的思考草稿（纯思考无正文的轮次保留）。"""
    if not _STRIP_REASONING:
        return
    msgs = body.get("messages")
    if not isinstance(msgs, list):
        return
    for m in msgs:
        if isinstance(m, dict) and m.get("role") == "assistant":
            has_text = bool(str(m.get("content") or "").strip()) or bool(m.get("tool_calls"))
            if has_text:
                m.pop("reasoning_content", None)
                m.pop("reasoning", None)


def call_upstream(payload: dict, stream: bool, account: str = ""):
    """调用上游，返回 (status, headers, file-like body)。"""
    token, base = pick_token(account)
    body = dict(payload)
    body.setdefault("model", DEFAULT_MODEL)
    strip_reasoning(body)
    body = apply_poja(body, account)
    if stream:
        body["stream"] = True

    # 标准模式（免费档）的思考：**档位保留，默认关**。
    #
    # 2026-12-13 用户的准确说法：「标准模式有思考档」，但要「关思考模式，
    # 不关就收费了」。所以不能替用户把选项删掉，真正要做的是两件事：
    #   1) 客户端没明确要思考时，明确下发 enable_thinking=false
    #      （不发的话上游按"默认开启"走 → 偷偷计费）；
    #   2) 用户主动选了思考（effort 不是 none/off/空），就尊重，
    #      原样放行，只留一行日志说明这次会消耗积分。
    if str(body.get("model") or "") in THINKING_FREE_MODELS:
        eff = str(body.get("reasoning_effort")
                  or body.get("reasoningEffort")
                  or (body.get("reasoning") or "")
                  or "").strip().lower()
        # 只有明确调到更高档才算"要思考"（见 FREE_THINK_EFFORTS 的说明）
        want_think = eff in FREE_THINK_EFFORTS
        if FORCE_NO_THINKING and not want_think:
            for k in ("reasoning_effort", "reasoningEffort", "reasoning"):
                body.pop(k, None)
            body["enable_thinking"] = False
            body["thinking_budget"] = 0
            # 有些上游把开关放在 chat_template_kwargs 里，两边都给
            body["chat_template_kwargs"] = {"enable_thinking": False}
            log("标准模式思考=关 model=%s（免费档，不下发思考就不扣积分）"
                % body.get("model"))
        elif want_think:
            body["enable_thinking"] = True
            body.pop("thinking_budget", None)
            log("标准模式思考=开 model=%s effort=%s（你主动调到该档；"
                "标准模式开思考会按用量计费）" % (body.get("model"), eff))
        else:
            # effort 是 low/medium/high 这类默认档：按"未明确要求"处理，明确关掉
            for k in ("reasoning_effort", "reasoningEffort", "reasoning"):
                body.pop(k, None)
            body["enable_thinking"] = False
            body["thinking_budget"] = 0
            body["chat_template_kwargs"] = {"enable_thinking": False}
            log("标准模式思考=关 model=%s（effort=%s 属默认档，不算主动要思考）"
                % (body.get("model"), eff or "-"))

    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(base + CHAT_PATH, data=data,
                                 headers=upstream_headers(token), method="POST")
    lvl = ""
    try:
        lvl = POJA.level_of(account) or "off"
    except Exception:
        pass
    log("→ 上游 %s model=%s stream=%s 账号=%s 破甲=%s"
        % (base, body.get("model"), stream, account or "当前", lvl))
    try:
        resp = _NO_PROXY.open(req, timeout=300)
        return resp.status, resp.headers, resp
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e
    except Exception as e:
        return -1, {}, e


# ---------------------------------------------------------------------------
# HTTP 服务
# ---------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "QwenWorkRelay/1.0"

    def log_message(self, fmt, *args):
        pass  # 用我们自己的 log

    # ---- 工具 ----
    def _json(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # 探活/界面等不及先断了，属于正常现象，不当成错误
            self.close_connection = True

    def handle_one_request(self):
        # 客户端中途断开时 http.server 会抛 ConnectionError，
        # 不拦会把整个 traceback 打进 stderr（曾涨到 594KB）
        try:
            return super().handle_one_request()
        except (ConnectionError, TimeoutError):
            self.close_connection = True

    def _err(self, code, msg, kind="api_error"):
        self._json(code, {"error": {"message": msg, "type": kind, "code": code}})

    # ---- GET ----
    def do_GET(self):
        path = self.path.split("?")[0]

        if path in ("/live", "/ping"):
            # 极轻：只证明进程活着。看门狗用它，
            # 这样中转在转发流式回答时也不会被自己的健康检查拖超时。
            return self._json(200, {"ok": True, "upstream": UPSTREAM,
                                    "models": len(MODELS)})

        if path == "/healthz":
            # 完整自检：慢（会联网查余额），只给人工/诊断用。
            # ok 只代表“中转本身能响应”；余额等附加项失败单独放 warn。
            info = {"ok": True, "upstream": UPSTREAM, "models": len(MODELS)}
            warn = []
            try:
                ident = A.load_identity()
                info["user"] = (ident.get("user") or {}).get("name")
                info["tier"] = (ident.get("user") or {}).get("tier")
                bal = A.query_balance(ident)
                if bal.get("ok"):
                    info["balance"] = bal["balance"]
                else:
                    warn.append("balance: %s" % (bal.get("error")
                                                  or bal.get("status") or "failed"))
                tok, base = pick_token("")
                info["maas_base"] = base
                slot = _MAAS_CACHE.get("") or {}
                if slot:
                    info["maas_token_ttl"] = max(
                        0, int(slot["ttl"] - (time.time() - slot["at"])))
                # 破甲状态
                pj = {}
                for name, lv in (POJA.load_map() or {}).items():
                    txt = POJA.read_level_text(lv)
                    pj[name] = {"level": lv, "chars": len(txt)}
                info["poja"] = pj
                info["usage"] = usage_summary()["today"]
            except Exception as e:
                warn.append("probe: %s" % (str(e)[:200],))
            if warn:
                info["warn"] = warn
            return self._json(200, info)

        if path in ("/usage", "/v1/usage"):
            return self._json(200, usage_summary())

        if path in ("/v1/models", "/models"):
            data = [{
                "id": m["id"],
                "object": "model",
                "created": int(time.time()),
                "owned_by": "qwenwork",
                "context_length": m["ctx"],
                "name": m["name"],
            } for m in MODELS]
            # 2026-12-15：把轮询模型也列出来（否则客户端看不到）
            try:
                _pc = POOL.load_config()
                if _pc.get("enabled"):
                    _by = {m["id"]: m for m in MODELS}
                    for _mid in (_pc.get("models") or []):
                        _mm = _by.get(_mid) or {}
                        data.append({
                            "id": POOL.display_name(_mid),
                            "object": "model",
                            "created": int(time.time()),
                            "owned_by": "qwenwork-pool",
                            "context_length": _mm.get("ctx", 960000),
                            "name": POOL.display_name(_mid),
                        })
            except Exception:
                pass
            return self._json(200, {"object": "list", "data": data})

        self._err(404, "no route " + path, "not_found")

    # ---- POST ----
    def do_POST(self):
        path = self.path.split("?")[0]
        if path not in ("/v1/chat/completions", "/chat/completions"):
            return self._err(404, "no route " + path, "not_found")

        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b"{}"
            body = json.loads(raw or b"{}")
        except Exception as e:
            return self._err(400, "bad json: %r" % e, "invalid_request_error")

        # ── 轮询模型：模型名形如「轮询模型_qwen4-max」 ──
        pool_model = ""
        requested = str(body.get("model") or "")
        if POOL is not None and POOL.is_pool_model(requested):
            pool_model = POOL.pool_model_base(requested)
            body = dict(body)
            body["model"] = pool_model       # 实际请求的真模型
            pcfg = POOL.load_config()
            order = POOL.effective_order(pcfg)
            log("轮询模型 %s -> 账号池 %s" % (pool_model, ",".join(order)))

        # 非轮询：沿用原逻辑（apiKey 指定账号 / flash 限流保护）
        if not pool_model:
            acct_hint = self._account_of()
            real_model = flash_guard(requested)
            if real_model != requested:
                body = dict(body)
                body["model"] = real_model
            # flash（标准）的 402 insufficient_quota / 429 会在这里自动原地重发，
            # 其它模型仍然只打一次 —— 重发逻辑封在函数里，不影响别的模型。
            code, hdrs, resp, detail = call_upstream_flash_retry(
                body, bool(body.get("stream")), acct_hint)
            # 上游非 200 绝不能当成功转发：以前这里不看 code，
            # 402 余额不足的裸 JSON 被当成"流"原样吐给客户端，
            # Cherry 只看到一段不认识的 JSON，界面就是一片空白，
            # 用户完全不知道是余额问题。错误体已在上面读好，这里翻成人话。
            if code != 200:
                log("← 上游 %s（非流式路径）: %s" % (code, detail[:200]))
                low = detail.lower()
                if "insufficient balance" in low or "balance_insufficient" in low                         or "quota" in low or code == 402:
                    sw = _flash_swapped[0]
                    extra = ""
                    if sw:
                        extra = ("（原因：flash 每分钟限 %d 次，本次已自动改用 %s，"
                                 "而 %s 余额不足。设 QWENWORK_FLASH_FALLBACK= 可关掉自动切换，"
                                 "或直接选 flash 以外的模型。）"
                                 % (FLASH_RPM, sw[1], sw[1]))
                    return self._err(
                        402,
                        "千问账号「%s」余额不足（上游 %s）%s"
                        % (acct_hint or "当前", code, extra),
                        "insufficient_quota")
                if code == 401 or code == 403:
                    return self._err(
                        401,
                        "千问账号「%s」凭据失效（上游 %s）。"
                        "重新登录一次客户端即可。" % (acct_hint or "当前", code),
                        "invalid_credentials")
                return self._json(code, {"error": {
                    "message": detail[:800] or ("上游返回 %s" % code),
                    "type": "upstream_error", "code": code}})
            return self._send_upstream(code, resp, body.get("model") or "",
                                       acct_hint, bool(body.get("stream")))

        # ── 轮询：遍历账号，429/402 换号，全跑完就停 ──
        stream = bool(body.get("stream"))
        max_rounds = max(1, len(order) + 1)
        tried = set()
        for _round in range(max_rounds):
            sel = POOL.pick(pool_model, pcfg, order)
            acc = sel.get("account")
            if not acc:
                return self._err(
                    402,
                    "「%s」今天所有账号都已跑完（%d 个）。每天 08:00 自动重置。"
                    % (POOL.display_name(pool_model), len(order)),
                    "insufficient_quota")
            # 同一账号避免重复试
            if acc in tried and _round > 0:
                break
            tried.add(acc)
            log("轮询 %s -> 账号 %s（%d/%d）"
                % (pool_model, acc, sel["used"], sel["limit"]))

            code, hdrs, resp = call_upstream(body, stream, acc)
            if code == 200:
                POOL.record_success(pool_model, acc, pcfg, order)
                return self._send_upstream(200, resp, pool_model, acc, stream)

            # 上游错误：读错误体
            try:
                detail = resp.read().decode("utf-8", "replace") if hasattr(resp, "read") else str(resp)
            except Exception:
                detail = str(resp)

            if code in (402, 429) or "insufficient" in detail.lower() \
                    or "quota" in detail.lower() or '"code":6004' in detail:
                # 上游额度/限流 → 标记这个号，换下一个（不换模型）
                log("[上游限额] %s %s：%s -> 换下一个账号"
                    % (acc, pool_model, detail[:90]))
                POOL.mark_exhausted(pool_model, acc, detail[:160], pcfg, order)
                continue

            # 其他错误：原样转出去
            log("← 上游 %s: %s" % (code, detail[:200]))
            return self._json(code if code > 0 else 502,
                              {"error": {"message": detail[:1000],
                                         "type": "upstream_error", "code": code}})

        return self._err(
            402,
            "「%s」今天所有账号都已跑完（%d 个）。每天 08:00 自动重置。"
            % (POOL.display_name(pool_model), len(order)),
            "insufficient_quota")

    def _send_upstream(self, code, resp, model: str, account: str, want_stream: bool = False):
        """把上游 200 响应转给下游（按 stream 选择流式/非流式）。"""
        if want_stream:
            return self._relay_stream(resp, model, account)
        return self._relay_json(resp, model, account)

    def _account_of(self) -> str:
        """从 Authorization: Bearer acct<账号> 里取账号名。

        兼容三种写法：
            Bearer acct6309   → 6309
            Bearer 6309       → 6309
            Bearer qwqwork-local / 其它 → 空（用当前登录账号）
        """
        h = (self.headers.get("Authorization") or "").strip()
        if not h:
            return ""
        tok = h[7:].strip() if h.lower().startswith("bearer ") else h
        if not tok or tok in ("qwqwork-local", "sk-local", "none"):
            return ""
        if tok.startswith("acct"):
            tok = tok[4:]
        # QQ/HTTP 头只允许 latin-1，中文账号名先按百分号编码解一次
        try:
            from urllib.parse import unquote
            tok = unquote(tok)
        except Exception:
            pass
        try:
            if ACC is not None and ACC.find_account(tok):
                return tok
        except Exception:
            pass
        return ""

    def _relay_json(self, resp, model="", account=""):
        try:
            raw = resp.read()
        except Exception as e:
            return self._err(502, "read upstream failed: %r" % e)
        # 兼容：上游若返回 SSE 但客户端要 json，这里做一次聚合
        text = raw.decode("utf-8", "replace")
        if text.lstrip().startswith("data:"):
            agg = self._aggregate_sse(text)
            record_usage(model, account, agg.get("usage") or {})
            return self._json(200, agg)
        try:
            record_usage(model, account, (json.loads(text) or {}).get("usage") or {})
        except Exception:
            pass
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _relay_stream(self, resp, model="", account=""):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        tail = b""
        # 流式首包可能根本不是 SSE（上游错误时回裸 JSON）。记下开头若干字节，
        # 结束时要据此判断：没吐过任何 data: 帧就等于客户端什么也没收到。
        head = b""
        saw_data = False
        saw_finish = False
        try:
            while True:
                chunk = resp.read(4096)
                if not chunk:
                    break
                if len(head) < 4096:
                    head += chunk[:4096 - len(head)]
                if b"data:" in chunk:
                    saw_data = True
                if b"finish_reason" in chunk and b'"finish_reason":null' not in chunk:
                    saw_finish = True
                tail = (tail + chunk)[-65536:]   # 只留尾部，够抓 usage
                self._chunk(chunk)
            # ── 收尾兜底 ──
            # Cherry/ai-sdk 认「finish_reason 非空 + [DONE]」两个条件；
            # 上游若提前结束（断流/排队超时/错误体），这里补一帧合法的
            # finish_reason=stop 和 [DONE]，否则客户端只看到
            # 「Response stream ended without a finish reason」，
            # 用户以为是格式坏了，实际是上游没给完整流。
            text_head = head.decode("utf-8", "replace").lstrip()
            if not saw_data and text_head.startswith("{"):
                # 上游根本没给 SSE，只给了一段 JSON 错误：翻成人话的 SSE error 帧
                msg = "上游返回错误（%s）" % text_head[:200]
                try:
                    err = json.loads(text_head[:4000]).get("error") or {}
                    c = str(err.get("code") or "")
                    if "balance" in c.lower() or "insufficient" in str(err.get("message") or "").lower():
                        msg = ("千问账号「%s」余额/额度不足（上游 %s）。"
                               "换一个账号或稍后再试。" % (account or "当前", c or "402"))
                except Exception:
                    pass
                log("← 流式路径收到非 SSE 错误体：%s" % text_head[:160])
                self._chunk(("data: " + json.dumps(
                    {"error": {"message": msg, "type": "insufficient_quota"
                               if "余额" in msg else "upstream_error", "code": 402}},
                    ensure_ascii=False) + "\n\n").encode("utf-8"))
                saw_finish = True
            elif not saw_finish:
                if saw_data:
                    log("上游流没有 finish_reason，补一帧 stop 收尾")
                self._chunk(("data: " + json.dumps(
                    {"id": "chatcmpl-relay-end", "object": "chat.completion.chunk",
                     "model": model or DEFAULT_MODEL,
                     "choices": [{"index": 0, "delta": {},
                                  "finish_reason": "stop"}]},
                    ensure_ascii=False) + "\n\n").encode("utf-8"))
            if saw_data or saw_finish:
                self._chunk(b"data: [DONE]\n\n")
            self._chunk(b"")
        except Exception as e:
            # 上游流被切断（IncompleteRead / RemoteProtocolError / 连接重置）：
            # 以前这里只补一个空的 chunked 结束帧，SSE 里却没有 finish_reason
            # 和 [DONE]，客户端会当成「流没结束」报协议错误，已经吐出来的内容
            # 也跟着一起丢掉。现在补一帧合法的 stop + [DONE] 再收尾。
            log("流中断: %r（已收到 data 帧=%s）" % (e, saw_data))
            try:
                if saw_data and not saw_finish:
                    self._chunk(("data: " + json.dumps(
                        {"id": "chatcmpl-relay-end", "object": "chat.completion.chunk",
                         "model": model or DEFAULT_MODEL,
                         "choices": [{"index": 0, "delta": {},
                                      "finish_reason": "stop"}]},
                        ensure_ascii=False) + "\n\n").encode("utf-8"))
                    self._chunk(b"data: [DONE]\n\n")
                    log("↑ 已补 finish_reason=stop + [DONE] 收尾")
            except Exception:
                pass
            try:
                self._chunk(b"")
            except Exception:
                pass
        finally:
            try:
                record_usage(model, account,
                             self._extract_usage(tail.decode("utf-8", "replace")))
            except Exception:
                pass

    @staticmethod
    def _extract_usage(text: str) -> dict:
        """从 SSE 尾部文本里抓最后一个 "usage":{...}。"""
        idx = text.rfind('"usage"')
        if idx < 0:
            return {}
        start = text.find("{", idx)
        if start < 0:
            return {}
        depth = 0
        for j in range(start, min(len(text), start + 2000)):
            ch = text[j]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:j + 1]) or {}
                    except Exception:
                        return {}
        return {}

    def _chunk(self, data: bytes):
        self.wfile.write(b"%X\r\n" % len(data))
        if data:
            self.wfile.write(data)
        self.wfile.write(b"\r\n")
        self.wfile.flush()

    @staticmethod
    def _aggregate_sse(text: str) -> dict:
        """把 SSE 聚合成一个非流式响应（上游只给流时用）。"""
        content, reasoning, model = [], [], DEFAULT_MODEL
        usage = {}
        for line in text.splitlines():
            line = line.strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                obj = json.loads(data)
            except Exception:
                continue
            model = obj.get("model") or model
            usage = obj.get("usage") or usage
            for ch in obj.get("choices") or []:
                d = ch.get("delta") or {}
                if d.get("content"):
                    content.append(d["content"])
                if d.get("reasoning_content"):
                    reasoning.append(d["reasoning_content"])
        msg = {"role": "assistant", "content": "".join(content)}
        if reasoning:
            msg["reasoning_content"] = "".join(reasoning)
        return {
            "id": "chatcmpl-" + uuid.uuid4().hex[:24],
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model,
            "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}],
            "usage": usage or {},
        }


# ---------------------------------------------------------------------------
def start_watchdog(parent_pid: int):
    """父进程（挂件）消失后**不再**自动退出。

    2026-12-14 用户反馈：「重启挂件以后就自动直接断开，为何不尝试重连 10 秒，
    因为就是以后更新挂件一次断一次」。

    根因：以前中转和挂件同生共死（父进程看门狗 + Job Object + aboutToQuit
    三重保险）。而挂件每次升级/重启都会重新拉起一遍，于是中转跟着死一次，
    客户端正在对话的那几秒直接报 500/断开。

    现在中转改为独立存活：挂件重启时只要中转还在就继续用（见
    kill_stale_instances 的保留逻辑），客户端完全感知不到。
    要真正停掉中转，用挂件的「停止中转」或任务管理器即可。
    """
    if parent_pid <= 0:
        return
    log("中转独立运行（父进程 %d 退出后不再跟随退出）" % parent_pid)


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return True
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.restype = wintypes.HANDLE
            k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            code = wintypes.DWORD()
            ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
            k32.CloseHandle(h)
            return bool(ok) and code.value == 259  # STILL_ACTIVE
        except Exception:
            return True
    try:
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def start_source_watchdog(port: int, host: str):
    """源码改了自动重载，**不用手动重启中转**。

    2026-12-14 用户反馈：「如果更新中转不重启怎么生效呢」。

    Python 无法在进程内热替换已加载的模块，所以这里的做法是：
    每 3 秒看一眼 qwenwork_*.py 的 mtime，变了就拉一个新进程接端口，
    自己优雅退出。用 QWENWORK_AUTORELOAD=0 可关掉。
    """
    if (os.environ.get("QWENWORK_AUTORELOAD") or "1") == "0":
        return

    def _sig():
        out = []
        try:
            for n in sorted(os.listdir(HERE)):
                if n.endswith(".py"):
                    try:
                        st = os.stat(os.path.join(HERE, n))
                        out.append((n, st.st_mtime, st.st_size))
                    except OSError:
                        pass
        except OSError:
            pass
        return out

    def _watch():
        base = {n: (m, s) for n, m, s in _sig()}
        while True:
            time.sleep(3)
            cur = {n: (m, s) for n, m, s in _sig()}
            changed = [n for n in cur if base.get(n) != cur[n]]
            if not changed:
                base = cur
                continue
            # 先确认端口真的还是自己在服务（避免多实例时互相踢）
            if not _owns_port(host, port):
                log("源码变更但端口已不由本进程服务，不重复拉起")
                base = cur
                continue
            log("检测到源码变更 %s → 自动重载中转" % ",".join(changed))
            # 握手式交接：新进程绑定端口后写标志，旧进程看到才退出。
            # 以前是「拉起新进程 → 0.4 秒后自己退出」，新进程导入模块要几秒，
            # 中间端口无人监听，客户端当场 ERR_CONNECTION_REFUSED。
            token = "%d-%d" % (int(time.time()), port)
            flag = os.path.join(HERE, ".reload-ready")
            try:
                if os.path.exists(flag):
                    os.remove(flag)
            except OSError:
                pass
            try:
                import subprocess as _sp
                exe = sys.executable or "python"
                env = dict(os.environ)
                env["PYTHONIOENCODING"] = "utf-8"
                env["PYTHONUTF8"] = "1"
                env["QWEN_RELAY_HANDOFF"] = token
                env["QWEN_RELAY_HANDOFF_FILE"] = flag
                _sp.Popen([exe, os.path.abspath(__file__),
                           "--host", host, "--port", str(port)],
                          cwd=HERE, env=env, stdin=_sp.DEVNULL,
                          stdout=_sp.DEVNULL, stderr=_sp.DEVNULL,
                          creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0))
            except Exception as e:
                log("自动重载失败：%r（继续用旧代码）" % e)
                base = cur
                continue
            ok = False
            for _ in range(250):
                time.sleep(0.1)
                try:
                    if os.path.exists(flag):
                        with open(flag, encoding="utf-8") as f:
                            if f.read().strip().endswith(token):
                                ok = True
                                break
                except OSError:
                    pass
            if ok:
                log("新进程已就绪 → 旧进程让位（无空窗交接）")
                os._exit(0)
            log("新进程未就绪（超时）→ 继续用当前进程")
            base = cur

    threading.Thread(target=_watch, name="qwen-autoreload", daemon=True).start()


def _owns_port(host: str, port: int) -> bool:
    """端口还能连上就算活着（不区分是否自己，多实例场景下不抢）。"""
    import socket as _s
    try:
        with _s.create_connection(("127.0.0.1" if host in ("0.0.0.0", "") else host,
                                   int(port)), timeout=0.6):
            return True
    except Exception:
        return False


def main():
    # 兜底：一进来就把 stdout/stderr 强制 UTF-8。拉起方加 env 是第一道保险，
    # 但旧版拉起代码（或手动启动）没有 env，Windows 下默认 cp1252/gbk，
    # 任何一条中文日志都会打崩中转；reconfigure 失败说明流不可用，忽略即可。
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8470)
    ap.add_argument("--parent-pid", type=int, default=0,
                    help="父进程 PID；父进程消失时自动退出（挂件同生共死）")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()

    if args.list:
        for m in MODELS:
            print("%-22s %-24s ctx=%d" % (m["id"], m["name"], m["ctx"]))
        return 0

    # 父进程守护：挂件一死，中转自己退
    if args.parent_pid:
        start_watchdog(args.parent_pid)

    # 启动自检
    try:
        ident = A.load_identity()
        u = ident.get("user") or {}
        log("当前账号 %s（%s）" % (u.get("name"), u.get("tier")))
        bal = A.query_balance(ident)
        if bal.get("ok"):
            log("余额 %.2f" % bal["balance"])
        tok, base = pick_token("")
        log("maas 凭据就绪 base=%s（%d 字符）" % (base, len(tok)))
    except Exception as e:
        log("自检失败：%r" % e)

    try:
        names = [a.get("name") for a in (ACC.list_accounts_light() if ACC else [])]
    except Exception:
        names = []
    if names:
        log("已绑定账号：%s" % ", ".join(n for n in names if n))
    try:
        mp = POJA.load_map()
        if mp:
            log("破甲档位：%s" % ", ".join("%s=%s" % kv for kv in mp.items()))
    except Exception:
        pass

    # 自动重载交接：旧进程还在监听时先绑不上，就等它让位再绑；
    # 绑成功后立刻写标志，旧进程看到才退出——这样不会出现「端口无监听」。
    _hfile = os.environ.get("QWEN_RELAY_HANDOFF_FILE") or ""
    _htok = os.environ.get("QWEN_RELAY_HANDOFF") or ""
    srv = None
    for _attempt in range(300):
        try:
            srv = ThreadingHTTPServer((args.host, args.port), Handler)
            break
        except OSError:
            time.sleep(0.1)
    if srv is None:
        log("端口 %d 绑定失败（旧进程未让位）" % args.port)
        return 3
    srv.daemon_threads = True
    if _hfile and _htok:
        try:
            with open(_hfile, "w", encoding="utf-8") as _f:
                _f.write(_htok)
        except OSError:
            pass
    # 源码一变就自动重载，不用手动重启中转
    start_source_watchdog(args.port, args.host)
    log("中转启动 http://%s:%d/v1  上游=%s  模型=%d 个"
        % (args.host, args.port, UPSTREAM, len(MODELS)))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log("停止")
    return 0


if __name__ == "__main__":
    sys.exit(main())
