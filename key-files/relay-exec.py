# -*- coding: utf-8 -*-
"""签到中心内置 inbox 执行器。

替代本地 AI 轮询：shell/file/program/desktop/python/powershell/job 任务在这里直接执行并写 outbox，
不经过任何云端。type=ai 的任务留着给本地 AI 处理，执行器跳过不碰。

绿灯来自 http://127.0.0.1:8490/healthz（Muse 中转）；2xx/3xx 视为绿灯。
"""
import json
import os
import subprocess
import time
import uuid
from urllib.request import urlopen

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RELAY_ROOT = os.environ.get("RELAY_ROOT", os.path.join(HERE, "mcp-relay"))
GREEN_URL = os.environ.get("RELAY_GREEN_URL", "http://127.0.0.1:8490/healthz")
GREEN_TIMEOUT = float(os.environ.get("RELAY_GREEN_TIMEOUT_MS", 3000)) / 1000.0
TASK_TIMEOUT = float(os.environ.get("RELAY_TASK_TIMEOUT_MS", 120000)) / 1000.0
MAX_OUTPUT = int(os.environ.get("RELAY_MAX_OUTPUT_CHARS", 200000))
SUPPORTED = {"shell", "file", "program", "desktop", "python", "powershell", "job",
             "ssh", "scp_put", "scp_get", "clipboard", "notify", "sysinfo", "process", "http", "browser", "window", "batch", "wait"}

# Muse 中转目录（绿灯来源）；可用环境变量覆盖。
MUSE_DIR = os.environ.get("MUSE_DIR", os.path.join(HERE, "apps", "muse"))
NODE_BIN = os.environ.get("NODE_BIN", "node")
_muse_proc = {"p": None, "last_try": 0.0}


def _port_listening(host="127.0.0.1", port=8490):
    """用 socket 探端口是否有人监听，不依赖 HTTP。"""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.5)
    try:
        return s.connect_ex((host, port)) == 0
    except Exception:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


def ensure_muse():
    """绿灯来源（Muse 中转）掉了就后台拉起来，限频 30 秒一次。
    返回 (green_now, started)。拉完不等它就绪，下一轮自然变绿。"""
    green, _ = green_light()
    if green:
        p = _muse_proc["p"]
        if p is not None and p.poll() is None:
            pass  # 之前拉起的进程还在跑，正常
        return True, False
    now = time.time()
    if now - _muse_proc["last_try"] < 30:
        return False, False
    _muse_proc["last_try"] = now
    if _port_listening(port=8490):
        return False, False   # 端口在但 healthz 没通：正在忙/启动中，别重复拉起
    try:
        logf = open(os.path.join(MUSE_DIR, "muse-relay-autostart.log"), "ab")
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        _muse_proc["p"] = subprocess.Popen(
            [NODE_BIN, "--import", "tsx", "index.ts"], cwd=MUSE_DIR,
            stdout=logf, stderr=logf, creationflags=flags,
        )
        return False, True
    except Exception:
        return False, False


# --- 中转服务保活：挂签到挂件名下（2026-12-22 Ha定：不用独立看门狗）---
# HubWindow._relay_heartbeat 每10秒在后台线程调 ensure_relay_services()，
# 与 ensure_muse（启动中转）同一条心跳。保活对象：realtime_hub(17701)、
# AI好帮手daemon(17699)、local-agent(8488)、pc_bridge(中转长连接)。
# 挂件开着就保活；挂件主动退出时 _quit 调 stop_relay_bridge() 停桥。
# 不再有 ensure_bridge.py / hub_watchdog.py 独立进程。
import threading as _svc_threading
_svc_lock = _svc_threading.Lock()
_svc_children = {}
_svc_last_start = {}
_svc_bridge_pid = 0
_svc_bridge_started_at = 0.0
_svc_firewall_done = False
_SVC_LOG = os.path.join(HERE, "logs", "relay_supervisor.log")
_SVC_PY = r"D:\hub-runtime\Scripts\pythonw.exe"  # PYTHONW-20261223: python.exe venv launcher spawns console -> black WT window
_SVC_NODE = r"C:\Program Files\nodejs\node.exe"
_SVC_FLAGS = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
_SVC_BRIDGE_DIR = os.path.join(HERE, "hub", "muse-relay")
_SVC_BRIDGE_STATUS = os.path.join(_SVC_BRIDGE_DIR, "bridge_status.json")


def _svc_log(msg):
    try:
        os.makedirs(os.path.dirname(_SVC_LOG), exist_ok=True)
        with open(_SVC_LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


def _svc_http_ok(url, timeout=2):
    try:
        with urlopen(url, timeout=timeout) as r:
            return r.status < 400
    except Exception:
        return False


def _svc_alive(pid):
    if not pid:
        return False
    try:
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if h:
            ctypes.windll.kernel32.CloseHandle(h)
            return True
    except Exception:
        pass
    return False


def _svc_start(name, argv, cwd):
    try:
        p = subprocess.Popen(argv, cwd=cwd, creationflags=_SVC_FLAGS,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _svc_children[name] = p
        _svc_last_start[name] = time.time()
        _svc_log("started %s pid=%s" % (name, p.pid))
        return p
    except Exception as e:
        _svc_log("start %s failed: %s" % (name, e))
        return None


def _svc_kill_stray_bridge(keep_pid):
    """杀掉不是当前保活对象用的 pc_bridge，防重复连中转。"""
    try:
        ps = ("Get-CimInstance Win32_Process -Filter \"Name='node.exe'\" | "
              "Where-Object { $_.CommandLine -like '*pc_bridge.mjs*' } | "
              "ForEach-Object { $_.ProcessId }")
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive",
                            "-WindowStyle", "Hidden", "-Command", ps],
                           capture_output=True, text=True, timeout=15,
                           creationflags=_SVC_FLAGS)
        for line in r.stdout.splitlines():
            line = line.strip()
            if line.isdigit() and int(line) != int(keep_pid or -1):
                subprocess.run(["taskkill", "/PID", line, "/T", "/F"],
                               capture_output=True, timeout=10,
                               creationflags=_SVC_FLAGS)
                _svc_log("killed stray pc_bridge pid=%s" % line)
    except Exception as e:
        _svc_log("kill_stray failed: %s" % e)


def _svc_firewall_once():
    global _svc_firewall_done
    if _svc_firewall_done:
        return
    _svc_firewall_done = True
    try:
        script = os.path.join(_SVC_BRIDGE_DIR, "ensure_firewall.ps1")
        if os.path.isfile(script):
            subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-WindowStyle", "Hidden", "-File", script,
                 "-RuleName", "Executor-Allow-17701",
                 "-LocalPort", "17701-17708,17698,17699,17601-17610"],
                creationflags=_SVC_FLAGS, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
            _svc_log("firewall ensure launched")
    except Exception as e:
        _svc_log("firewall ensure failed: %s" % e)


def _svc_bridge_info():
    try:
        with open(_SVC_BRIDGE_STATUS, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _svc_start_bridge():
    global _svc_bridge_pid, _svc_bridge_started_at
    _svc_kill_stray_bridge(-1)
    p = _svc_start("bridge", [_SVC_NODE, os.path.join(_SVC_BRIDGE_DIR, "pc_bridge.mjs")],
                   _SVC_BRIDGE_DIR)
    if p:
        _svc_bridge_pid = p.pid
        _svc_bridge_started_at = time.time()
    return p


def ensure_relay_services():
    """挂件心跳里保活中转全套服务。返回各服务状态 dict。"""
    global _svc_bridge_pid, _svc_bridge_started_at
    if not _svc_lock.acquire(blocking=False):
        return {"busy": True}
    try:
        _svc_firewall_once()
        now = time.time()
        services = [
            ("hub", 17701, "http://127.0.0.1:17701/health",
             [_SVC_PY, os.path.join(HERE, "hub", "realtime_hub.py")], HERE),
            ("daemon", 17699, "http://127.0.0.1:17699/health",
             [_SVC_NODE, r"D:\ai-browser-helper\mcp-bridge\muse-daemon.mjs"],
             r"D:\ai-browser-helper\mcp-bridge"),
            ("local-agent", 8488, "http://127.0.0.1:8488/api/health",
             [r"D:\hub-runtime\Scripts\pythonw.exe", os.path.join(HERE, "local-agent", "server.py")],  # HIDE-WT-20261223 pythonw无控制台,防WT黑窗口
             os.path.join(HERE, "local-agent")),
        ]
        out = {}
        for name, port, url, argv, cwd in services:
            if _svc_http_ok(url):
                out[name] = "ok"
            elif _port_listening(port=port):
                # 端口有人听但健康没回：忙/启动中/端口耗尽假阴性，不重复拉起
                out[name] = "port_listening_skip"
            elif now - _svc_last_start.get(name, 0) > 30:
                out[name] = "started" if _svc_start(name, argv, cwd) else "start_failed"
            else:
                out[name] = "rate_limited"
        # pc_bridge：先认领现成活桥（不打断在线），死了/假活才重拉
        info = _svc_bridge_info()
        child = _svc_children.get("bridge")
        if child is not None and child.poll() is not None:
            _svc_bridge_pid = 0
        if info and int(info.get("pid") or 0) != int(_svc_bridge_pid or 0):
            ipid = int(info.get("pid") or 0)
            upd_age = (time.time() * 1000 - float(info.get("updated_at") or 0)) / 1000.0
            if ipid and _svc_alive(ipid) and info.get("registered_at") and upd_age <= 60:
                if _svc_bridge_pid and _svc_alive(_svc_bridge_pid):
                    _svc_kill_stray_bridge(ipid)
                _svc_bridge_pid = ipid
                _svc_bridge_started_at = float(info.get("registered_at")) / 1000.0
                _svc_log("adopted pc_bridge pid=%s" % ipid)
        if not _svc_bridge_pid or not _svc_alive(_svc_bridge_pid):
            if now - _svc_last_start.get("bridge", 0) > 10:
                out["bridge"] = "started" if _svc_start_bridge() else "start_failed"
            else:
                out["bridge"] = "rate_limited"
            return out
        fake = None
        if info and int(info.get("pid") or 0) == int(_svc_bridge_pid):
            if not info.get("registered_at") and now - _svc_bridge_started_at > 45:
                fake = "not_registered"
            elif info.get("updated_at") and (time.time() * 1000 - float(info["updated_at"])) / 1000.0 > 60:
                fake = "status_stale"
        elif not info and now - _svc_bridge_started_at > 45:
            fake = "status_missing"
        if fake:
            _svc_log("FAKE-ALIVE bridge pid=%s reason=%s -> restart" % (_svc_bridge_pid, fake))
            try:
                subprocess.run(["taskkill", "/PID", str(_svc_bridge_pid), "/T", "/F"],
                               capture_output=True, timeout=15, creationflags=_SVC_FLAGS)
            except Exception as e:
                _svc_log("taskkill bridge failed: %s" % e)
            try:
                if os.path.isfile(_SVC_BRIDGE_STATUS):
                    os.remove(_SVC_BRIDGE_STATUS)
            except Exception:
                pass
            _svc_bridge_pid = 0
            _svc_last_start["bridge"] = 0
            out["bridge"] = "restarted_fake_alive" if _svc_start_bridge() else "start_failed"
        else:
            out["bridge"] = "ok pid=%s" % _svc_bridge_pid
        return out
    except Exception:
        import traceback
        _svc_log("ensure_relay_services crashed:\n" + traceback.format_exc())
        return {"error": True}
    finally:
        _svc_lock.release()


def stop_relay_bridge():
    """挂件主动退出时停桥（与旧看门狗 intent_quit 语义一致）。"""
    pid = _svc_bridge_pid
    if not pid:
        info = _svc_bridge_info()
        pid = int((info or {}).get("pid") or 0)
    if pid and _svc_alive(pid):
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, timeout=10, creationflags=_SVC_FLAGS)
            _svc_log("stopped pc_bridge pid=%s on widget quit" % pid)
        except Exception:
            pass


def requeue_stale_ai():
    """回收 processing-ai 中超时未回执的任务（助手会话中途退出的兜底）。"""
    import subprocess as _sp
    script = os.path.join(RELAY_ROOT, "ai-dispatch.js")
    try:
        # 必须 CREATE_NO_WINDOW：心跳每 10 秒跑一次这个 node，
        # 不加就会每 10 秒蹦一个黑色命令行窗口（2026-12-20 用户反馈）。
        flags = _sp.CREATE_NO_WINDOW if os.name == "nt" else 0
        p = _sp.run([NODE_BIN, script, "--requeue"], capture_output=True, text=True,
                    cwd=RELAY_ROOT, timeout=30, creationflags=flags)
        if p.returncode == 0 and p.stdout.strip():
            return json.loads(p.stdout.strip().splitlines()[-1])
    except Exception:
        pass
    return []


def requeue_stale_shell(stale_sec=900):
    """回收 processing/（shell/file/program/desktop 等）中超时未回执的任务。
    hub 在执行中被杀时，任务会卡在 processing/；若已有同名回执则归档 done，
    否则移回 inbox 重跑。超过 stale_sec 才动，避免误伤正在执行的长任务。
    """
    d = _dirs()
    out = []
    try:
        files = [f for f in os.listdir(d["processing"]) if f.lower().endswith(".json")]
    except Exception:
        return out
    now = time.time()
    for name in files:
        try:
            p = os.path.join(d["processing"], name)
            age = now - os.path.getmtime(p)
            if age < stale_sec:
                continue
            base = os.path.splitext(name)[0]
            rcpt = os.path.join(d["outbox"], base + ".result.json")
            if os.path.exists(rcpt):
                os.rename(p, os.path.join(d["done"], name))  # 已回执，只归档
                out.append({"file": name, "action": "archived_done"})
            else:
                os.rename(p, os.path.join(d["inbox"], name))  # 无回执，重跑
                out.append({"file": name, "action": "requeued"})
        except Exception:
            continue
    return out


def write_heartbeat(green=True, last_receipt=None, muse_started=False):
    """每 10 秒写一次 heartbeat.json，供 Muse/界面判活。"""
    import datetime
    d = _dirs()
    ensure_dirs()
    try:
        ensure_webai_api()
    except Exception:
        pass
    try:
        requeue_stale_ai()
    except Exception:
        pass
    try:
        requeue_stale_shell()
    except Exception:
        pass
    try:
        inbox = [f for f in os.listdir(d["inbox"]) if f.lower().endswith(".json")]
    except Exception:
        inbox = []
    # AI 队列深度与助手状态（规格要求：heartbeat 含队列长度 + 各助手状态）
    ai_queues, assistants = {}, []
    try:
        reg = json.load(open(os.path.join(RELAY_ROOT, "assistants.json"), "r", encoding="utf-8"))
        for a in (reg.get("assistants") or []):
            aid = a.get("id")
            if not aid:
                continue
            qdir = os.path.join(RELAY_ROOT, "inbox-ai", str(aid))
            try:
                n = len([f for f in os.listdir(qdir) if f.lower().endswith(".json")])
            except Exception:
                n = 0
            ai_queues[aid] = n
            assistants.append({"id": aid, "name": a.get("name"),
                               "status": a.get("status"), "enabled": a.get("enabled")})
    except Exception:
        pass
    doc = {
        "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "green": bool(green),
        "executor": "up",
        "queue": len(inbox),
        "ai_queues": ai_queues,
        "assistants": assistants,
        "last_receipt": last_receipt,
        "muse_started": bool(muse_started),
    }
    try:
        import json as _json
        with open(os.path.join(RELAY_ROOT, "heartbeat.json"), "w", encoding="utf-8") as f:
            _json.dump(doc, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
    return doc


def _dirs():
    return {k: os.path.join(RELAY_ROOT, k)
            for k in ("inbox", "outbox", "processing", "done")}


def ensure_dirs():
    for d in _dirs().values():
        os.makedirs(d, exist_ok=True)


def green_light():
    """返回 (green, detail)。绿灯 = HTTP 2xx/3xx。"""
    try:
        with urlopen(GREEN_URL, timeout=GREEN_TIMEOUT) as r:
            return (200 <= r.status < 400), "status=%s" % r.status
    except Exception as e:
        return False, str(e)


def _decode(b):
    s = (b or b"").decode("utf-8", "replace")
    if s.count("\ufffd") >= 2:
        try:
            return (b or b"").decode("gb18030")
        except Exception:
            pass
    return s


def _truncate(s):
    s = s or ""
    if len(s) <= MAX_OUTPUT:
        return s
    return s[:MAX_OUTPUT] + "\n…[truncated %d chars]" % (len(s) - MAX_OUTPUT)


def _run_process(command, args, cwd, env, timeout, stdin_data=None):
    """同步跑子进程，返回与 relay.js 兼容的 result 字典。"""
    e = dict(os.environ)
    if env:
        e.update({str(k): str(v) for k, v in env.items()})
    try:
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        workdir = cwd if (cwd and os.path.isdir(cwd)) else (
            RELAY_ROOT if os.path.isdir(RELAY_ROOT) else HERE)
        p = subprocess.Popen(
            [command] + list(args or []), cwd=workdir, env=e,
            stdin=subprocess.PIPE if stdin_data is not None else None,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            shell=False, creationflags=flags,
        )
    except Exception as ex:
        return {"ok": False, "error": str(ex)}
    try:
        out, err = p.communicate(input=stdin_data, timeout=timeout)
        code = p.returncode
        return {"ok": code == 0, "exitCode": code,
                "stdout": _truncate(_decode(out)),
                "stderr": _truncate(_decode(err))}
    except subprocess.TimeoutExpired:
        p.kill()
        out, err = p.communicate()
        return {"ok": False, "error": "timeout after %ss" % timeout,
                "stdout": _truncate(_decode(out)),
                "stderr": _truncate(_decode(err))}


# ---------------------------------------------------------------------------
# 手脚（desktop）+ 直接跑代码（python/powershell）+ 长活（job）
# 2026-12-20 Ha 批准新增。desktop 用 ctypes Win32，不装新依赖。
# 防点错：click/type/key/drag/scroll 支持 expect_title，前台窗口标题不含
# 该串就拒绝执行并回报实际标题；执行后回报前台标题；screenshot 可选
# "before"/"after"/"both" 附带截图路径。
# ---------------------------------------------------------------------------

def _python_exe():
    """pythonw 没有控制台，跑代码优先同目录 python.exe。"""
    exe = os.environ.get("RELAY_PYTHON") or __import__("sys").executable or "python"
    if os.name == "nt" and os.path.basename(exe).lower() == "pythonw.exe":
        cand = os.path.join(os.path.dirname(exe), "python.exe")
        if os.path.exists(cand):
            return cand
    return exe


def _run_code(task, timeout):
    typ = str(task.get("type") or "").lower()
    code = task.get("code")
    if not isinstance(code, str) or not code.strip():
        raise ValueError("%s 任务缺少 code" % typ)
    env = dict(task.get("env") or {})
    if typ == "python":
        env.setdefault("PYTHONIOENCODING", "utf-8")
        args = ["-X", "utf8", "-"] + [str(a) for a in (task.get("args") or [])]
        return _run_process(_python_exe(), args, task.get("cwd"), env, timeout,
                            stdin_data=code.encode("utf-8"))
    # powershell：-Command - 从 stdin 读脚本，避免引号转义；先切 UTF-8 输出。
    ps = os.environ.get("RELAY_POWERSHELL", "powershell.exe")
    # -EncodedCommand（base64 UTF-16LE）：中文不乱码、不拼引号、无黑窗口
    import base64
    script = ("$ProgressPreference='SilentlyContinue'\n[Console]::OutputEncoding=[System.Text.Encoding]::UTF8\n"
              "$OutputEncoding=[System.Text.Encoding]::UTF8\n"
              "$PSDefaultParameterValues['Get-Content:Encoding']='UTF8'\n"
              "$PSDefaultParameterValues['Set-Content:Encoding']='UTF8'\n"
              "$PSDefaultParameterValues['Add-Content:Encoding']='UTF8'\n") + code
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return _run_process(ps, ["-NoProfile", "-NonInteractive",
                             "-ExecutionPolicy", "Bypass",
                             "-EncodedCommand", encoded],
                        task.get("cwd"), env, timeout)


# ---- job：长活后台跑，状态落盘 mcp-relay/jobs/<id>.json + <id>.log ----
_jobs = {}  # job_id -> Popen（本进程拉起的才能拿到退出码）


def _jobs_dir():
    d = os.path.join(RELAY_ROOT, "jobs")
    os.makedirs(d, exist_ok=True)
    return d


def _job_paths(job_id):
    import re
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(job_id or "")):
        raise ValueError("job_id 只许字母数字-_，1-64 字符")
    d = _jobs_dir()
    return (os.path.join(d, job_id + ".json"),
            os.path.join(d, job_id + ".log"))


def _job_meta(job_id):
    meta_path, log_path = _job_paths(job_id)
    if not os.path.exists(meta_path):
        return None, meta_path, log_path
    with open(meta_path, "r", encoding="utf-8") as f:
        return json.load(f), meta_path, log_path


def _pid_alive(pid):
    if not pid:
        return False
    if os.name != "nt":
        try:
            os.kill(int(pid), 0)
            return True
        except Exception:
            return False
    import ctypes
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
            return False
        return code.value == 259  # STILL_ACTIVE
    finally:
        k32.CloseHandle(h)


def _job_status(job_id):
    meta, _, log_path = _job_meta(job_id)
    if meta is None:
        return {"ok": False, "error": "job 不存在: %s" % job_id}
    p = _jobs.get(job_id)
    exit_code = meta.get("exitCode")
    if p is not None and p.poll() is not None:
        exit_code = p.returncode
    running = _pid_alive(meta.get("pid")) and exit_code is None
    return {"ok": True, "job_id": job_id, "pid": meta.get("pid"),
            "running": running, "exitCode": exit_code,
            "startedAt": meta.get("startedAt"), "log": log_path,
            "desc": meta.get("desc"), "stopped": bool(meta.get("stopped"))}


def _run_job(task):
    op = str(task.get("op") or "start").lower()
    if op == "start":
        job_id = str(task.get("job_id") or task.get("id") or uuid.uuid4().hex[:12])
        meta_path, log_path = _job_paths(job_id)
        if os.path.exists(meta_path) and _job_status(job_id).get("running"):
            return {"ok": False, "error": "job 已在运行: %s" % job_id}
        code = task.get("code")
        command = task.get("command", task.get("cmd"))
        lang = str(task.get("lang") or ("python" if code else "shell")).lower()
        env = dict(os.environ)
        env.update({str(k): str(v) for k, v in (task.get("env") or {}).items()})
        stdin_data = None
        if code:
            if lang == "python":
                env.setdefault("PYTHONIOENCODING", "utf-8")
                argv = [_python_exe(), "-X", "utf8", "-"]
                stdin_data = str(code).encode("utf-8")
            elif lang == "powershell":
                import base64
                _script = ("$ProgressPreference='SilentlyContinue'\n[Console]::OutputEncoding=[System.Text.Encoding]::UTF8\n"
                           "$OutputEncoding=[System.Text.Encoding]::UTF8\n"
                           "$PSDefaultParameterValues['Get-Content:Encoding']='UTF8'\n"
                           + str(code))
                argv = [os.environ.get("RELAY_POWERSHELL", "powershell.exe"),
                        "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-ExecutionPolicy",
                        "Bypass", "-EncodedCommand",
                        base64.b64encode(_script.encode("utf-16-le")).decode("ascii")]
            else:
                raise ValueError("job lang 只支持 python/powershell，或用 command")
            desc = "%s code (%d chars)" % (lang, len(str(code)))
        elif command:
            if os.name == "nt":
                argv = [os.environ.get("ComSpec", "cmd.exe"), "/d", "/s", "/c", str(command)]
            else:
                argv = ["/bin/sh", "-c", str(command)]
            desc = str(command)[:200]
        else:
            raise ValueError("job start 缺少 command 或 code")
        logf = open(log_path, "ab")
        flags = 0
        if os.name == "nt":
            flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        p = subprocess.Popen(argv, cwd=task.get("cwd") or RELAY_ROOT, env=env,
                             stdin=subprocess.PIPE if stdin_data else subprocess.DEVNULL,
                             stdout=logf, stderr=subprocess.STDOUT,
                             creationflags=flags)
        if stdin_data:
            try:
                p.stdin.write(stdin_data)
                p.stdin.close()
            except Exception:
                pass
        _jobs[job_id] = p
        meta = {"job_id": job_id, "pid": p.pid, "desc": desc,
                "startedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "log": log_path}
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
        return {"ok": True, "job_id": job_id, "pid": p.pid, "log": log_path,
                "running": True}
    job_id = str(task.get("job_id") or "")
    if not job_id:
        raise ValueError("job %s 缺少 job_id" % op)
    if op == "status":
        return _job_status(job_id)
    if op == "log":
        meta, _, log_path = _job_meta(job_id)
        if meta is None:
            return {"ok": False, "error": "job 不存在: %s" % job_id}
        lines = int(task.get("lines") or 100)
        try:
            with open(log_path, "r", encoding="utf-8", errors="replace") as f:
                tail = f.read().splitlines()[-lines:]
        except Exception:
            tail = []
        st = _job_status(job_id)
        return {"ok": True, "job_id": job_id, "running": st.get("running"),
                "exitCode": st.get("exitCode"), "log_tail": _truncate("\n".join(tail))}
    if op == "stop":
        meta, meta_path, _ = _job_meta(job_id)
        if meta is None:
            return {"ok": False, "error": "job 不存在: %s" % job_id}
        pid = meta.get("pid")
        if _pid_alive(pid):
            if os.name == "nt":
                flags = subprocess.CREATE_NO_WINDOW
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                               capture_output=True, timeout=15, creationflags=flags)
            else:
                try:
                    os.kill(int(pid), 15)
                except Exception:
                    pass
        for _ in range(20):
            if not _pid_alive(pid):
                break
            time.sleep(0.1)
        meta["stopped"] = True
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
        return {"ok": True, "job_id": job_id, "pid": pid,
                "running": _pid_alive(pid), "stopped": True}
    raise ValueError("未知 job.op: %s" % op)


# ---- desktop：ctypes Win32 鼠标/键盘/窗口/截图 ----
def _u32():
    import ctypes
    return ctypes.windll.user32


def _win_title(hwnd):
    import ctypes
    u = _u32()
    n = u.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _foreground():
    u = _u32()
    hwnd = u.GetForegroundWindow()
    return hwnd, (_win_title(hwnd) if hwnd else "")


def _desktop_windows():
    import ctypes
    u = _u32()
    fg, _ = _foreground()
    out = []

    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(hwnd, _lparam):
        if u.IsWindowVisible(hwnd):
            title = _win_title(hwnd)
            if title:
                r = RECT()
                u.GetWindowRect(hwnd, ctypes.byref(r))
                pid = ctypes.c_ulong()
                u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                out.append({"hwnd": int(hwnd), "title": title, "pid": pid.value,
                            "x": r.left, "y": r.top,
                            "width": r.right - r.left, "height": r.bottom - r.top,
                            "foreground": int(hwnd) == int(fg or 0),
                            "minimized": bool(u.IsIconic(hwnd))})
        return True

    u.EnumWindows(cb, 0)
    return out


def _desktop_focus(title_sub):
    import ctypes
    u = _u32()
    sub = str(title_sub or "").lower()
    if not sub:
        raise ValueError("desktop focus 缺少 title")
    match = None
    for w in _desktop_windows():
        if sub in w["title"].lower():
            match = w
            break
    if not match:
        return {"ok": False, "error": "找不到标题含 %r 的窗口" % title_sub}
    hwnd = match["hwnd"]
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, 9)  # SW_RESTORE
    # 前台锁绕过：临时挂到当前前台线程输入队列
    fg = u.GetForegroundWindow()
    cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
    fg_tid = u.GetWindowThreadProcessId(fg, None) if fg else 0
    attached = False
    if fg_tid and fg_tid != cur_tid:
        attached = bool(u.AttachThreadInput(cur_tid, fg_tid, True))
    try:
        u.BringWindowToTop(hwnd)
        u.SetForegroundWindow(hwnd)
    finally:
        if attached:
            u.AttachThreadInput(cur_tid, fg_tid, False)
    time.sleep(0.25)
    _, fg_title = _foreground()
    return {"ok": sub in fg_title.lower(), "hwnd": hwnd,
            "title": match["title"], "foreground_title": fg_title}


def _save_png(path, width, height, bgra):
    """32bpp BGRA 原始像素 -> PNG（zlib 手写，不依赖 PIL）。"""
    import struct
    import zlib
    rows = []
    stride = width * 4
    for y in range(height):
        row = bgra[y * stride:(y + 1) * stride]
        rgb = bytearray(width * 3)
        rgb[0::3] = row[2::4]
        rgb[1::3] = row[1::4]
        rgb[2::3] = row[0::4]
        rows.append(b"\x00" + bytes(rgb))
    raw = b"".join(rows)

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 6))
           + chunk(b"IEND", b""))
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as f:
        f.write(png)
    return len(png)


def _desktop_screenshot(task):
    import ctypes
    u = _u32()
    g = ctypes.windll.gdi32
    x = int(task.get("x") or u.GetSystemMetrics(76))    # SM_XVIRTUALSCREEN
    y = int(task.get("y") or u.GetSystemMetrics(77))    # SM_YVIRTUALSCREEN
    w = int(task.get("width") or u.GetSystemMetrics(78))
    h = int(task.get("height") or u.GetSystemMetrics(79))
    path = task.get("path")
    if not path:
        shots = os.path.join(RELAY_ROOT, "shots")
        os.makedirs(shots, exist_ok=True)
        path = os.path.join(shots, "shot-%s.png" %
                            time.strftime("%Y%m%d-%H%M%S", time.localtime()))
    elif not os.path.isabs(path):
        path = os.path.join(RELAY_ROOT, path)
    hdc_screen = u.GetDC(0)
    hdc_mem = g.CreateCompatibleDC(hdc_screen)
    hbmp = g.CreateCompatibleBitmap(hdc_screen, w, h)
    g.SelectObject(hdc_mem, hbmp)
    g.BitBlt(hdc_mem, 0, 0, w, h, hdc_screen, x, y, 0x00CC0020)  # SRCCOPY

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", ctypes.c_ulong), ("biWidth", ctypes.c_long),
                    ("biHeight", ctypes.c_long), ("biPlanes", ctypes.c_ushort),
                    ("biBitCount", ctypes.c_ushort), ("biCompression", ctypes.c_ulong),
                    ("biSizeImage", ctypes.c_ulong), ("biXPelsPerMeter", ctypes.c_long),
                    ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", ctypes.c_ulong),
                    ("biClrImportant", ctypes.c_ulong)]

    bmi = BITMAPINFOHEADER()
    bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.biWidth = w
    bmi.biHeight = -h  # 自上而下
    bmi.biPlanes = 1
    bmi.biBitCount = 32
    buf = ctypes.create_string_buffer(w * h * 4)
    got = g.GetDIBits(hdc_mem, hbmp, 0, h, buf, ctypes.byref(bmi), 0)
    g.DeleteObject(hbmp)
    g.DeleteDC(hdc_mem)
    u.ReleaseDC(0, hdc_screen)
    if not got:
        return {"ok": False, "error": "GetDIBits 失败"}
    size = _save_png(path, w, h, buf.raw)
    _, fg_title = _foreground()
    return {"ok": True, "path": path, "width": w, "height": h,
            "bytes": size, "foreground_title": fg_title}


def _send_mouse(flags, data=0):
    import ctypes
    u = _u32()

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long),
                    ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
                    ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_void_p)]

    class INPUT(ctypes.Structure):
        class _U(ctypes.Union):
            _fields_ = [("mi", MOUSEINPUT)]
        _anonymous_ = ("u",)
        _fields_ = [("type", ctypes.c_ulong), ("u", _U)]

    inp = INPUT()
    inp.type = 0  # INPUT_MOUSE
    inp.mi.dwFlags = flags
    inp.mi.mouseData = data & 0xFFFFFFFF
    u.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def _send_key_vk(vk, up=False):
    import ctypes
    u = _u32()

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort),
                    ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                    ("dwExtraInfo", ctypes.c_void_p)]

    class INPUT(ctypes.Structure):
        class _U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT)]
        _anonymous_ = ("u",)
        _fields_ = [("type", ctypes.c_ulong), ("u", _U)]

    inp = INPUT()
    inp.type = 1  # INPUT_KEYBOARD
    inp.ki.wVk = vk
    inp.ki.dwFlags = 0x0002 if up else 0  # KEYEVENTF_KEYUP
    u.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def _type_text(text):
    """KEYEVENTF_UNICODE 逐字打，中文/emoji 都能打，不走剪贴板。"""
    import ctypes
    u = _u32()

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort),
                    ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                    ("dwExtraInfo", ctypes.c_void_p)]

    class INPUT(ctypes.Structure):
        class _U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT)]
        _anonymous_ = ("u",)
        _fields_ = [("type", ctypes.c_ulong), ("u", _U)]

    data = str(text).encode("utf-16-le", "surrogatepass")
    units = [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]
    for unit in units:
        for up in (False, True):
            inp = INPUT()
            inp.type = 1
            inp.ki.wScan = unit
            inp.ki.dwFlags = 0x0004 | (0x0002 if up else 0)  # UNICODE | KEYUP
            u.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        time.sleep(0.005)


_VK = {"enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09,
       "space": 0x20, "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
       "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
       "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
       "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12,
       "win": 0x5B, "meta": 0x5B}
for _i in range(1, 13):
    _VK["f%d" % _i] = 0x6F + _i


def _press_keys(spec):
    parts = [p.strip().lower() for p in str(spec).split("+") if p.strip()]
    if not parts:
        raise ValueError("desktop key 缺少 keys")
    vks = []
    for p in parts:
        if p in _VK:
            vks.append(_VK[p])
        elif len(p) == 1 and p.isalnum():
            vks.append(ord(p.upper()))
        else:
            raise ValueError("不认识的键: %s" % p)
    for vk in vks:
        _send_key_vk(vk)
        time.sleep(0.03)
    for vk in reversed(vks):
        _send_key_vk(vk, up=True)
        time.sleep(0.03)


def _run_desktop(task):
    if os.name != "nt":
        return {"ok": False, "error": "desktop 只支持 Windows"}
    op = str(task.get("op") or "").lower()
    u = _u32()
    if op == "windows":
        _, fg_title = _foreground()
        return {"ok": True, "windows": _desktop_windows(),
                "foreground_title": fg_title}
    if op == "screenshot":
        return _desktop_screenshot(task)
    if op == "focus":
        return _desktop_focus(task.get("title"))
    # 以下为输入类操作：可选 focus_title 先激活，再过 expect_title 防点错闸
    if task.get("focus_title"):
        fr = _desktop_focus(task.get("focus_title"))
        if not fr.get("ok"):
            return {"ok": False, "error": "focus_title 激活失败，拒绝执行",
                    "focus": fr}
    expect = task.get("expect_title")
    _, fg_title = _foreground()
    if expect and str(expect).lower() not in fg_title.lower():
        return {"ok": False, "error": "expect_title 不匹配，拒绝执行",
                "expect_title": expect, "foreground_title": fg_title}
    shots = {}
    want_shot = str(task.get("screenshot") or "").lower()
    if want_shot in ("before", "both"):
        shots["screenshot_before"] = _desktop_screenshot({}).get("path")
    x, y = task.get("x"), task.get("y")

    def move_to(px, py):
        u.SetCursorPos(int(px), int(py))
        time.sleep(0.05)

    if op == "move":
        move_to(x, y)
    elif op in ("click", "double_click", "right_click"):
        if x is not None and y is not None:
            move_to(x, y)
        btn = str(task.get("button") or ("right" if op == "right_click" else "left")).lower()
        down, upf = (0x0008, 0x0010) if btn == "right" else (0x0002, 0x0004)
        times = 2 if (op == "double_click" or task.get("double")) else 1
        for _ in range(times):
            _send_mouse(down)
            time.sleep(0.05)
            _send_mouse(upf)
            time.sleep(0.08)
    elif op == "scroll":
        if x is not None and y is not None:
            move_to(x, y)
        delta = int(task.get("delta") or task.get("amount") or -3)
        _send_mouse(0x0800, delta * 120)  # MOUSEEVENTF_WHEEL
    elif op == "drag":
        x2, y2 = task.get("x2"), task.get("y2")
        if None in (x, y, x2, y2):
            raise ValueError("desktop drag 需要 x,y,x2,y2")
        steps = max(2, int(task.get("steps") or 20))
        move_to(x, y)
        _send_mouse(0x0002)
        time.sleep(0.1)
        for i in range(1, steps + 1):
            move_to(x + (x2 - x) * i / steps, y + (y2 - y) * i / steps)
            time.sleep(0.02)
        _send_mouse(0x0004)
    elif op == "type":
        text = task.get("text")
        if not isinstance(text, str) or text == "":
            raise ValueError("desktop type 缺少 text")
        _type_text(text)
    elif op == "key":
        _press_keys(task.get("keys") or task.get("key"))
    else:
        raise ValueError("未知 desktop.op: %s" % op)
    time.sleep(0.2)
    if want_shot in ("after", "both"):
        shots["screenshot_after"] = _desktop_screenshot({}).get("path")
    _, fg_after = _foreground()
    return {"ok": True, "op": op, "foreground_title": fg_after, **shots}


# ---- ssh/scp：系统 OpenSSH，密钥/config 认证，禁密码 ----
def _ssh_bin(name):
    if os.name == "nt":
        cand = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                            "System32", "OpenSSH", name + ".exe")
        if os.path.exists(cand):
            return cand
    return name


def _ssh_target(task):
    if task.get("password"):
        raise ValueError("任务单不许传密码：只用密钥/~/.ssh/config 认证")
    host = str(task.get("host") or "").strip()
    if not host or host.startswith("-") or any(c in host for c in " \t;|&"):
        raise ValueError("ssh 缺少合法 host（可用 ~/.ssh/config 别名）")
    user = str(task.get("user") or "").strip()
    if user and (user.startswith("-") or any(c in user for c in " \t;|&@")):
        raise ValueError("ssh user 不合法")
    return (user + "@" + host) if user else host


def _ssh_opts(task):
    # BatchMode 防卡密码提示；accept-new 首次自动记指纹、变更仍拒绝；
    # 任务单可显式 strict_host_key_checking 覆盖（如 yes 沿用严格校验）。
    strict = str(task.get("strict_host_key_checking") or "accept-new")
    if strict not in ("accept-new", "yes", "no", "ask"):
        raise ValueError("strict_host_key_checking 只许 accept-new/yes/no/ask")
    opts = ["-o", "BatchMode=yes",
            "-o", "StrictHostKeyChecking=" + strict,
            "-o", "ConnectTimeout=%d" % int(task.get("connect_timeout") or 10)]
    if task.get("port"):
        opts += ["-p", str(int(task["port"]))]
    if task.get("identity_file"):
        opts += ["-i", str(task["identity_file"])]
    return opts


def _run_ssh(task, timeout):
    typ = str(task.get("type") or "").lower()
    target = _ssh_target(task)
    if typ == "ssh":
        command = task.get("command", task.get("cmd"))
        if not isinstance(command, str) or not command.strip():
            raise ValueError("ssh 任务缺少 command")
        argv = [_ssh_bin("ssh")] + _ssh_opts(task) + [target, command]
        return _run_process(argv[0], argv[1:], task.get("cwd"), task.get("env"), timeout)
    # scp：put 本地->远程，get 远程->本地
    local = task.get("local") or task.get("local_path")
    remote = task.get("remote") or task.get("remote_path")
    if not local or not remote:
        raise ValueError("scp 任务缺少 local/remote")
    local_abs = local if os.path.isabs(local) else os.path.join(RELAY_ROOT, local)
    opts = _ssh_opts(task)
    # scp 端口参数是大写 -P，修正 _ssh_opts 里的 -p
    opts = ["-P" if o == "-p" else o for o in opts]
    if typ == "scp_put":
        if not os.path.exists(local_abs):
            return {"ok": False, "error": "本地文件不存在: %s" % local_abs}
        src, dst = local_abs, target + ":" + str(remote)
        size = os.path.getsize(local_abs) if os.path.isfile(local_abs) else None
    else:
        src, dst = target + ":" + str(remote), local_abs
        size = None
        parent = os.path.dirname(local_abs)
        if parent:
            os.makedirs(parent, exist_ok=True)
    result = _run_process(_ssh_bin("scp"), opts + [src, dst],
                          task.get("cwd"), task.get("env"), timeout)
    if result.get("ok"):
        if typ == "scp_get" and os.path.isfile(local_abs):
            size = os.path.getsize(local_abs)
        result["bytes"] = size
        result["local"] = local_abs
        result["remote"] = str(remote)
    return result


def _run_clipboard(task):
    """剪贴板读写（Windows）。op=read 返回文本；op=write 写入 text。"""
    if os.name != "nt":
        return {"ok": False, "error": "clipboard 只支持 Windows"}
    op = str(task.get("op") or "read").lower()
    import ctypes
    from ctypes import wintypes
    u32 = ctypes.windll.user32
    k32 = ctypes.windll.kernel32
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    if not u32.OpenClipboard(None):
        return {"ok": False, "error": "OpenClipboard 失败"}
    try:
        if op == "read":
            h = u32.GetClipboardData(CF_UNICODETEXT)
            if not h:
                return {"ok": True, "text": "", "empty": True}
            ptr = k32.GlobalLock(h)
            try:
                text = ctypes.wstring_at(ptr)
            finally:
                k32.GlobalUnlock(h)
            return {"ok": True, "text": _truncate(text)}
        if op == "write":
            text = str(task.get("text") or "")
            u32.EmptyClipboard()
            buf = ctypes.create_unicode_buffer(text)
            size = ctypes.sizeof(buf)
            h = k32.GlobalAlloc(GMEM_MOVEABLE, size)
            ptr = k32.GlobalLock(h)
            ctypes.memmove(ptr, buf, size)
            k32.GlobalUnlock(h)
            if not u32.SetClipboardData(CF_UNICODETEXT, h):
                return {"ok": False, "error": "SetClipboardData 失败"}
            return {"ok": True, "chars": len(text)}
        return {"ok": False, "error": "clipboard op 只支持 read/write"}
    finally:
        u32.CloseClipboard()


def _run_notify(task):
    """Windows 桌面通知（气泡）。title/body。"""
    if os.name != "nt":
        return {"ok": False, "error": "notify 只支持 Windows"}
    title = str(task.get("title") or "签到中心")
    body = str(task.get("body") or task.get("text") or "")
    import base64
    script = (
        "Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing;"
        "$n=New-Object System.Windows.Forms.NotifyIcon;"
        "$n.Icon=[System.Drawing.SystemIcons]::Information; $n.Visible=$true;"
        "$n.ShowBalloonTip(5000, %r, %r, [System.Windows.Forms.ToolTipIcon]::Info);"
        "Start-Sleep -Seconds 6; $n.Dispose()" % (title, body))
    argv = [os.environ.get("RELAY_POWERSHELL", "powershell.exe"), "-NoProfile",
            "-NonInteractive", "-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass", "-EncodedCommand",
            base64.b64encode(script.encode("utf-16-le")).decode("ascii")]
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    subprocess.Popen(argv, creationflags=flags,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"ok": True, "title": title}


def _run_sysinfo(task):
    """系统信息：CPU/内存/磁盘/进程数。"""
    import shutil
    info = {"ok": True, "os": os.name}
    try:
        info["cpu_count"] = os.cpu_count()
    except Exception:
        pass
    for drive in ("C:\\", "D:\\", "F:\\"):
        try:
            du = shutil.disk_usage(drive)
            info["disk_" + drive[0]] = {"total_gb": round(du.total/1e9, 1),
                                        "free_gb": round(du.free/1e9, 1)}
        except Exception:
            pass
    if os.name == "nt":
        try:
            import ctypes
            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            ms = MS(); ms.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
            info["mem_total_gb"] = round(ms.ullTotalPhys/1e9, 1)
            info["mem_free_gb"] = round(ms.ullAvailPhys/1e9, 1)
            info["mem_load_pct"] = ms.dwMemoryLoad
        except Exception:
            pass
    return info


def _run_process_mgmt(task):
    """进程管理：op=list 列进程(name/pid/mem)，op=kill 按 pid 或 name 结束。"""
    op = str(task.get("op") or "list").lower()
    if op == "list":
        if os.name == "nt":
            r = _run_process("tasklist", ["/fo", "csv", "/nh"], None, None, 30)
            procs = []
            for line in (r.get("stdout") or "").splitlines():
                parts = [x.strip().strip('"') for x in line.split('","')]
                if len(parts) >= 5:
                    procs.append({"name": parts[0], "pid": parts[1], "mem": parts[4]})
            name_filter = str(task.get("name") or "").lower()
            if name_filter:
                procs = [x for x in procs if name_filter in x["name"].lower()]
            return {"ok": True, "count": len(procs), "processes": procs[:200]}
        r = _run_process("ps", ["-eo", "pid,comm,rss"], None, None, 30)
        return {"ok": True, "stdout": _truncate(r.get("stdout") or "")}
    if op == "kill":
        pid = task.get("pid")
        name = task.get("name")
        if os.name == "nt":
            args = ["/F"]
            if pid:
                args += ["/PID", str(pid)]
            elif name:
                args += ["/IM", str(name)]
            else:
                return {"ok": False, "error": "kill 缺少 pid/name"}
            return _run_process("taskkill", args, None, None, 30)
        return {"ok": False, "error": "kill 只支持 Windows"}
    return {"ok": False, "error": "process op 只支持 list/kill"}


def _run_http(task):
    """HTTP 请求：method/url/headers/body，返回 status 和文本（截断）。"""
    from urllib.request import Request, urlopen
    from urllib.error import HTTPError
    url = str(task.get("url") or "")
    if not url.startswith(("http://", "https://")):
        return {"ok": False, "error": "http 缺少合法 url"}
    method = str(task.get("method") or "GET").upper()
    body = task.get("body")
    data = body.encode("utf-8") if isinstance(body, str) else None
    req = Request(url, data=data, method=method,
                  headers={str(k): str(v) for k, v in (task.get("headers") or {}).items()})
    timeout = float(task.get("timeoutSec") or 30)
    try:
        with urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", "replace")
            return {"ok": True, "status": resp.status, "url": resp.geturl(),
                    "text": _truncate(text)}
    except HTTPError as e:
        return {"ok": False, "status": e.code,
                "text": _truncate(e.read().decode("utf-8", "replace"))}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def _run_browser_probe(task):
    """浏览器桥探活：扫 AI好帮手桥端口 17601-17610 哪些在听。"""
    ports = []
    for port in range(17601, 17611):
        if _port_listening(port=port):
            ports.append(port)
    return {"ok": True, "bridge_ports_listening": ports,
            "note": "完整浏览器控制走 AI好帮手 MCP 工具；此探活确认桥在线"}


def _find_hwnd(title):
    """按标题子串找窗口句柄。"""
    u = _u32()
    found = []
    import ctypes
    from ctypes import wintypes
    def cb(hwnd, _):
        if u.IsWindowVisible(hwnd):
            n = u.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(hwnd, buf, n + 1)
                if str(title).lower() in buf.value.lower():
                    found.append((hwnd, buf.value))
        return True
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    u.EnumWindows(WNDENUMPROC(cb), 0)
    return found[0] if found else (None, None)


def _run_window(task):
    """窗口管理：op=minimize/maximize/restore/close/move/resize/rect/displays/pixel。"""
    if os.name != "nt":
        return {"ok": False, "error": "window 只支持 Windows"}
    op = str(task.get("op") or "").lower()
    u = _u32()
    if op == "displays":
        return {"ok": True, "screen_w": u.GetSystemMetrics(0),
                "screen_h": u.GetSystemMetrics(1),
                "virtual_w": u.GetSystemMetrics(78), "virtual_h": u.GetSystemMetrics(79),
                "monitors": u.GetSystemMetrics(80)}
    if op == "pixel":
        x, y = int(task.get("x") or 0), int(task.get("y") or 0)
        hdc = u.GetDC(None)
        try:
            c = u.GetPixel(hdc, x, y)
        finally:
            u.ReleaseDC(None, hdc)
        return {"ok": True, "x": x, "y": y,
                "rgb": [c & 0xFF, (c >> 8) & 0xFF, (c >> 16) & 0xFF]}
    hwnd, title = _find_hwnd(task.get("title") or "")
    if not hwnd:
        return {"ok": False, "error": "没找到窗口: %s" % task.get("title")}
    SW = {"minimize": 6, "maximize": 3, "restore": 9}
    if op in SW:
        u.ShowWindow(hwnd, SW[op])
        return {"ok": True, "title": title, "op": op}
    if op == "close":
        u.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        return {"ok": True, "title": title, "op": op}
    if op in ("move", "resize"):
        import ctypes
        from ctypes import wintypes
        r = wintypes.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(r))
        x = int(task.get("x", r.left)); y = int(task.get("y", r.top))
        w = int(task.get("w", r.right - r.left)); h = int(task.get("h", r.bottom - r.top))
        u.MoveWindow(hwnd, x, y, w, h, True)
        return {"ok": True, "title": title, "rect": [x, y, w, h]}
    if op == "rect":
        import ctypes
        from ctypes import wintypes
        r = wintypes.RECT()
        u.GetWindowRect(hwnd, ctypes.byref(r))
        return {"ok": True, "title": title,
                "rect": [r.left, r.top, r.right - r.left, r.bottom - r.top]}
    return {"ok": False, "error": "window op 不支持: %s" % op}


def _run_wait(task):
    """等待条件：op=window 标题出现/消失，op=sleep 秒。timeoutSec 默认30。"""
    op = str(task.get("op") or "sleep").lower()
    timeout = float(task.get("timeoutSec") or 30)
    if op == "sleep":
        time.sleep(min(timeout, 120))
        return {"ok": True, "slept": min(timeout, 120)}
    if op == "window":
        want = str(task.get("state") or "appear").lower() == "appear"
        deadline = time.time() + timeout
        while time.time() < deadline:
            hwnd, title = _find_hwnd(task.get("title") or "")
            if bool(hwnd) == want:
                return {"ok": True, "title": title, "state": "appear" if want else "gone"}
            time.sleep(0.5)
        return {"ok": False, "error": "等待超时: %s" % task.get("title")}
    return {"ok": False, "error": "wait op 只支持 sleep/window"}


def _run_batch(task):
    """批量执行子任务列表，顺序执行，汇总回执。stop_on_error 可选。"""
    subs = task.get("tasks") or []
    results = []
    for sub in subs:
        if not isinstance(sub, dict):
            results.append({"ok": False, "error": "子任务必须是对象"})
            continue
        try:
            r = execute_task(sub)
        except Exception as e:
            r = {"ok": False, "error": str(e)}
        results.append(r)
        if task.get("stop_on_error") and not r.get("ok"):
            break
    return {"ok": all(r.get("ok") for r in results), "count": len(results),
            "results": results}


def execute_task(task):
    """执行单个任务对象，返回与 relay.js 兼容的 result 字典。"""
    if not isinstance(task, dict):
        raise ValueError("任务必须是 JSON 对象")
    typ = str(task.get("type") or "").lower()
    tid = str(task.get("id") or uuid.uuid4())
    timeout = float(task.get("timeoutMs") or TASK_TIMEOUT * 1000) / 1000.0
    if typ == "shell":
        command = task.get("command", task.get("cmd"))
        if not isinstance(command, str) or not command.strip():
            raise ValueError("shell 任务缺少 command/cmd")
        if os.name == "nt":
            comspec = os.environ.get("ComSpec", "cmd.exe")
            result = _run_process(comspec, ["/d", "/s", "/c", "chcp 65001 >nul & " + command],
                                  task.get("cwd"), task.get("env"), timeout)
        else:
            result = _run_process("/bin/sh", ["-c", command],
                                  task.get("cwd"), task.get("env"), timeout)
    elif typ == "program":
        command = task.get("command", task.get("path", task.get("program")))
        if not isinstance(command, str) or not command.strip():
            raise ValueError("program 任务缺少 command/program/path")
        result = _run_process(command, task.get("args"), task.get("cwd"),
                              task.get("env"), timeout)
        # Windows 已知怪癖：explorer.exe 把 shell: 文件夹交给已运行的 shell 后
        # 返回码常为 1，窗口其实已打开。仅对 explorer.exe 做窄口径修正，
        # 并在回执里保留原始 exitCode，绝不掩盖真实失败。
        if (os.name == "nt" and os.path.basename(str(command).lower()) == "explorer.exe"
                and result.get("exitCode") == 1
                and not result.get("stdout") and not result.get("stderr")):
            result["ok"] = True
            result["note"] = "explorer.exe exit=1 treated as launched (shell handoff)"
    elif typ in ("python", "powershell"):
        result = _run_code(task, timeout)
    elif typ == "desktop":
        result = _run_desktop(task)
    elif typ == "clipboard":
        result = _run_clipboard(task)
    elif typ == "notify":
        result = _run_notify(task)
    elif typ == "sysinfo":
        result = _run_sysinfo(task)
    elif typ == "process":
        result = _run_process_mgmt(task)
    elif typ == "http":
        result = _run_http(task)
    elif typ == "browser":
        result = _run_browser_probe(task)
    elif typ == "window":
        result = _run_window(task)
    elif typ == "wait":
        result = _run_wait(task)
    elif typ == "batch":
        result = _run_batch(task)
    elif typ == "job":
        result = _run_job(task)
    elif typ in ("ssh", "scp_put", "scp_get"):
        result = _run_ssh(task, timeout)
    elif typ == "file":
        op = str(task.get("op") or "").lower()
        rel = task.get("path", task.get("file"))
        if not rel:
            raise ValueError("file 任务缺少 path/file")
        target = rel if os.path.isabs(rel) else os.path.join(RELAY_ROOT, rel)
        content = task.get("content")
        try:
            if op == "read":
                with open(target, "r", encoding="utf-8") as f:
                    result = {"ok": True, "content": _truncate(f.read())}
            elif op == "write":
                if not isinstance(content, str):
                    raise ValueError("file.write 缺少 content")
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "w", encoding="utf-8") as f:
                    f.write(content)
                result = {"ok": True, "bytes": len(content.encode("utf-8"))}
            elif op == "append":
                if not isinstance(content, str):
                    raise ValueError("file.append 缺少 content")
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "a", encoding="utf-8") as f:
                    f.write(content)
                result = {"ok": True, "bytes": len(content.encode("utf-8"))}
            elif op in ("delete", "remove"):
                if os.path.isdir(target):
                    import shutil
                    shutil.rmtree(target)
                elif os.path.exists(target):
                    os.remove(target)
                result = {"ok": True}
            elif op == "list":
                result = {"ok": True, "entries": os.listdir(target)}
            elif op in ("copy", "move"):
                dest = task.get("dest") or task.get("to") or task.get("target_path")
                if not dest:
                    raise ValueError("file.%s 缺少 dest" % op)
                dest = dest if os.path.isabs(dest) else os.path.join(RELAY_ROOT, dest)
                import shutil
                parent = os.path.dirname(dest)
                if parent:
                    os.makedirs(parent, exist_ok=True)
                if op == "copy":
                    if os.path.isdir(target):
                        shutil.copytree(target, dest)
                    else:
                        shutil.copy2(target, dest)
                else:
                    shutil.move(target, dest)
                result = {"ok": True, "dest": dest}
            elif op == "mkdir":
                os.makedirs(target, exist_ok=True)
                result = {"ok": True, "path": target}
            elif op == "exists":
                result = {"ok": True, "exists": os.path.exists(target), "path": target}
            elif op == "stat":
                st = os.stat(target)
                result = {"ok": True, "path": target, "size": st.st_size,
                          "is_dir": os.path.isdir(target),
                          "mtime": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                                 time.gmtime(st.st_mtime))}
            else:
                raise ValueError("未知 file.op: %s" % op)
        except Exception as ex:
            result = {"ok": False, "error": str(ex)}
    else:
        raise ValueError("未知任务 type: %s" % typ)
    return {"id": tid, "type": typ, **result,
            "finishedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


def write_receipt(source, record):
    ensure_dirs()
    base = os.path.splitext(os.path.basename(source))[0]
    out = os.path.join(_dirs()["outbox"], base + ".result.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
    try:
        webai_log("receipt", source=record.get("source"), ok=record.get("ok"),
                  error=str(record.get("error") or "")[:300])
    except Exception:
        pass
    return out


_completed_cache = {"key": None, "ids": set()}


def _completed_ids():
    """已出过回执的任务标识集合。outbox 没变就用缓存。"""
    try:
        _od = _dirs()["outbox"]
        _key = (os.path.getmtime(_od), len(os.listdir(_od)))
        if _completed_cache["key"] == _key:
            return set(_completed_cache["ids"])
    except Exception:
        _key = None
    ids = set()
    d = _dirs()
    try:
        for f in os.listdir(d["outbox"]):
            if not f.lower().endswith(".result.json"):
                continue
            ids.add(f[:-len(".result.json")])
            try:
                with open(os.path.join(d["outbox"], f), "r", encoding="utf-8") as fh:
                    rec = json.load(fh)
                if isinstance(rec, dict):
                    v = rec.get("id")
                    if v:
                        ids.add(str(v))
                    nested = rec.get("task")
                    if isinstance(nested, dict) and nested.get("id"):
                        ids.add(str(nested["id"]))
                    srcname = rec.get("source")
                    if srcname:
                        ids.add(str(srcname))
                        ids.add(os.path.splitext(str(srcname))[0])
            except Exception:
                pass
    except Exception:
        pass
    if _key is not None:
        _completed_cache["key"] = _key
        _completed_cache["ids"] = set(ids)
    return ids


def process_once(max_tasks=20, green=True):
    """处理一批任务。green=False 时整批跳过（绿灯未亮，不执行不移动）。"""
    if not green:
        return {"green": False, "processed": [], "errors": [],
                "message": "绿灯未亮，未执行任何任务"}
    ensure_dirs()
    d = _dirs()
    done_ids = _completed_ids()
    files = sorted(f for f in os.listdir(d["inbox"]) if f.lower().endswith(".json"))
    processed, errors = [], []
    for name in files[:max_tasks]:
        src = os.path.join(d["inbox"], name)
        claimed = os.path.join(d["processing"], name)
        try:
            os.rename(src, claimed)          # 原子抢占；失败则跳过
            # 刷新 mtime 为“领取时刻”：rename 保留原 mtime，
            # 否则早到但晚执行的任务会被 requeue_stale_shell 误判为滞留。
            os.utime(claimed, None)
            try:
                webai_log("task_claimed", file=name)
            except Exception:
                pass
        except OSError:
            continue
        record = None
        try:
            with open(claimed, "r", encoding="utf-8") as f:
                task = json.load(f)
            # 幂等：同一任务 id 或同名源文件已出过回执 → 跳过，不重复执行/覆盖回执。
            base_id = os.path.splitext(name)[0]
            task_id = str(task.get("id")) if isinstance(task, dict) and task.get("id") else None
            if base_id in done_ids or (task_id and task_id in done_ids):
                # 原任务已归档：重复投递直接丢弃，不覆盖已有回执。
                # done 里可能已有同名文件，所以不能 rename 过去。
                try:
                    os.remove(claimed)
                except OSError:
                    pass
                processed.append({"ok": True, "source": name, "skipped": "duplicate",
                                  "relayAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
                continue
            typ = str(task.get("type") if isinstance(task, dict) else "").lower()
            if typ == "ai":
                # 分流给本地 AI 助手队列：把已 claim 的文件路径直接交给 ai-dispatch.js，
                # 由登记表按 assignee/need 选人。无论成功失败都写回执并归档，绝不丢任务。
                import subprocess as _sp
                node = os.environ.get("NODE_BIN", "node")
                script = os.path.join(RELAY_ROOT, "ai-dispatch.js")
                try:
                    p = _sp.run([node, script, claimed], capture_output=True, text=True, creationflags=(0x08000000 if os.name == "nt" else 0),
                                cwd=RELAY_ROOT, timeout=30)
                    if p.returncode != 0:
                        raise RuntimeError(p.stderr.strip() or "dispatch failed")
                    dr = json.loads(p.stdout.strip().splitlines()[-1]) if p.stdout.strip() else {}
                    if dr.get("ok"):
                        record = {"id": task_id or base_id, "ok": True, "source": name,
                                  "result": {"ok": True, "dispatched_to": dr.get("assignee_id"),
                                             "ai_task_id": dr.get("id")},
                                  "relayAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
                    else:
                        record = {"id": task_id or base_id, "ok": False, "source": name,
                                  "error": dr.get("error", "no_assistant"),
                                  "detail": dr.get("detail"),
                                  "relayAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
                except Exception as ex:
                    record = {"id": task_id or base_id, "ok": False, "source": name,
                              "error": "dispatch_error", "detail": str(ex),
                              "relayAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
                out = write_receipt(claimed, record)
                record["outbox"] = out
                os.rename(claimed, os.path.join(d["done"], name))
                processed.append(record)
                if not record["ok"]:
                    errors.append({"source": name, "error": record["error"]})
                continue
            _t0 = time.time()
            result = execute_task(task)
            _dur = int((time.time() - _t0) * 1000)
            base_ok = result.get("ok") is not False
            # 机器验收：按任务 accept 条件逐项核对，全过才 ok:true。
            # 只认明确支持的键；未知键记为 fail-closed，避免假成功。
            accept = task.get("accept") if isinstance(task, dict) else None
            accept_checks = {}
            accept_ok = True
            if accept:
                if isinstance(accept, str):
                    # 字符串 accept 是给人看的验收说明（如“stdout 含 ok”），无结构可机检；
                    # 不据此制造失败，以真实执行结果为准，并在回执里标注未机检。
                    accept_checks["note"] = "accept 为字符串说明，未做机器校验；以执行结果为准"
                    accept_ok = True
                elif not isinstance(accept, dict):
                    accept_ok = False
                    accept_checks["format"] = False
                else:
                    for key, want in accept.items():
                        if key == "exit":
                            got = result.get("exitCode")
                            accept_checks[key] = (got == want)
                        elif key == "stdout_contains":
                            accept_checks[key] = (str(want) in str(result.get("stdout") or ""))
                        elif key == "stderr_contains":
                            accept_checks[key] = (str(want) in str(result.get("stderr") or ""))
                        elif key in ("file_exists", "file"):
                            p = want if os.path.isabs(str(want)) else os.path.join(RELAY_ROOT, str(want))
                            accept_checks[key] = os.path.exists(p)
                        elif key in ("file_contains", "content_contains"):
                            # 值形如 {"path":..., "text":...} 或 "path::text"
                            if isinstance(want, dict):
                                fp, needle = want.get("path"), want.get("text")
                            else:
                                fp, _, needle = str(want).partition("::")
                            fp = fp if os.path.isabs(str(fp)) else os.path.join(RELAY_ROOT, str(fp))
                            try:
                                accept_checks[key] = (str(needle) in open(fp, "r", encoding="utf-8", errors="replace").read())
                            except Exception:
                                accept_checks[key] = False
                        elif key == "no_error":
                            accept_checks[key] = (not result.get("error"))
                        else:
                            accept_checks[key] = False  # 未知 accept 键：不假装通过
                    accept_ok = all(accept_checks.values())
            record = {"id": task_id or base_id, "ok": bool(base_ok and accept_ok),
                      "source": name, "type": typ, "durationMs": _dur}
            for _k, _v in (result or {}).items():
                if _k not in record:
                    record[_k] = _v
            if accept:
                record["accept_checks"] = accept_checks
            record["relayAt"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        except Exception as ex:
            record = {"ok": False, "source": name, "error": str(ex),
                      "relayAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        out = write_receipt(claimed, record)
        record["outbox"] = out
        os.rename(claimed, os.path.join(d["done"], name))
        processed.append(record)
        if not record["ok"]:
            errors.append({"source": name, "error": record.get("error") or record["result"].get("error")})
    return {"green": True, "processed": processed, "errors": errors,
            "remaining": len([f for f in os.listdir(d["inbox"]) if f.lower().endswith(".json")])}


# ---- 网页 AI 专门窗口本地接口（2026-12-20）----
# AI好帮手扩展在 DeepSeek/Gemini 页内渲染 overlay，任务单经此接口投 inbox，
# 回执从 outbox 读。只监听 127.0.0.1；Origin 只认扩展与 DeepSeek/Gemini/ChatGPT 站点。
WEBai_PORT = int(os.environ.get("WEBai_API_PORT", 8491))
_webai_api = {"started": False}
WEBai_LOG = os.path.join(HERE, "logs", "webai-api.log")
def webai_log(event, **kw):
    """全链日志：8491请求/投单/执行/回执/报错/overlay事件，一行一条。"""
    try:
        os.makedirs(os.path.dirname(WEBai_LOG), exist_ok=True)
        rec = {"at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime()), "event": event}
        rec.update(kw)
        with open(WEBai_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False)[:4000] + "\n")
    except Exception:
        pass

_WEBai_DANGER = ("delete", "remove", "rmdir", "format", "shutdown", "restart",
                 "taskkill", "删", "清空", "关机", "重启", "付款", "充值",
                 "转账", "密码", "密钥", "rm -rf", "del ", "erase", "drop table")


def _webai_dangerous(task):
    if not isinstance(task, dict):
        return True
    if task.get("type") == "file" and str(task.get("op", "")).lower() in ("delete", "remove"):
        return True
    blob = json.dumps(task, ensure_ascii=False).lower()
    return any(w in blob for w in _WEBai_DANGER)


# ---- 截图回传（2026-12-20 Ha定）：回执带图，overlay 自动上传给网页AI ----
# 截图以前只回一个本地路径，网页AI看不到图。现回执加 images 数组
# （name/path/url/bytes），overlay 按 url 从 /file 取图自动附到下一条消息。
_WEBai_IMG_EXT = {".png": "image/png", ".jpg": "image/jpeg",
                  ".jpeg": "image/jpeg", ".webp": "image/webp",
                  ".gif": "image/gif", ".bmp": "image/bmp"}


def _webai_image_allowed(path):
    """只许取签到中心/mcp-relay/桌面下的图片文件，防任意文件读取。"""
    try:
        ap = os.path.abspath(str(path or ""))
    except Exception:
        return None
    if os.path.splitext(ap)[1].lower() not in _WEBai_IMG_EXT:
        return None
    roots = [HERE, RELAY_ROOT,
             os.path.join(os.path.expanduser("~"), "Desktop")]
    if not any(ap == r or ap.startswith(r.rstrip("\\/") + os.sep)
               for r in roots):
        return None
    return ap if os.path.isfile(ap) else None


def _webai_receipt_images(receipt):
    """从回执里收集图片路径（result.path/files/screenshot_*），生成 images。"""
    from urllib.parse import quote
    found, seen = [], set()

    def add(v):
        if isinstance(v, str) and v and v not in seen:
            seen.add(v)
            ap = _webai_image_allowed(v)
            if ap:
                found.append({"name": os.path.basename(ap), "path": ap,
                              "url": "/file?path=" + quote(ap),
                              "bytes": os.path.getsize(ap)})
        elif isinstance(v, (list, tuple)):
            for x in v:
                add(x)
        elif isinstance(v, dict):
            for k in ("path", "files", "screenshot", "screenshot_before",
                      "screenshot_after", "images"):
                if k in v:
                    add(v[k])

    if isinstance(receipt, dict):
        add(receipt.get("result"))
        add(receipt.get("images"))
    return found


def ensure_webai_api():
    """心跳时确保本地接口线程在跑（只起一次，端口被占就放弃不报错）。"""
    if _webai_api["started"]:
        return True
    _webai_api["started"] = True
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import urlparse, parse_qs
    import re as _re

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _origin_ok(self):
            origin = self.headers.get("Origin") or ""
            if not origin:
                return True  # 本机 curl/脚本
            return (origin.startswith("chrome-extension://")
                    or origin in ("https://chat.deepseek.com",
                                  "https://gemini.google.com",
                                  "https://chatgpt.com",
                                  "https://chat.openai.com"))

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            webai_log("http", method=self.command, path=self.path, code=code,
                      origin=self.headers.get("Origin") or "")
            data = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            origin = self.headers.get("Origin") or ""
            if origin:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Access-Control-Allow-Private-Network", "true")
                self.send_header("Vary", "Origin")
            self.end_headers()
            self.wfile.write(data)

        def _json(self, code, obj):
            self._send(code, json.dumps(obj, ensure_ascii=False))

        def do_OPTIONS(self):
            if not self._origin_ok():
                return self._json(403, {"ok": False, "error": "origin 不允许"})
            self.send_response(204)
            origin = self.headers.get("Origin") or ""
            if origin:
                self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()

        def do_GET(self):
            if not self._origin_ok():
                return self._json(403, {"ok": False, "error": "origin 不允许"})
            u = urlparse(self.path)
            if u.path == "/health":
                green, _ = green_light()
                return self._json(200, {"ok": True, "green": green,
                                        "executor": "up"})
            if u.path == "/manual":
                path = os.path.join(HERE, "网页AI说明书_签到中心任务单.md")
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        return self._send(200, f.read(),
                                          "text/plain; charset=utf-8")
                except Exception as e:
                    return self._json(404, {"ok": False, "error": str(e)})
            if u.path == "/result":
                tid = (parse_qs(u.query).get("id") or [""])[0]
                name = _re.sub(r"[^A-Za-z0-9_.-]", "_", tid)
                path = os.path.join(_dirs()["outbox"], name + ".result.json")
                if os.path.exists(path):
                    try:
                        with open(path, "r", encoding="utf-8") as f:
                            receipt = json.load(f)
                        images = _webai_receipt_images(receipt)
                        if images:
                            receipt["images"] = images
                            webai_log("receipt_images", id=tid,
                                      count=len(images),
                                      names=[i["name"] for i in images])
                        return self._json(200, {"ok": True, "done": True,
                                                "receipt": receipt})
                    except Exception:
                        pass
                return self._json(200, {"ok": True, "done": False})
            if u.path == "/file":
                from urllib.parse import unquote
                ap = _webai_image_allowed(
                    unquote((parse_qs(u.query).get("path") or [""])[0]))
                if not ap:
                    return self._json(404, {"ok": False,
                                            "error": "图片不存在或不允许取"})
                try:
                    with open(ap, "rb") as f:
                        data = f.read()
                except Exception as e:
                    return self._json(500, {"ok": False, "error": str(e)})
                webai_log("file_served", name=os.path.basename(ap),
                          bytes=len(data))
                return self._send(200, data,
                                  _WEBai_IMG_EXT[os.path.splitext(ap)[1].lower()])
            return self._json(404, {"ok": False, "error": "未知路径"})

        def do_POST(self):
            if not self._origin_ok():
                return self._json(403, {"ok": False, "error": "origin 不允许"})
            u = urlparse(self.path)
            if u.path == "/log":
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    payload = json.loads(self.rfile.read(n) or b"{}")
                except Exception:
                    payload = {}
                webai_log("overlay", origin=self.headers.get("Origin") or "",
                          detail=str(payload)[:2000])
                return self._json(200, {"ok": True})
            if u.path != "/task":
                return self._json(404, {"ok": False, "error": "未知路径"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                payload = json.loads(self.rfile.read(n) or b"{}")
            except Exception as e:
                return self._json(400, {"ok": False, "error": "JSON 解析失败: %s" % e})
            task = payload.get("task") if isinstance(payload, dict) else None
            if not isinstance(task, dict) or not task.get("type"):
                return self._json(400, {"ok": False, "error": "任务单缺 type"})
            webai_log("task_submit", id=task.get("id"), type=task.get("type"),
                      confirmed=bool(payload.get("confirmed")),
                      dangerous=_webai_dangerous(task))
            if _webai_dangerous(task) and not payload.get("confirmed"):
                return self._json(403, {"ok": False,
                                        "error": "危险任务单，未经 Ha 确认不执行"})
            task = dict(task)
            if not task.get("id"):
                task["id"] = "webai-" + uuid.uuid4().hex[:8]
            name = _re.sub(r"[^A-Za-z0-9_.-]", "_", str(task["id"])) + ".json"
            ensure_dirs()
            with open(os.path.join(_dirs()["inbox"], name), "w", encoding="utf-8") as f:
                json.dump(task, f, ensure_ascii=False)
            webai_log("task_queued", id=task["id"], file=name)
            return self._json(200, {"ok": True, "id": task["id"]})

    def _serve():
        try:
            ThreadingHTTPServer(("127.0.0.1", WEBai_PORT), Handler).serve_forever()
        except Exception:
            _webai_api["started"] = False

    threading.Thread(target=_serve, daemon=True,
                     name="webai-api").start()
    return True

if __name__ == "__main__":
    # 用法：python relay_exec.py --task  < task.json > result.json
    import sys as _sys
    if "--task" in _sys.argv:
        _task = json.loads(_sys.stdin.read() or "{}")
        try:
            _res = execute_task(_task)
        except Exception as _ex:
            _res = {"ok": False, "error": str(_ex)}
        _sys.stdout.write(json.dumps(_res, ensure_ascii=False))
