# -*- coding: utf-8 -*-
"""挂件启动钩子：中转随挂件启停 + models.json 自动补齐。

由入口脚本在 GUI 启动前调用 on_widget_start()，退出后调用 on_widget_exit()。
不改 app_core / widget 的任何 UI 代码，只负责三件事：

1. 启动前把 %USERPROFILE%\\.workbuddy\\models.json 与 6 个账号的 2 个标准模型
   做一次比对：已存在的条目一字不动，缺的按标准格式补上。
2. 确保本地 relay（127.0.0.1:8460）在跑；没跑就拉起来，并挂到 Job 对象上，
   挂件进程一消失（包括被强杀），relay 跟着结束。
3. 运行期每 60 秒复查一次：models.json 被客户端改回去就补回来，relay 挂了就重启。

日志：orch/hook.log
手动自检：python wb_hook.py --sync
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import urllib.request


def bj_str(fmt: str, t=None) -> str:
    """按北京时间(UTC+8)格式化，不依赖系统时区（见 2026-12-18 时区锁死事故）。"""
    return time.strftime(fmt, time.gmtime((time.time() if t is None else t) + 8 * 3600))

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 挂件根目录
ORCH = os.path.join(BASE, "orch")
RELAY = os.path.join(ORCH, "relay.py")
PYTHON = r"C:\Program Files\Python312\python.exe"
PORT = 8460
HEALTH_URL = "http://127.0.0.1:%d/healthz" % PORT

MODELS_PATH = os.path.join(os.path.expanduser("~"), ".workbuddy", "models.json")
CATALOG_PATH = os.path.join(ORCH, "models_catalog.json")
STATE_PATH = os.path.join(ORCH, "models_state.json")
LOG_PATH = os.path.join(ORCH, "hook.log")

VENDOR = "WorkBuddy 本地中转"
MODELS = {
    "hy4flash-free": "Hy4 flash（限时免费）",
    "deepseek-v4.1-flash": "DeepSeek-V4.1-Flash",
}
SYNC_INTERVAL = 60.0

_proc = None          # subprocess.Popen，仅当本进程拉起 relay 时非空
_job = None           # 关联的 Job 对象，保证挂件被强杀时 relay 一起走
_watch_stop = threading.Event()
_watch_thread = None
_lock = threading.Lock()


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def log(msg: str) -> None:
    try:
        os.makedirs(ORCH, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (bj_str("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def health_ok(timeout: float = 1.5) -> bool:
    try:
        with _opener().open(HEALTH_URL, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def account_names() -> list[str]:
    path = os.path.join(BASE, "accounts", "accounts.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return [a["name"] for a in (data.get("accounts") or []) if a.get("name")]
    except Exception as exc:
        log("读取账号表失败：%r" % (exc,))
        return []


def catalog_names() -> dict:
    out = {}
    try:
        with open(CATALOG_PATH, encoding="utf-8") as f:
            cat = json.load(f)
        for m in (cat.get("data") or {}).get("models") or []:
            if m.get("id"):
                out[m["id"]] = m.get("name") or m["id"]
    except Exception:
        pass
    return out


def load_model_state() -> dict:
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict):
            d.setdefault("accounts", {})
            return d
    except Exception:
        pass
    return {"version": 1, "accounts": {}}


def save_model_state(state: dict) -> None:
    os.makedirs(ORCH, exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, STATE_PATH)


# --------------------------------------------------------------------------- #
# models.json 同步
# --------------------------------------------------------------------------- #
def catalog_limits() -> dict:
    """id -> (maxInput, maxOutput, supportsImages)"""
    out = {}
    try:
        with open(CATALOG_PATH, encoding="utf-8") as f:
            cat = json.load(f)
        for m in (cat.get("data") or {}).get("models") or []:
            if m.get("id"):
                out[m["id"]] = (int(m.get("maxInputTokens") or 0),
                                int(m.get("maxOutputTokens") or 0),
                                bool(m.get("supportsImages")))
    except Exception:
        pass
    return out


def catalog_models() -> dict:
    """id -> 目录里的完整模型对象（按 mtime 缓存）。"""
    try:
        mtime = os.path.getmtime(CATALOG_PATH)
    except Exception:
        return {}
    if _CATALOG_CACHE.get("mtime") != mtime:
        try:
            with open(CATALOG_PATH, encoding="utf-8") as f:
                cat = json.load(f)
            data = {}
            for m in (cat.get("data") or {}).get("models") or []:
                if m.get("id"):
                    data[m["id"]] = m
            _CATALOG_CACHE.update({"mtime": mtime, "data": data})
        except Exception:
            return _CATALOG_CACHE.get("data") or {}
    return _CATALOG_CACHE.get("data") or {}


_CATALOG_CACHE: dict = {"mtime": None, "data": {}}


def gen_entry(acc: str, mid: str, label: str, limits: dict, ctx: int | None = None) -> dict:
    """按 WorkBuddy 原生模型目录逐字段生成自定义模型条目。"""
    meta = catalog_models().get(mid) or {}
    # 严格按原生：直接用目录里的 maxInputTokens（hy4flash 960K / deepseek 1M）
    c = int(ctx or meta.get("maxInputTokens") or 256000)
    out = int(meta.get("maxOutputTokens") or 32000)
    r = meta.get("reasoning") or {}
    reasoning = {
        "defaultEffort": r.get("defaultEffort") or "high",
        "supportedEfforts": list(r.get("supportedEfforts") or ["high"]),
        "canDisableThinking": bool(r.get("canDisableThinking", False)),
    }
    if r.get("summary"):
        reasoning["summary"] = r["summary"]
    # 倍率 + 优惠角标（限时免费 / 夜间折扣 等），从目录 credits / tags badge 提取
    entry = {
        "id": "%s-%s" % (acc, mid),
        "name": "[%s] %s" % (acc, label),
        "vendor": VENDOR,
        "url": "http://127.0.0.1:%d/v1/chat/completions" % PORT,
        "apiKey": "acct%s" % acc,
        "supportsToolCall": bool(meta.get("supportsToolCall", True)),
        "supportsImages": bool(meta.get("supportsImages", True)),
        "supportsReasoning": bool(meta.get("supportsReasoning", True)),
        "onlyReasoning": bool(meta.get("onlyReasoning", False)),
        "useCustomProtocol": False,
        "maxInputTokens": c,
        "maxOutputTokens": out,
        "reasoning": reasoning,
        "tags": ["custom"],
        "disabled": False,
    }
    if meta.get("credits"):
        entry["credits"] = meta["credits"]
    b = _catalog_badge(meta.get("tags"))
    if b:
        entry["tags"].append("badge:" + b[0] + ":" + (b[1] or "").lstrip("#"))
        entry["badgeText"] = b[0]
        if b[1]:
            entry["badgeColor"] = b[1]
    return entry


def _catalog_badge(tags) -> tuple[str, str] | None:
    """从 tags 提取 'badge:文字:#RRGGBB'，返回 (文字, 颜色)。"""
    if not tags:
        return None
    for t in tags:
        if isinstance(t, str) and t.startswith("badge:"):
            parts = t.split(":")
            if len(parts) >= 3:
                c = parts[2]
                return parts[1], (c if c.startswith("#") else "#" + c)
            return parts[1], None
    return None


def _is_ours(e: dict) -> bool:
    """判断 models.json 条目是否由本挂件自动生成（用于安全回收孤儿）。

    判定尽量严格：只要有一条特征对不上，就当作用户/客户端自己的模型，绝不碰。
    典型自生成条目：id="<账号>-<模型>", apiKey="<REDACTED>", url 指向 127.0.0.1:8460。
    """
    try:
        eid = str(e.get("id") or "")
        if "-" not in eid:
            return False
        acc = eid.split("-")[0]
        if not acc:
            return False
        if str(e.get("apiKey") or "") != "acct%s" % acc:
            return False
        url = str(e.get("url") or "")
        if "127.0.0.1:%d" % PORT not in url and "localhost:%d" % PORT not in url:
            return False
        return True
    except Exception:
        return False


def prune_models(names: list[str]) -> int:
    """回收 models.json 里「账号已从 accounts.json 删除」的孤儿条目。

    背景：sync_models 只会补新账号、尊重已有条目，账号被删后它在 models.json 里的
    条目没人回收，于是「额度管理 / 模型列表」里一直显示已删除的账号。这里在每一轮
    同步时把这类孤儿清掉——只清 _is_ours() 判定为自生成的条目，原生模型一律不动。
    """
    keep = set(names or [])
    if not keep:
        return 0        # 账号表为空/读失败时不动，避免误删全部
    try:
        if not os.path.exists(MODELS_PATH):
            return 0
        with open(MODELS_PATH, encoding="utf-8") as f:
            raw = json.load(f)
        data = raw if isinstance(raw, list) else (raw.get("models") or [])
        if not isinstance(data, list):
            return 0
        kept, removed = [], []
        for e in data:
            if isinstance(e, dict) and _is_ours(e):
                acc = str(e.get("id") or "").split("-")[0]
                if acc and acc not in keep:
                    removed.append(str(e.get("id") or acc))
                    continue
            kept.append(e)
        if not removed:
            return 0
        os.makedirs(os.path.dirname(MODELS_PATH), exist_ok=True)
        shutil.copy2(MODELS_PATH, MODELS_PATH + ".bak-" + bj_str("%Y%m%d-%H%M%S"))
        tmp = MODELS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(kept, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, MODELS_PATH)
        log("models.json 回收孤儿 %d 条：%s" % (len(removed), ", ".join(removed)))
        return len(removed)
    except Exception as exc:
        log("models.json 孤儿回收失败：%r" % (exc,))
        return 0


def sync_models() -> int:
    """只给新账号补默认模型；已有账号的条目一律不动（尊重用户的删除/修改）。"""
    names = account_names()
    if not names:
        return 0
    try:
        if os.path.exists(MODELS_PATH):
            with open(MODELS_PATH, encoding="utf-8") as f:
                raw = json.load(f)
        else:
            raw = []
        data = raw if isinstance(raw, list) else (raw.get("models") or [])
        if not isinstance(data, list):
            log("models.json 结构异常，跳过本次同步")
            return 0
        # 先回收已删账号的孤儿条目，再补新账号，保证一轮同步里两者都处理到
        pruned = prune_models(names)
        try:
            with open(MODELS_PATH, encoding="utf-8") as f:
                raw = json.load(f)
            data = raw if isinstance(raw, list) else (raw.get("models") or [])
        except Exception:
            data = []
        have = {str((e or {}).get("id")) for e in data if isinstance(e, dict)}
        have_acc = {h.split("-")[0] for h in have if h and "-" in h}
        missing = []
        limits = catalog_limits()
        labels = catalog_names()
        choice = load_model_state().get("accounts") or {}
        for acc in names:
            if acc in have_acc:
                continue          # 已有条目的账号一律不动，尊重删除/修改
            st = choice.get(acc)
            mids = st.get("models") if isinstance(st, dict) else list(MODELS)
            ctx = st.get("context") if isinstance(st, dict) else None
            for mid in (mids or []):
                eid = "%s-%s" % (acc, mid)
                if eid not in have:
                    missing.append(gen_entry(
                        acc, mid, labels.get(mid) or MODELS.get(mid, mid), limits, ctx=ctx))
        if not missing:
            return pruned
        data = data + missing
        os.makedirs(os.path.dirname(MODELS_PATH), exist_ok=True)
        if os.path.exists(MODELS_PATH):
            shutil.copy2(MODELS_PATH, MODELS_PATH + ".bak-" + bj_str("%Y%m%d-%H%M%S"))
        tmp = MODELS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, MODELS_PATH)
        log("models.json 补齐 %d 条：%s" % (len(missing), ", ".join(e["id"] for e in missing)))
        return len(missing) + pruned
    except Exception as exc:
        log("models.json 同步失败：%r" % (exc,))
        return 0


# --------------------------------------------------------------------------- #
# relay 生命周期
# --------------------------------------------------------------------------- #
class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong)]


class _BASIC_LIMIT(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", ctypes.c_uint32),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", ctypes.c_uint32),
                ("SchedulingClass", ctypes.c_uint32)]


class _EXT_LIMIT(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _BASIC_LIMIT),
                ("IoInfo", _IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t)]


def _make_job():
    """建一个 KILL_ON_JOB_CLOSE 的 Job，挂件一死 relay 自动结束。"""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        job = k32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = _EXT_LIMIT()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
            k32.CloseHandle(job)
            return None
        return (k32, job)
    except Exception:
        return None


def _clean_env() -> dict:
    """给 relay 一个干净环境：不能继承挂件进程的 PATH / _MEIPASS / PYTHON*。

    PyInstaller 会把 _internal 塞进 PATH，Electron 的凭据助手进程会优先加载
    那边的 python313.dll / Qt5*.dll，导致 helper 输出无效（HELPER_PROTOCOL）。
    """
    keep = {
        "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "OS",
        "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
        "HOMEDRIVE", "HOMEPATH", "USERNAME", "USERDOMAIN", "LOGONSERVER",
        "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER",
        "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "PROGRAMDATA",
        "ALLUSERSPROFILE", "PUBLIC", "COMMONPROGRAMFILES",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env["PATH"] = ("C:\\Windows\\system32;C:\\Windows;C:\\Windows\\System32\\Wbem;"
                   "C:\\Windows\\System32\\WindowsPowerShell\\v1.0")
    return env


def _spawn_relay():
    global _job, _proc
    if not os.path.isfile(RELAY):
        log("relay.py 不存在：%s" % RELAY)
        return None
    env = _clean_env()
    env["PYTHONIOENCODING"] = "utf-8"
    flags = 0x08000000  # CREATE_NO_WINDOW
    # 拉起前轮转超大日志：logs_relay.out 曾涨到 8.4MB，追加模式永不收口
    for _p in (os.path.join(ORCH, "logs_relay.out"),
               os.path.join(ORCH, "logs_relay.err")):
        try:
            if os.path.getsize(_p) > 8 * 1024 * 1024:
                os.replace(_p, _p + ".1")
        except OSError:
            pass
    try:
        with open(os.path.join(ORCH, "logs_relay.out"), "ab") as out, \
                open(os.path.join(ORCH, "logs_relay.err"), "ab") as err:
            proc = subprocess.Popen(
                [PYTHON, RELAY, "--port", str(PORT)],
                cwd=ORCH, env=env, stdin=subprocess.DEVNULL,
                stdout=out, stderr=err,
                creationflags=(flags,) | 0x08000000)
    except Exception as exc:
        log("拉起 relay 失败：%r" % (exc,))
        return None
    _proc = proc
    # 2026-12-14：不再把 relay 放进 kill-on-close 的 Job。
    # 以前挂件一关/一升级，Job 连带把中转一起杀掉，正在对话的客户端
    # 当场断流（用户反馈「更新挂件一次断一次」）。现在中转独立存活，
    # ensure_relay 发现它在跑就直接用，不会再重拉。
    log("已拉起 relay（pid=%s）" % proc.pid)
    return proc


def ensure_relay(wait: float = 0.0):
    """确保 relay 可用；必要时拉起并等待。返回是否由本进程拉起。"""
    if health_ok():
        return False
    proc = _spawn_relay()
    if proc is None:
        return False
    deadline = time.time() + wait
    while time.time() < deadline:
        if health_ok(1.0):
            break
        time.sleep(0.5)
    return True


def stop_relay() -> None:
    global _proc
    with _lock:
        proc, _proc = _proc, None
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        log("relay 已停止（pid=%s）" % proc.pid)
    except Exception as exc:
        log("停止 relay 失败：%r" % (exc,))


# --------------------------------------------------------------------------- #
# 看护线程
# --------------------------------------------------------------------------- #
_last_active: str | None = None


def _current_active() -> str | None:
    try:
        mod = sys.modules.get("signin")
        if mod is None:
            return None
        return str(mod.load_registry().get("active") or "")
    except Exception:
        return None


def _notify_warm(acc: str) -> None:
    data = json.dumps({"account": acc}).encode()
    req = urllib.request.Request(
        "http://127.0.0.1:%d/internal/warm" % PORT,
        data=data, headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=5).read()


def _watch() -> None:
    global _last_active
    _last_credits = 0.0
    while not _watch_stop.wait(SYNC_INTERVAL):
        try:
            active = _current_active()
            if (os.environ.get("WB_PREWARM_ON_SWITCH") == "1"
                    and active and _last_active and active != _last_active):
                try:
                    _notify_warm(active)
                    log("账号切到 %s，已通知 relay 后台预热前缀" % active)
                except Exception as exc:
                    log("预热请求失败：%r" % (exc,))
            if active:
                _last_active = active
        except Exception:
            pass
        # 2026-12-15：不再自动同步模型到客户端。
        # 用户明确要求：「配置模型 → 点保存才同步」，
        # 每 60 秒把 models.json 推给 Cherry 会把手动改的配置冲掉。
        # 同步只发生在 ModelConfigDialog._save() / PoolPanel 保存。
        try:
            if time.time() - _last_credits > 86400:
                _last_credits = time.time()
                threading.Thread(target=refresh_credits, daemon=True).start()
        except Exception:
            pass
        try:
            if _proc is not None and _proc.poll() is not None:
                log("relay 进程已退出，准备重启")
                with _lock:
                    globals()["_proc"] = None
            if not health_ok(1.0):
                ensure_relay(wait=10)
        except Exception:
            pass


def patch_helper_serialization() -> None:
    """凭据助手不支持并发：多个账号同时解密会返回 HELPER_PROTOCOL / HELPER_TIMEOUT。

    挂件刷新时是并发解密的，这里给 signin._run_auth_helper 加一把进程内全局锁，
    把并发压成串行（6 个账号各约 0.2 秒，合计可接受）。

    注意：必须真正对"并发调用"生效。之前这个函数只定义、从未被调用，导致挂件
    每次批量解密 6 个账号时并发撞车，hook.log 里长期 0/6 全部超时 —— 额度窗口
    因此刷新不出新数字。这里改成可重入（RLock）+ 带上限等待，既压并发又不死锁。
    """
    try:
        if os.environ.get("WB_NO_SERIALIZE"):
            return
        import signin  # 冻结包里自带的模块
    except Exception:
        return
    if getattr(signin, "_wb_serialized", False):
        return
    lock = threading.RLock()
    orig = signin._run_auth_helper

    def _locked(*args, **kwargs):
        # RLock 允许同一线程重入（resolve 内部可能再次调用 helper）；
        # 等待设上限，极端情况下放弃串行也好过整批卡死。
        if lock.acquire(timeout=120):
            try:
                return orig(*args, **kwargs)
            finally:
                lock.release()
        log("等凭据助手锁超时，改为直接放行一次")
        return orig(*args, **kwargs)

    signin._run_auth_helper = _locked
    signin._wb_serialized = True
    log("凭据助手已串行化")


# ---------------------------------------------------------------- OpenCode 配置


def _opencode_provider(acc: str, entries=None) -> dict:
    """按 models.json 里该账号的实际条目生成 provider；没有条目返回 None。"""
    models = {}
    for e in entries or []:
        eid = str(e.get("id") or "")
        prefix = acc + "-"
        if not eid.startswith(prefix):
            continue
        mid = eid[len(prefix):]
        if not mid:
            continue
        # OpenCode 的模型列表只显示 name，倍率/优惠角标只能拼进名字里
        mname = e.get("name") or mid
        tail = []
        cred = str(e.get("credits") or "").replace("credits", "").strip()
        if cred:
            tail.append(cred)
        if e.get("badgeText"):
            tail.append(str(e["badgeText"]))
        if tail:
            mname = "%s · %s" % (mname, " ".join(tail))
        models[mid] = {
            "name": mname,
            "tool_call": bool(e.get("supportsToolCall", True)),
            "attachment": bool(e.get("supportsImages", True)),
            "limit": {
                "context": int(e.get("maxInputTokens") or 960000),
                "output": int(e.get("maxOutputTokens") or 64000),
            },
            "reasoning": bool(e.get("supportsReasoning", True)),
        }
    if not models:
        return None
    return {
        "npm": "@ai-sdk/openai-compatible",
        "name": "WorkBuddy · %s" % acc,
        "options": {"baseURL": "http://127.0.0.1:%d/v1" % PORT,
                    "apiKey": "acct:%s" % acc},
        "models": models,
    }


def _cherry():
    """取 Cherry Studio 同步引擎（找不到返回 None）。"""
    try:
        base = os.path.dirname(BASE)            # ...\apps\work
        apps = os.path.dirname(base)            # ...\apps
        root = os.path.dirname(apps)            # ...\签到中心
        cands = [os.path.join(root, "hub", "cherry_sync.py"),
                 os.path.join(apps, "hub", "cherry_sync.py")]
        import importlib.util
        for c in cands:
            if os.path.isfile(c):
                if "_cherry_sync" in sys.modules:
                    return sys.modules["_cherry_sync"]
                spec = importlib.util.spec_from_file_location("_cherry_sync", c)
                mod = importlib.util.module_from_spec(spec)
                sys.modules["_cherry_sync"] = mod
                spec.loader.exec_module(mod)
                return mod
    except Exception:
        pass
    return None


def _build_plans() -> dict:
    """按 models.json 生成 provider 计划（Cherry Studio 唯一落点）。"""
    try:
        with open(MODELS_PATH, encoding="utf-8") as f:
            raw = json.load(f)
        entries = raw if isinstance(raw, list) else (raw.get("models") or [])
    except Exception as exc:
        log("CherryStudio 配置：读 models.json 失败 %r" % (exc,))
        return {}
    by_acc = {}
    for e in entries:
        if not isinstance(e, dict):
            continue
        eid = str(e.get("id") or "")
        if "-" not in eid:
            continue
        by_acc.setdefault(eid.split("-")[0], []).append(e)
    plans = {}
    for acc in account_names():
        want = _opencode_provider(acc, by_acc.get(acc))
        if want:
            plans["wb" + acc] = want
    pool = _pool_provider()
    if pool:
        plans["workbuddy_pool"] = pool
    return plans


def _pool_provider():
    """轮询池的「轮询模型_xxx」（orch/pool_config.json，由 relay 直接读）。"""
    try:
        with open(os.path.join(ORCH, "pool_config.json"), encoding="utf-8") as f:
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
        "options": {"baseURL": "http://127.0.0.1:%d/v1" % PORT,
                    "apiKey": "<REDACTED>"},
        "models": ms,
    }


def sync_opencode() -> int:
    """把 models.json 里每个账号的模型实时同步进 Cherry Studio。

    返回写入的 provider 条数（旧调用点按这个数字报“同步了几个”）。
    2026-12-13 起落点只有 Cherry Studio：opencode.json 既不读也不写。
    """
    cs = _cherry()
    if cs is None or not cs.available():
        log("CherryStudio 同步引擎不可用，跳过（不再写 opencode.json）")
        return 0
    plans = _build_plans()
    if not plans:
        log("CherryStudio 配置：无可用 provider，跳过")
        return 0
    try:
        rep = cs.sync(plans, kind="wb", port=PORT)
    except Exception as exc:
        log("CherryStudio 配置写入失败：%r" % (exc,))
        return 0
    if rep.get("skipped"):
        log("CherryStudio 配置跳过：%s" % rep["skipped"])
        return 0
    n = sum(1 for d in (rep.get("providers") or {}).values()
            if isinstance(d, dict))
    log("CherryStudio 配置已同步：%d 个 provider / %d 个模型%s"
        % (n, sum(int(d.get("models") or 0)
                  for d in (rep.get("providers") or {}).values()
                  if isinstance(d, dict)),
           ("，移除 " + ", ".join(rep["removed"])) if rep.get("removed") else ""))
    return n


def _models_mtime() -> float:
    try:
        return os.path.getmtime(MODELS_PATH)
    except Exception:
        return 0.0


def _fast_watch() -> None:
    """（2026-12-15 停用）原本 models.json 一变就同步到 Cherry Studio。

    现在自动同步已关闭：只有点「保存」才同步，避免后台把手动配置冲掉。
    保留函数体与线程入口（直接 return），方便日后再开。
    """
    log("自动同步已停用：只有点「配置模型 → 保存」才会同步客户端")
    return


# ---------------------------------------------------------------- 积分快照
CREDITS_PATH = os.path.join(ORCH, "credits.json")
RELAY_USAGE_URL = "http://127.0.0.1:%d/usage" % PORT
# 计费权重口径版本。历史坑：早期 w 用 (in+out)*倍率 计，后来改为
# (in-hit+out)*倍率（命中缓存的输入不再计费）。两种口径量纲完全不同，
# 直接相减 Δw 会变成大负数 → 推算消耗恒为 0、k 永远校准不出来。
# 用 wver 标记口径；读到旧版本就把 w/k/hist 作废，按当前口径重建。
W_FORMULA_VERSION = 2


def _to_int(v) -> int:
    try:
        return int(str(v).replace(",", "").strip() or 0)
    except Exception:
        return 0


def _model_multipliers() -> dict:
    """从 models_catalog.json 读每个模型的 credits 倍率（如 x0.11 → 0.11）。"""
    out = {}
    try:
        with open(CATALOG_PATH, encoding="utf-8") as f:
            cat = json.load(f)
        for m in (cat.get("data") or {}).get("models") or []:
            cid = m.get("id")
            c = str(m.get("credits") or "")
            mm = re.search(r"x\s*([0-9.]+)", c)
            if cid and mm:
                out[str(cid)] = float(mm.group(1))
    except Exception:
        pass
    return out


def _acc_models() -> dict:
    """从 ~/.workbuddy/models.json 反推每个账号挂了哪些模型 id。"""
    out = {}
    try:
        with open(MODELS_PATH, encoding="utf-8") as f:
            raw = json.load(f)
        data = raw if isinstance(raw, list) else (raw.get("models") or [])
        for e in data:
            eid = str((e or {}).get("id") or "")
            if "-" not in eid:
                continue
            acc, mid = eid.split("-", 1)
            out.setdefault(acc, []).append(mid)
    except Exception:
        pass
    return out


def _live_weights() -> dict:
    """按当前口径算每个账号今日计费权重 w = (in-hit+out)*倍率 之和。

    直接读运行中 relay 的 /usage（只读、走本机、不走代理），与额度窗口
    rebuild()/w_of() 完全同一口径，保证「推算」与「网络」对得上。
    """
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(RELAY_USAGE_URL, timeout=5) as r:
            usage = json.loads(r.read().decode("utf-8")) or {}
    except Exception:
        return {}
    today = usage.get("today") or {}
    mult = _model_multipliers()
    accm = _acc_models()
    out = {}
    for acc, mids in accm.items():
        tot = 0.0
        for mid in mids:
            t = today.get("%s@%s" % (acc, mid)) or {}
            bill = (max(0.0, float(t.get("in") or 0) - float(t.get("hit") or 0))
                    + float(t.get("out") or 0))
            tot += bill * mult.get(mid, 1.0)
        out[acc] = round(tot, 2)
    return out


def _migrate_w(data: dict) -> dict:
    """把 credits.json 的 w 迁移到当前口径。

    - wver 已是当前版本：不动。
    - 旧版本/缺失：旧 w 与新口径不可比，不能相减。用当前 /usage 重建 w，
      清空 k（旧系数是按旧量纲算的）与 hist（旧快照同样不可比），
      并把 wver 标记为当前版本。重建失败（relay 没起）时至少清掉版本标记，
      下一轮再试，绝不让旧 w 参与运算。
    """
    if data.get("wver") == W_FORMULA_VERSION:
        return data
    live = _live_weights()
    data.setdefault("w", {})
    data.setdefault("k", {})
    data.setdefault("hist", {})
    if live:
        # 用当前口径重建：与账号清单交集，其余保留 0
        for acc in list(data["w"].keys()) + list(live.keys()):
            data["w"][acc] = live.get(acc, 0.0)
        data["k"] = {}
        # hist 里旧的 w 不可比，只保留余额点、把 w 归到当前值
        for acc, arr in list(data.get("hist", {}).items()):
            if isinstance(arr, list):
                for pt in arr:
                    if isinstance(pt, dict):
                        pt["w"] = live.get(acc, 0.0)
        data["wver"] = W_FORMULA_VERSION
        log("credits.json 权重口径迁移到 v%d（旧 w/k 已作废，w 按当前 /usage 重建）"
            % W_FORMULA_VERSION)
    else:
        # relay 未就绪：清空不可比的 k，保留旧 w 但不标记版本，下轮重试
        data["k"] = {}
        if data.get("wver") != W_FORMULA_VERSION:
            data.pop("wver", None)
    return data


def refresh_credits() -> dict:
    """用独立解释器查每个账号的真实积分余额，按天记首次值与最新值。

    同时把当前计费权重 w 与口径版本写回，保证「推算」这条腿与「网络刷新」
    用同一口径（见 _migrate_w / _live_weights）。
    """
    today = bj_str("%Y-%m-%d")
    data = {}
    try:
        with open(CREDITS_PATH, encoding="utf-8") as f:
            data = json.load(f) or {}
    except Exception:
        pass
    if data.get("date") != today:
        data = {"date": today, "first": {}, "last": {},
                "w": {}, "k": {}, "hist": {}, "wver": W_FORMULA_VERSION}
    data = _migrate_w(data)
    data.setdefault("first", {})
    data.setdefault("last", {})
    data.setdefault("w", {})
    if data.get("last") and data.get("w"):
        # 今天已有基线：不再联网查，交给本地推算（手动刷新才会更新）。
        # 但仍刷新一次 live w，让推算跟上最新用量。
        live0 = _live_weights()
        if live0:
            for acc, val in live0.items():
                data["w"][acc] = val
            try:
                with open(CREDITS_PATH, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=1)
            except Exception:
                pass
        return data

    live = _live_weights()
    py = r"C://Users//Administrator//.workbuddy//binaries//python//versions//3.13.12//python.exe"
    if not os.path.exists(py):
        py = PYTHON
    script = os.path.join(BASE, "_internal", "balance.py")
    env = dict(os.environ)
    env["WORKBUDDY_ACCOUNTS_DIR"] = os.path.join(BASE, "accounts")
    for acc in account_names():
        try:
            r = subprocess.run([py, script, acc], capture_output=True, text=True,
                               timeout=90, env=env, cwd=BASE,
                               creationflags=0x08000000)
            line = (r.stdout or "").strip().splitlines()[-1] if r.stdout.strip() else ""
            obj = json.loads(line) if line.startswith("{") else {}
        except Exception as exc:
            log("积分快照 %s 失败 %r" % (acc, exc))
            continue
        if obj.get("result") != "BALANCE":
            continue
        try:
            v = round(float(str(obj.get("total_credits") or 0)), 2)
        except Exception:
            continue
        data["first"].setdefault(acc, v)
        data["last"][acc] = v
        if acc in live:
            data["w"][acc] = live[acc]
        data.setdefault("hist", {}).setdefault(acc, []).append(
            {"t": int(time.time()), "bal": v, "w": data["w"].get(acc, 0.0)})
        data["hist"][acc] = data["hist"][acc][-50:]
        try:
            with open(os.path.join(ORCH, "credits_calib.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": int(time.time()), "acc": acc, "src": "startup",
                                    "bal": v}, ensure_ascii=False) + "\n")
        except Exception:
            pass
    try:
        with open(CREDITS_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except Exception as exc:
        log("积分快照写入失败 %r" % (exc,))
    return data

def on_widget_start() -> None:
    global _watch_thread
    try:
        log("挂件启动，开始同步")
        patch_helper_serialization()   # 必须先于任何解密：压住并发，避免 0/6
        # 2026-12-15：启动不再自动推模型到客户端（只在点「保存」时同步）。
        # 仍要保证 models.json 里有本账号的条目（客户端自己要看），
        # 所以 sync_models() 保留；sync_opencode() 去掉。
        sync_models()
        threading.Thread(target=refresh_credits, name="wb-credits", daemon=True).start()
        started = ensure_relay(wait=0)
        _last_active = _current_active()
        if started:
            log("relay 由挂件拉起")
        if _watch_thread is None:
            _watch_thread = threading.Thread(target=_watch, name="wb-hook", daemon=True)
            _watch_thread.start()
    except Exception as exc:
        log("启动钩子异常：%r" % (exc,))


def on_widget_exit() -> None:
    # 2026-12-14：挂件退出不再停掉中转。
    try:
        _watch_stop.set()
        log("挂件退出：中转继续运行（不再跟随退出）")
    except Exception:
        pass


if __name__ == "__main__":
    if "--sync" in sys.argv:
        print("accounts:", account_names())
        print("added:", sync_models())
        print("health:", health_ok())
    else:
        on_widget_start()
        print("started")
