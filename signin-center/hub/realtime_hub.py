"""Realtime hub v2 (2026-12-22) - error codes, proof, no fake ok.
Ports 17701-17708. POST /cmd {id,agent,kind:browser|python|shell,...}
Every reply: {id,agent,ok,code,error,ms,...proof}
Codes: OK / E1001 bad format / E1002 unknown kind / E1003 unknown tool /
E1004 empty code-command (did nothing) / E1005 bad args / E2001 timeout /
E2002 downstream no reply / E2003 exit nonzero / E2004 page not loaded /
E2005 extension not connected / E2006 element not found / E2007 nav failed /
E2008 cancelled by user / E2009 no such running task / E2010 STOPPED by Ha (stopgate) /
E3001 daemon down / E9999 internal
"""
import base64, json, os, subprocess, sys, threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORTS = list(range(17701, 17709))
TOOLS = {"browsers","tabs","goto","snapshot","click","type","press","scroll",
         "select","upload","wait","inspect","pending","task","ai_chat","block","admin","closeTab","debug","screenshot","console","dialog","downloads","evaluate","cookies_export","cookies_import","cookies_delete","storage","network","network_intercept","hover","drag","rightclick","dblclick","emulate","pause","pause_status","resume"}
SAFE_CWD = os.environ.get("TEMP") or "C:\\Windows\\Temp"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # never flash a black console window (Ha 2026-12-22)

def base(req, t0):
    return {"id": req.get("id"), "agent": req.get("agent"),
            "ms": round((time.time()-t0)*1000)}

def _e1003_allowed(req):
    r = req if isinstance(req, dict) else {}
    kind = str(r.get('kind') or '').lower()
    tool = r.get('tool')
    lit = {'web': ['fetch', 'search', 'web_search'],
           'kb': ['list', 'read', 'search'],
           'sys': ['sysinfo', 'process', 'auto_allow_clipboard', 'clipboard', 'notify'],
           'exec': ['cmd', 'powershell', 'python'],
           'cmd': ['cmd', 'powershell', 'python'],
           'powershell': ['cmd', 'powershell', 'python'],
           'shell': ['cmd', 'powershell', 'python'],
           'python': ['cmd', 'powershell', 'python'],
           'stopgate': ['status', 'check', 'stop_agent', 'clear_stop', 'suspend_agent', 'resume_agent']}
    tbl = {'browser': 'TOOLS', 'desktop': 'DESKTOP_TOOLS',
           'winmcp': 'WINMCP_TOOLS', 'windows-mcp': 'WINMCP_TOOLS',
           'bitbrowser': 'BIT_TOOLS', 'bit': 'BIT_TOOLS',
           'jianying': 'JY_TOOLS', 'capcut': 'JY_TOOLS', 'jy': 'JY_TOOLS',
           'file': 'FILE_TOOLS'}
    if kind in lit:
        allowed = list(lit[kind])
    else:
        g = globals().get(tbl.get(kind) or '')
        allowed = sorted(g) if g else []
    hint = 'tool %r not allowed for kind %r; use allowed[]' % (tool, kind)
    if allowed:
        hint += ' e.g. %r' % (allowed[0],)
    else:
        hint += '; check kind: browser/desktop/bitbrowser/jianying/file/web/kb/sys/exec/python'
    return allowed, hint

def fail(req, t0, code, msg, **kw):
    if code == 'E1003' and 'allowed' not in kw:
        _a, _h = _e1003_allowed(req)
        kw.setdefault('allowed', _a); kw.setdefault('hint', _h)
    out = base(req, t0); out.update(ok=False, code=code, error=msg); out.update(kw); return out

# --- cancel/stop (Ha 2026-12-22: say stop = stop immediately, with receipt) ---
# kind=cancel tool=cancel args{id:<task id>} | tool=cancel_all / args{all:true}
# kind=tasks lists running. Cancelled task replies E2008, never fake ok.
_TASKS = {}
_TASKS_LOCK = threading.Lock()
_TL = threading.local()
def _cur_entry():
    return getattr(_TL, "entry", None)
def _task_reg(req, kind):
    e = {"id": req.get("id"), "agent": req.get("agent"), "kind": kind,
         "tool": req.get("tool"), "startedAt": time.time(), "proc": None,
         "cancelled": False, "done": False}
    with _TASKS_LOCK:
        _TASKS.setdefault(str(req.get("id")), []).append(e)
    return e
def _task_unreg(e):
    e["done"] = True
    with _TASKS_LOCK:
        lst = _TASKS.get(str(e["id"])) or []
        if e in lst: lst.remove(e)
        if not lst: _TASKS.pop(str(e["id"]), None)
def _kill_tree(pid):
    try:
        r = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, text=True, timeout=10,
                           creationflags=NO_WINDOW)
        return r.returncode == 0
    except Exception:
        return False
def _cancel_entry(e):
    e["cancelled"] = True
    killed = False
    p = e.get("proc")
    if p is not None:
        try:
            if p.poll() is None:
                killed = _kill_tree(p.pid)
                if not killed:
                    try: p.kill(); killed = True
                    except Exception: pass
        except Exception:
            pass
    # resident daemons: kill so the blocked call unblocks now (auto-restarts next use)
    if e["kind"] == "desktop":
        dp = globals().get("_desktop_proc")
        if dp is not None:
            try: dp.kill(); killed = True
            except Exception: pass
            globals()["_desktop_proc"] = None
    if e["kind"] in ("winmcp", "windows-mcp"):
        w = globals().get("_winmcp")
        if w is not None:
            try: w.p.kill(); killed = True
            except Exception: pass
            globals()["_winmcp"] = None
    return killed
def _task_view(e):
    p = e.get("proc")
    return {"id": e["id"], "agent": e["agent"], "kind": e["kind"], "tool": e["tool"],
            "pid": (p.pid if p is not None else None),
            "elapsedMs": round((time.time() - e["startedAt"]) * 1000)}
def run_cancel(req, t0):
    tool = req.get("tool") or "cancel"
    a = req.get("args") if isinstance(req.get("args"), dict) else {}
    if tool in ("list", "tasks", "running") or req.get("kind") == "tasks":
        with _TASKS_LOCK:
            running = [_task_view(e) for lst in _TASKS.values() for e in lst]
        out = base(req, t0)
        out.update(ok=True, code="OK", error=None, tool="tasks",
                   count=len(running), running=running)
        return out
    target = (req.get("cancelId") or req.get("targetId") or a.get("id")
              or a.get("cancelId") or a.get("targetId"))
    all_ = (tool in ("cancel_all", "stop_all") or a.get("all") or req.get("all")
            or target in ("all", "*"))
    if not all_ and not target and not (a.get("agent_id") or a.get("agent") or req.get("agent_id")):
        return fail(req, t0, "E1005", "cancel needs args.id (task id) or args.agent_id or args.all=true", tool=tool)
    agent_target = a.get("agent_id") or a.get("agent") or req.get("agent_id")
    with _TASKS_LOCK:
        if all_:
            entries = [e for lst in _TASKS.values() for e in lst]
        elif agent_target and not target:
            entries = [e for lst in _TASKS.values() for e in lst
                       if str(e.get("agent") or "") == str(agent_target)]
        else:
            entries = list(_TASKS.get(str(target)) or [])
    entries = [e for e in entries if str(e["id"]) != str(req.get("id"))]
    if not entries and not all_ and not agent_target:
        return fail(req, t0, "E2009", "no running task with id %s (already done or never ran)" % target,
                    tool=tool, stopped=[], count=0)
    stopped = []
    for e in entries:
        v = _task_view(e); v["killed"] = _cancel_entry(e); stopped.append(v)
    # wait briefly to prove they actually stopped
    deadline = time.time() + 3
    while time.time() < deadline and not all(e["done"] for e in entries):
        time.sleep(0.05)
    for v, e in zip(stopped, entries):
        v["confirmedStopped"] = bool(e["done"])
    out = base(req, t0)
    out.update(ok=True, code="OK", error=None, tool=tool, cancelled=True,
               count=len(stopped), stopped=stopped)
    return out

# --- stopgate (Ha 2026-12-22: say stop = hands stop NOW, do not wait for agent brain) ---
# kind=stopgate tool=stop_agent|clear_stop|suspend_agent|resume_agent|check|status
#   args{agent_id, reason, by, block_unknown, suspend_queue, restore}
# Flag lives in hub memory (dict lookup per command, ~microseconds, no disk poll);
# stop-flags.json next to this file is only a restart mirror.
# Stopped agent: desktop/browser/bitbrowser/winmcp/jianying/python/shell/exec/file/
# web-write/sys-write all rejected E2010 STOPPED before running. Exempt: stopgate,
# cancel/tasks, kb read, sys sysinfo/process (diagnostics). Running tasks of that
# agent are cancelled (kill tree) at stop time. Stop only stops current work:
# clear_stop makes new commands run again (suspended queue needs resume restore).
import socket as _socket
_STOP = {}
_STOP_LOCK = threading.Lock()
_STOP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stop-flags.json")
_KNOWN_AGENTS = {"main", "ha", "stopgate", "cloud"}
try:
    with open(_STOP_FILE, encoding="utf-8") as _f:
        for _k, _v in (json.load(_f).get("stopped") or {}).items():
            _STOP[str(_k)] = _v
except Exception:
    pass
def _stop_mirror():
    def _w():
        try:
            with _STOP_LOCK:
                data = {"stopped": dict(_STOP), "savedAt": time.strftime("%Y-%m-%dT%H:%M:%S")}
            with open(_STOP_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
    threading.Thread(target=_w, daemon=True).start()
def _agent_of(req):
    a = req.get("args") if isinstance(req.get("args"), dict) else {}
    return str(req.get("agent") or req.get("agent_id") or a.get("agent_id") or a.get("agent") or "")
def _stop_check(req):
    """return (aid, rec) if this command must be rejected, else (aid, None)"""
    aid = _agent_of(req)
    with _STOP_LOCK:
        if aid and aid in _STOP:
            return aid, dict(_STOP[aid])
        # unidentified caller: only blocked if stop was issued with block_unknown
        if (not aid or aid not in _KNOWN_AGENTS) and aid not in _STOP:
            for k, v in _STOP.items():
                if v.get("block_unknown") and aid != k:
                    return aid or "(unknown)", dict(v, stoppedAgent=k)
    return aid, None
def _broker_op(msg, timeout=0.6):
    try:
        s = _socket.create_connection(("127.0.0.1", 17878), timeout=timeout)
        s.settimeout(timeout)
        s.sendall((json.dumps(msg) + "\n").encode())
        data = b""
        while b"\n" not in data:
            chunk = s.recv(65536)
            if not chunk: break
            data += chunk
        s.close()
        return json.loads(data.split(b"\n")[0]) if data else None
    except Exception as e:
        return {"ok": False, "error": "broker unreachable: " + str(e)[:120]}
def _pause_browser(pause=True):
    # momentary brake + visual for direct ABH MCP clicks (extension auto-resumes on
    # next action, so this alone is NOT the gate; ABH MCP tool-layer check is).
    try:
        import http.client as _h
        conn = _h.HTTPConnection("127.0.0.1", 17699, timeout=2)
        body = json.dumps({"id": "stopgate-pause", "tool": "pause" if pause else "resume", "args": {}}).encode()
        conn.request("POST", "/cmd", body, {"Content-Type": "application/json"})
        resp = conn.getresponse(); data = resp.read(); conn.close()
        return json.loads(data)
    except Exception as e:
        return {"ok": False, "error": "daemon pause unreachable: " + str(e)[:120]}
def run_stopgate(req, t0):
    tool = req.get("tool") or "status"
    a = req.get("args") if isinstance(req.get("args"), dict) else {}
    aid = str(a.get("agent_id") or req.get("agent_id") or "")
    if tool == "status":
        with _STOP_LOCK:
            cur = {k: dict(v) for k, v in _STOP.items()}
        out = base(req, t0)
        out.update(ok=True, code="OK", error=None, tool=tool, stopped=cur,
                   broker=_broker_op({"op": "stop_status"}))
        return out
    if not aid:
        return fail(req, t0, "E1005", "stopgate needs args.agent_id (e.g. a01/a99)", tool=tool)
    if tool == "check":
        with _STOP_LOCK:
            rec = dict(_STOP[aid]) if aid in _STOP else None
        out = base(req, t0)
        out.update(ok=True, code="OK", error=None, tool=tool, agent_id=aid,
                   stopped=bool(rec), epoch=(rec or {}).get("epoch", 0),
                   reason=(rec or {}).get("reason", ""), suspended=bool((rec or {}).get("suspended")))
        return out
    if tool == "stop_agent":
        rec = {"epoch": int(time.time() * 1000), "reason": str(a.get("reason") or ""),
               "by": str(a.get("by") or "ha"), "at": time.time(),
               "block_unknown": bool(a.get("block_unknown")),
               "suspended": bool(a.get("suspend_queue"))}
        with _STOP_LOCK:
            _STOP[aid] = rec
        _stop_mirror()
        # cancel running tasks of this agent right now (kill tree); unknown-agent
        # tasks too when block_unknown, never main/ha/stopgate own commands
        with _TASKS_LOCK:
            entries = [e for lst in _TASKS.values() for e in lst
                       if str(e["id"]) != str(req.get("id")) and (
                           str(e.get("agent") or "") == aid or
                           (rec["block_unknown"] and str(e.get("agent") or "") not in _KNOWN_AGENTS
                            and str(e.get("agent") or "") != aid))]
        stopped_tasks = []
        for e in entries:
            v = _task_view(e); v["killed"] = _cancel_entry(e); stopped_tasks.append(v)
        deadline = time.time() + 3
        while entries and time.time() < deadline and not all(e["done"] for e in entries):
            time.sleep(0.02)
        for v, e in zip(stopped_tasks, entries):
            v["confirmedStopped"] = bool(e["done"])
        broker = _broker_op({"op": "stop_agent", "aid": aid, "reason": rec["reason"],
                             "by": rec["by"], "suspend_queue": rec["suspended"]})
        pause = _pause_browser(True) if a.get("pause_browser", True) else None
        out = base(req, t0)
        out.update(ok=True, code="OK", error=None, tool=tool, agent_id=aid,
                   stopped=True, epoch=rec["epoch"], block_unknown=rec["block_unknown"],
                   cancelledRunning=stopped_tasks, broker=broker, browserPause=pause,
                   next="agent hands rejected E2010 STOPPED; wait_task delivers STOP first, normal queue held")
        return out
    if tool == "clear_stop":
        with _STOP_LOCK:
            prev = _STOP.pop(aid, None)
        _stop_mirror()
        broker = _broker_op({"op": "clear_stop", "aid": aid, "by": str(a.get("by") or "ha")})
        resume = _pause_browser(False) if prev else None
        out = base(req, t0)
        out.update(ok=True, code="OK", error=None, tool=tool, agent_id=aid,
                   stopped=False, wasStopped=bool(prev), broker=broker, browserResume=resume,
                   note="new commands run again; suspended old tasks NOT auto-restored (resume_agent restore=true)")
        return out
    if tool in ("suspend_agent", "resume_agent"):
        if tool == "suspend_agent":
            with _STOP_LOCK:
                if aid in _STOP: _STOP[aid]["suspended"] = True
            broker = _broker_op({"op": "suspend_agent", "aid": aid,
                                 "reason": str(a.get("reason") or ""), "by": str(a.get("by") or "ha")})
        else:
            with _STOP_LOCK:
                if aid in _STOP: _STOP[aid]["suspended"] = False
            broker = _broker_op({"op": "resume_agent", "aid": aid,
                                 "by": str(a.get("by") or "ha"), "restore": bool(a.get("restore"))})
        _stop_mirror()
        out = base(req, t0)
        out.update(ok=True, code="OK", error=None, tool=tool, agent_id=aid, broker=broker)
        return out
    return fail(req, t0, "E1003", "unknown stopgate tool: " + str(tool), tool=tool)
_GATED_KINDS = {"browser", "desktop", "winmcp", "windows-mcp", "bitbrowser", "bit",
                "jianying", "capcut", "jy", "python", "shell", "exec", "cmd",
                "powershell", "file", "web", "batch"}
def _gate_reject(req, t0):
    kind = req.get("kind"); tool = req.get("tool")
    if kind == "sys" and tool not in ("sysinfo", "process"):
        pass  # sys writes (clipboard/notify/rename) gated
    elif kind not in _GATED_KINDS:
        return None
    if kind == "browser" and tool in ("pause_status", "pause"):
        return None
    aid, rec = _stop_check(req)
    if not rec:
        return None
    who = rec.get("stoppedAgent") or aid
    return fail(req, t0, "E2010",
                "STOPPED: Ha called stop on %s%s, hands rejected now. "
                "Stop immediately, go back to wait_task and wait for new instruction. "
                "Do not call clear_stop/resume yourself." % (
                    who, (" (" + rec["reason"] + ")") if rec.get("reason") else ""),
                stopped=True, agent_id=aid, stoppedAgent=who,
                epoch=rec.get("epoch", 0), tool=tool, kind=kind, done=False)


def run_proc(req, t0, argv, shell=False):
    timeout = req.get("timeout", 120)
    try: timeout = max(1, min(int(timeout), 600))
    except Exception: return fail(req, t0, "E1005", "timeout must be a number")
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    try:
        p = subprocess.Popen(argv, shell=shell, creationflags=NO_WINDOW, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, encoding="utf-8",
                             errors="replace", cwd=SAFE_CWD, env=env)
    except Exception as e:
        return fail(req, t0, "E9999", "spawn failed: " + str(e)[:200])
    _e = _cur_entry()
    if _e is not None:
        _e["proc"] = p
        if _e["cancelled"]: _kill_tree(p.pid)
    try:
        so, se = p.communicate(timeout=timeout)
        if _e is not None and _e["cancelled"]:
            return fail(req, t0, "E2008", "cancelled by user, process tree killed",
                        exitCode=p.returncode, pid=p.pid, done=False, cancelled=True,
                        stdout=so[-4000:], stderr=se[-1000:],
                        steps=[l for l in so.splitlines() if l.startswith("STEP:")][-20:])
        steps = [l for l in so.splitlines() if l.startswith("STEP:")][-20:]
        out = base(req, t0)
        out.update(ok=(p.returncode == 0), code=("OK" if p.returncode == 0 else "E2003"),
                   error=(None if p.returncode == 0 else "exit code %s" % p.returncode),
                   exitCode=p.returncode, pid=p.pid, done=True,
                   stdout=so[-8000:], stderr=se[-2000:], steps=steps)
        return out
    except subprocess.TimeoutExpired:
        _kill_tree(p.pid)
        try: so, se = p.communicate(timeout=5)
        except Exception: so, se = "", ""
        return fail(req, t0, "E2001", "timeout after %ss, process killed" % timeout,
                    exitCode=None, pid=p.pid, done=False, timeoutSec=timeout,
                    stdout=(so or "")[-4000:], stderr=(se or "")[-1000:],
                    steps=[l for l in (so or "").splitlines() if l.startswith("STEP:")][-20:])

# --- keepalive pool hub->daemon (2026-12-22): reuse TCP, no per-command connect ---
import http.client as _hc, queue as _queue
_daemon_pool=_queue.Queue(maxsize=8)
def _daemon_post(payload):
    body=json.dumps(payload).encode()
    last=None
    for attempt in (1,2):
        try: conn=_daemon_pool.get_nowait()
        except Exception: conn=_hc.HTTPConnection("127.0.0.1", 17699, timeout=90)
        try:
            conn.request("POST","/cmd",body,{"Content-Type":"application/json","Connection":"keep-alive"})
            resp=conn.getresponse(); data=resp.read()
            try: _daemon_pool.put_nowait(conn)
            except Exception: conn.close()
            return json.loads(data)
        except Exception as e:
            last=e
            try: conn.close()
            except Exception: pass
            if attempt==2: raise
    raise last

def run_browser(req, t0):
    tool = req.get("tool"); args = req.get("args") or {}
    if not tool or not isinstance(tool, str):
        return fail(req, t0, "E1001", "browser needs tool name")
    if tool not in TOOLS:
        return fail(req, t0, "E1003", "unknown tool: " + tool, tool=tool)
    if not isinstance(args, dict):
        return fail(req, t0, "E1005", "args must be object", tool=tool)
    if tool == "goto" and not args.get("url"):
        return fail(req, t0, "E1005", "goto needs args.url", tool=tool)
    payload = {"id": req.get("id"), "tool": tool, "args": args}
    if req.get("batch"): payload["batch"] = req["batch"]
    _box = {}
    def _fetch_daemon():
        try: _box["out"] = _daemon_post(payload)
        except Exception as ex: _box["err"] = ex
    _th = threading.Thread(target=_fetch_daemon, daemon=True); _th.start()
    _e = _cur_entry(); _deadline = time.time() + 95
    while _th.is_alive() and time.time() < _deadline:
        if _e is not None and _e["cancelled"]:
            return fail(req, t0, "E2008", "cancelled by user, stopped waiting for daemon (page action may still land)",
                        tool=tool, cancelled=True, done=False)
        _th.join(0.1)
    try:
        if "err" in _box: raise _box["err"]
        out = _box["out"]
    except urllib.error.URLError as e:
        return fail(req, t0, "E3001", "daemon 17699 unreachable: " + str(e)[:160], tool=tool)
    except Exception as e:
        return fail(req, t0, "E2002", "daemon no reply: " + str(e)[:160], tool=tool)
    if not isinstance(out, dict) or "ok" not in out:
        return fail(req, t0, "E2002", "daemon reply malformed", tool=tool, raw=str(out)[:300])
    # daemon v5 already sets code; backfill for old daemon
    if "code" not in out:
        out["code"] = "OK" if out.get("ok") else "E9999"
        if not out.get("ok") and not out.get("error"): out["error"] = "browser failed, no reason given"
    out["id"] = req.get("id"); out["agent"] = req.get("agent")
    if tool == "goto" and out.get("ok") and (args.get("background") or args.get("parallel")):  # ABH-PARALLEL-20261223 后台并行不抢前台
        out["broughtFront"]=False; out["background"]=True; out["parallel"]=True
    elif tool == "goto" and out.get("ok"):
        # FRONTFIX_V1: 同标题多浏览器(Chrome/Edge)titleContains命中顺序不稳, 先按hwnd精确锁Chrome窗
        try:
            _wl=run_desktop({"id":req.get("id"),"agent":req.get("agent"),"kind":"desktop","tool":"windows","args":{}}, time.time())
            _cw=[w for w in (_wl.get("windows") or []) if w.get("class")=="Chrome_WidgetWin_1" and "Google Chrome" in (w.get("name") or "")]
            if _cw:
                _ff=run_desktop({"id":req.get("id"),"agent":req.get("agent"),"kind":"desktop","tool":"focus","args":{"hwnd":_cw[0]["hwnd"]}}, time.time())
                if _ff.get("foreground")==_cw[0]["hwnd"]:
                    out["broughtFront"]=True; out["foreground"]=_ff.get("foreground")
                    out["focusedWindow"]=(_ff.get("window") or {}).get("name"); out["focusMode"]="hwnd-chrome-exact"
                    out["ms"]=round((time.time()-t0)*1000); return out
        except Exception as _fe:
            out["frontFixError"]=str(_fe)[:100]
        # 原逻辑兜底
        try:
            import ctypes as _ct
            _u=_ct.windll.user32; _h=_u.GetForegroundWindow(); _b=_ct.create_unicode_buffer(256); _u.GetWindowTextW(_h,_b,256)
            if "Google Chrome" in _b.value and (not out.get("title") or str(out.get("title"))[:20] in _b.value):
                out["broughtFront"]=True; out["foreground"]=_h; out["focusedWindow"]=_b.value; out["focusSkipped"]="already-front"
                out["ms"]=round((time.time()-t0)*1000); return out
        except Exception:
            pass
        try:
            _f = run_desktop({"id": req.get("id"), "agent": req.get("agent"), "kind": "desktop", "tool": "focus", "args": {"titleContains": out.get("title") or "Google Chrome"}}, time.time())
            out["broughtFront"] = _f.get("broughtFront"); out["foreground"] = _f.get("foreground")
            out["focusedWindow"] = (_f.get("window") or {}).get("name")
            out["focusDebug"] = {k:_f.get(k) for k in ("ok","code","error","tool")}
        except Exception as _e:
            out["broughtFront"] = False; out["focusError"] = str(_e)[:120]
    out["ms"] = round((time.time()-t0)*1000)
    return out

DESKTOP_TOOLS = {"windows","snapshot","click","type","press","focus","close","launch","screenshot"}
DESKTOP_PS1 = r"D:\签到中心\hub\desktop_uia.ps1"

_desktop_proc = None
_desktop_lock = threading.Lock()

def _desktop_start():
    global _desktop_proc
    _desktop_proc = subprocess.Popen(
        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-ExecutionPolicy", "Bypass",
         "-File", DESKTOP_PS1, "-Loop"],
        creationflags=NO_WINDOW, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        text=True, encoding="utf-8", errors="replace", cwd=SAFE_CWD, bufsize=1)
    ready = _desktop_proc.stdout.readline()
    if "READY" not in (ready or ""):
        raise RuntimeError("desktop daemon not ready: %r" % (ready,))
    return _desktop_proc

def desktop_call(tool, b64, timeout=30):
    global _desktop_proc
    with _desktop_lock:
        try:
            if _desktop_proc is None or _desktop_proc.poll() is not None:
                _desktop_start()
            _desktop_proc.stdin.write(tool + "\t" + b64 + "\n")
            _desktop_proc.stdin.flush()
        except Exception:
            try: _desktop_start()
            except Exception: return None
            _desktop_proc.stdin.write(tool + "\t" + b64 + "\n")
            _desktop_proc.stdin.flush()
        box = {}
        def _read():
            try: box["line"] = _desktop_proc.stdout.readline()
            except Exception: box["line"] = None
        th = threading.Thread(target=_read, daemon=True); th.start(); th.join(timeout)
        if th.is_alive() or not box.get("line"):
            try: _desktop_proc.kill()
            except Exception: pass
            _desktop_proc = None
            return None
        return box["line"].strip()


def run_desktop(req, t0):
    tool = req.get("tool"); args = req.get("args") or {}
    if not tool or not isinstance(tool, str):
        return fail(req, t0, "E1001", "desktop needs tool name")
    if tool not in DESKTOP_TOOLS:
        return fail(req, t0, "E1003", "unknown desktop tool: " + tool, tool=tool)
    if not isinstance(args, dict):
        return fail(req, t0, "E1005", "args must be object", tool=tool)
    b64 = base64.b64encode(json.dumps(args, ensure_ascii=False).encode()).decode()
    line = desktop_call(tool, b64, timeout=30)
    if line is None:
        return fail(req, t0, "E2001", "desktop timeout/no reply, daemon restarted", tool=tool)
    try:
        out = json.loads(line)
    except Exception:
        return fail(req, t0, "E2002", "desktop reply malformed", tool=tool, raw=str(line)[:300])
    out["id"] = req.get("id"); out["agent"] = req.get("agent"); out["tool"] = tool
    out["ms"] = round((time.time()-t0)*1000)
    if "code" not in out: out["code"] = "OK" if out.get("ok") else "E9999"
    if not out.get("ok") and not out.get("error"): out["error"] = "desktop failed"
    return out

# --- Windows-MCP (CursorTouch, GitHub ~13.1k stars) integrated 2026-12-22 ---
WINMCP_TOOLS = {"App","DisplayInventory","PowerShell","FileSystem","Snapshot","Screenshot","Click","Type","Scroll","Move","Shortcut","Wait","WaitFor","Scrape","MultiSelect","MultiEdit","Clipboard","Process","Notification","Registry"}
_winmcp = None
_winmcp_lock = threading.Lock()
def _winmcp_get():
    global _winmcp
    if _winmcp is not None and _winmcp.p.poll() is None:
        return _winmcp
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "winmcp_client.py")
    spec = importlib.util.spec_from_file_location("winmcp_client", path)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    _winmcp = mod.WinMCP()
    return _winmcp
def run_winmcp(req, t0):
    global _winmcp
    tool = req.get("tool"); args = req.get("args") or {}
    if not tool or not isinstance(tool, str):
        return fail(req, t0, "E1001", "winmcp needs tool name")
    canon = {t.lower(): t for t in WINMCP_TOOLS}.get(tool.lower())
    if tool.lower() in ("tools","list_tools"):
        canon = "tools"
    if not canon:
        return fail(req, t0, "E1003", "unknown winmcp tool: " + tool, tool=tool)
    if not isinstance(args, dict):
        return fail(req, t0, "E1005", "args must be object", tool=tool)
    timeout = 90 if canon == "Snapshot" else 60
    with _winmcp_lock:
        try:
            w = _winmcp_get()
            if canon == "tools":
                tools = w.call("tools/list", {}, timeout=30).get("tools", [])
                out = base(req, t0); out.update(ok=True, code="OK", error=None, tool=tool,
                    tools=[t["name"] for t in tools], count=len(tools), source="CursorTouch/Windows-MCP")
                return out
            r = w.tool(canon, args, timeout=timeout)
        except TimeoutError:
            try: _winmcp.p.kill()
            except Exception: pass
            _winmcp = None
            return fail(req, t0, "E2001", "winmcp %s timeout %ss, restarted" % (canon, timeout), tool=canon)
        except Exception as e:
            _winmcp = None
            return fail(req, t0, "E3001", "winmcp failed: " + str(e)[:300], tool=canon)
    out = base(req, t0)
    out.update(ok=not r["isError"], code=("OK" if not r["isError"] else "E9999"),
               error=(None if not r["isError"] else r["text"][:300]), tool=canon,
               text=r["text"], source="CursorTouch/Windows-MCP")
    return out

BIT_TOOLS = {"list","open","close","tabs","goto","snapshot","mcp","click","type","press","screenshot"}
# --- resident bitbrowser daemon (keepalive 2026-12-22): one node proc, CDP reused ---
_bit_proc=None; _bit_lock=threading.Lock()
def _bit_start(node, script):
    global _bit_proc
    _bit_proc=subprocess.Popen([node,script,"--daemon"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,text=True,encoding="utf-8",errors="replace",cwd=SAFE_CWD,
        creationflags=NO_WINDOW,bufsize=1)
    ready=_bit_proc.stdout.readline()
    if "ready" not in (ready or ""): raise RuntimeError("bit daemon not ready %r"%(ready,))
    return _bit_proc
def _bit_call(node,script,tool,args,timeout):
    global _bit_proc
    with _bit_lock:
        for attempt in (1,2):
            try:
                if _bit_proc is None or _bit_proc.poll() is not None: _bit_start(node,script)
                _bit_proc.stdin.write(json.dumps({"tool":tool,"args":args})+"\n"); _bit_proc.stdin.flush()
            except Exception:
                if attempt==2: raise
                _bit_proc=None; continue
            box={}
            def _rd():
                try: box["line"]=_bit_proc.stdout.readline()
                except Exception: box["line"]=None
            th=threading.Thread(target=_rd,daemon=True); th.start(); th.join(timeout)
            if th.is_alive() or not box.get("line"):
                try: _bit_proc.kill()
                except Exception: pass
                _bit_proc=None
                raise TimeoutError("bitbrowser timeout")
            return json.loads(box["line"])

def run_bit(req, t0):
    tool = req.get("tool"); args = req.get("args") or {}
    if not tool: return fail(req, t0, "E1001", "bitbrowser needs tool name")
    if tool not in BIT_TOOLS: return fail(req, t0, "E1003", "unknown bitbrowser tool: "+str(tool), tool=tool)
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bitbrowser.mjs")
    timeout = int(req.get("timeout", 90))
    _node = os.environ.get("EXECUTOR_NODE") or "node"
    try:
        out = _bit_call(_node, script, tool, args, timeout)
    except TimeoutError:
        return fail(req, t0, "E2001", "bitbrowser timeout, resident daemon restarted", tool=tool)
    except Exception as e:
        return fail(req, t0, "E3001", "bitbrowser daemon failed: "+str(e)[:200], tool=tool)
    out["id"] = req.get("id"); out["agent"] = req.get("agent"); out["tool"] = tool
    out["ms"] = round((time.time()-t0)*1000)
    if "code" not in out: out["code"] = "OK" if out.get("ok") else "E9999"
    if not out.get("ok") and not out.get("error"): out["error"] = "bitbrowser failed"
    if tool in ("open","goto") and out.get("ok"):
        try:
            _fb=base64.b64encode(json.dumps({"titleContains":" - \u6bd4\u7279\u6d4f\u89c8\u5668"}).encode()).decode()
            _fl=desktop_call("focus",_fb,timeout=15)
            _fo=json.loads(_fl) if _fl else {}
            out["broughtFront"]=bool(_fo.get("broughtFront")); out["foreground"]=_fo.get("foreground")
            if _fo.get("window"): out["window"]=_fo["window"]
        except Exception as _e:
            out["broughtFront"]=False; out["focusError"]=str(_e)[:200]
    return out


# --- official Jianying MCP (2026-12-22 Ha: 剪映官方MCP) ---
# @capcut/jianying-mcp (ByteDance) stdio, resident via jianying_mcp.mjs.
# kind=jianying tool=<official tool|tools> args={...}; import = attachments
# [{path}] max 10/batch on submit_task/open_and_submit_task/create_and_submit_task.
JY_TOOLS={"tools","claim_invite_reward","get_deeplink","preview_export_artifact","set_assistant","get_jianying_installation","install_jianying","list_projects","preview_video","export_video","show_task_interaction","show_client_update","show_client_install","get_jianying_login_state","video_card_action","interaction_card_action","video_card_player","create_project","open_project","get_jianying_state","submit_task","get_task","cancel_task","respond_interaction","open_and_submit_task","create_and_submit_task","resume_open_and_submit_task","set_editor_window_layout","get_agent_sessions","switch_agent_session","find_nodes"}
_jy_proc=None; _jy_lock=threading.Lock()
def _jy_call(node,script,tool,args,timeout):
    global _jy_proc
    with _jy_lock:
        for attempt in (1,2):
            try:
                if _jy_proc is None or _jy_proc.poll() is not None:
                    _jy_proc=subprocess.Popen([node,script,"--daemon"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL,text=True,encoding="utf-8",errors="replace",cwd=SAFE_CWD,
                        creationflags=NO_WINDOW,bufsize=1)
                    ready=_jy_proc.stdout.readline()
                    if "ready" not in (ready or ""): raise RuntimeError("jianying daemon not ready %r"%(ready,))
                _jy_proc.stdin.write(json.dumps({"tool":tool,"args":args,"timeoutMs":int(timeout*1000)},ensure_ascii=False)+"\n"); _jy_proc.stdin.flush()
            except Exception:
                if attempt==2: raise
                _jy_proc=None; continue
            box={}
            def _rd():
                try: box["line"]=_jy_proc.stdout.readline()
                except Exception: box["line"]=None
            th=threading.Thread(target=_rd,daemon=True); th.start(); th.join(timeout)
            if th.is_alive() or not box.get("line"):
                try: _jy_proc.kill()
                except Exception: pass
                _jy_proc=None
                raise TimeoutError("jianying mcp timeout")
            return json.loads(box["line"])
def run_jianying(req,t0):
    tool=req.get("tool"); args=req.get("args") or {}
    if not tool: return fail(req,t0,"E1001","jianying needs tool name")
    if tool not in JY_TOOLS: return fail(req,t0,"E1003","unknown jianying tool: "+str(tool),tool=tool)
    if not isinstance(args,dict): return fail(req,t0,"E1005","args must be object",tool=tool)
    here=os.path.dirname(os.path.abspath(__file__))
    script=os.path.join(here,"jianying_mcp.mjs")
    if not os.path.isfile(script):  # 签到中心 hub dir fallback
        script=os.path.join(here,"muse-relay","jianying_mcp.mjs")
    node=os.environ.get("EXECUTOR_NODE") or "node"
    timeout=int(req.get("timeout",240))
    try:
        out=_jy_call(node,script,tool,args,timeout)
    except TimeoutError:
        return fail(req,t0,"E2001","jianying mcp timeout, resident daemon restarted",tool=tool)
    except Exception as e:
        return fail(req,t0,"E3001","jianying mcp daemon failed: "+str(e)[:200],tool=tool)
    out["id"]=req.get("id"); out["agent"]=req.get("agent"); out["tool"]=tool
    out["ms"]=round((time.time()-t0)*1000)
    if "code" not in out: out["code"]="OK" if out.get("ok") else "E9999"
    if not out.get("ok") and not out.get("error"): out["error"]="jianying mcp failed"
    return out

# --- Cherry-borrowed named tools (2026-12-22) ---
import glob as _glob, re as _re, html as _html, urllib.parse as _up, platform as _plat
def _ok(req,t0,tool,**kw):
    out=base(req,t0); out.update(ok=True,code="OK",error=None,tool=tool); out.update(kw); return out
def _args(req): 
    a=req.get("args") or {}
    return a if isinstance(a,dict) else None
FILE_TOOLS={"read","write","edit","list","search"}
def run_file(req,t0):
    tool=req.get("tool"); a=_args(req)
    if a is None: return fail(req,t0,"E1005","args must be object",tool=tool)
    if tool not in FILE_TOOLS: return fail(req,t0,"E1003","unknown file tool: "+str(tool),tool=tool)
    path=a.get("path") or a.get("dir") or ""
    try:
        if tool=="list":
            if not path: return fail(req,t0,"E1005","list needs args.path",tool=tool)
            items=[]
            for n in sorted(os.listdir(path))[:int(a.get("limit",200))]:
                fp=os.path.join(path,n)
                try: items.append({"name":n,"dir":os.path.isdir(fp),"bytes":os.path.getsize(fp) if os.path.isfile(fp) else None})
                except Exception: items.append({"name":n})
            return _ok(req,t0,tool,path=path,count=len(items),items=items)
        if tool=="search":
            pat=a.get("pattern") or a.get("query") or ""
            if not path or not pat: return fail(req,t0,"E1005","search needs args.path+pattern",tool=tool)
            hits=[]; rx=_re.compile(pat,_re.I)
            for root,dirs,files in os.walk(path):
                dirs[:]=[d for d in dirs if d not in ("node_modules",".git","__pycache__")]
                for fn in files:
                    fp=os.path.join(root,fn)
                    try:
                        if os.path.getsize(fp)>2000000: continue
                        for i,line in enumerate(open(fp,encoding="utf-8",errors="ignore")):
                            if rx.search(line):
                                hits.append({"file":fp,"line":i+1,"text":line.strip()[:200]})
                                if len(hits)>=int(a.get("limit",50)): return _ok(req,t0,tool,count=len(hits),hits=hits,truncated=True)
                    except Exception: pass
            return _ok(req,t0,tool,count=len(hits),hits=hits)
        if not path: return fail(req,t0,"E1005",tool+" needs args.path",tool=tool)
        if tool=="read":
            data=open(path,encoding="utf-8",errors="replace").read()
            off=int(a.get("offset",0)); lim=int(a.get("limit",8000))
            return _ok(req,t0,tool,path=path,bytes=os.path.getsize(path),chars=len(data),content=data[off:off+lim],truncated=len(data)>off+lim)
        if tool=="write":
            content=a.get("content")
            if content is None: return fail(req,t0,"E1005","write needs args.content",tool=tool)
            mode="a" if a.get("append") else "w"
            os.makedirs(os.path.dirname(os.path.abspath(path)),exist_ok=True)
            with open(path,mode,encoding="utf-8") as f: f.write(str(content))
            return _ok(req,t0,tool,path=path,bytes=os.path.getsize(path),written=len(str(content)))
        if tool=="edit":
            old=a.get("old"); new=a.get("new")
            if old is None or new is None: return fail(req,t0,"E1005","edit needs args.old+new",tool=tool)
            data=open(path,encoding="utf-8").read(); n=data.count(str(old))
            if n==0: return fail(req,t0,"E2006","old text not found, nothing changed",tool=tool,path=path)
            open(path,"w",encoding="utf-8").write(data.replace(str(old),str(new),1 if not a.get("all") else -1))
            return _ok(req,t0,tool,path=path,replaced=n if a.get("all") else 1,bytes=os.path.getsize(path))
    except FileNotFoundError: return fail(req,t0,"E2006","path not found: "+str(path),tool=tool)
    except Exception as e: return fail(req,t0,"E9999",tool+" failed: "+str(e)[:200],tool=tool)

def _fetch(url,timeout=20):
    # curl.exe uses Windows cert store (hub python SSL verify fails on this PC)
    _p=subprocess.Popen(["curl","-s","-L","-m",str(timeout),"-A","Mozilla/5.0",
                      "-w","\n__STATUS__%{http_code} %{url_effective}",url],
                     stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding="utf-8",errors="replace",creationflags=NO_WINDOW)
    _e=_cur_entry()
    if _e is not None:
        _e["proc"]=_p
        if _e["cancelled"]: _kill_tree(_p.pid)
    try: _so,_se=_p.communicate(timeout=timeout+10)
    except subprocess.TimeoutExpired:
        _kill_tree(_p.pid); raise
    class _R: pass
    r=_R(); r.stdout=_so; r.stderr=_se; r.returncode=_p.returncode
    body=r.stdout or ""
    m=_re.search(r"\n__STATUS__(\d+) (\S+)$",body)
    if m: return int(m.group(1)), m.group(2), body[:m.start()]
    if r.returncode!=0: raise RuntimeError("curl exit %s %s"%(r.returncode,(r.stderr or "")[:150]))
    return 200, url, body

def _exa_search(q, limit):
    # Exa free MCP (no key, same as Cherry client web_search). Returns list or [].
    import json as _json
    body = _json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                        "params": {"name": "web_search_exa",
                                   "arguments": {"query": q, "numResults": int(limit)}}})
    _p = subprocess.Popen(["curl", "-s", "-m", "25", "-X", "POST", "https://mcp.exa.ai/mcp",
                           "-H", "Content-Type: application/json",
                           "-H", "Accept: application/json, text/event-stream",
                           "-d", body],
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                          encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    _e = _cur_entry()
    if _e is not None:
        _e["proc"] = _p
        if _e["cancelled"]: _kill_tree(_p.pid)
    try: _so, _se = _p.communicate(timeout=35)
    except subprocess.TimeoutExpired:
        _kill_tree(_p.pid); return []
    text = ""
    for line in (_so or "").splitlines():
        line = line.strip()
        if line.startswith("data:"): line = line[5:].strip()
        if not line.startswith("{"): continue
        try: msg = _json.loads(line)
        except Exception: continue
        if msg.get("error"): return []
        for c in ((msg.get("result") or {}).get("content") or []):
            if c.get("type") == "text": text += c.get("text") or ""
    res = []
    for block in _re.split(r"\n---\n", text):
        mt = _re.search(r"^Title:\s*(.+)$", block, _re.M)
        mu = _re.search(r"^URL:\s*(\S+)$", block, _re.M)
        if mt and mu:
            mh = _re.search(r"Highlights:\s*(.+)", block, _re.S)
            snip = _re.sub(r"\s+", " ", (mh.group(1) if mh else "")).strip()[:300]
            res.append({"title": mt.group(1).strip(), "url": mu.group(1).strip(), "snippet": snip})
        if len(res) >= int(limit): break
    return res

def run_web(req,t0):
    tool=req.get("tool"); a=_args(req) or {}
    try:
        if tool=="fetch":
            url=a.get("url") or ""
            if not url: return fail(req,t0,"E1005","fetch needs args.url",tool=tool)
            st,final,body=_fetch(url)
            title=_re.search(r"<title[^>]*>(.*?)</title>",body,_re.S|_re.I)
            text=_re.sub(r"<(script|style)[^>]*>.*?</\1>"," ",body,flags=_re.S|_re.I)
            text=_html.unescape(_re.sub(r"<[^>]+>"," ",text)); text=_re.sub(r"\s+"," ",text).strip()
            return _ok(req,t0,tool,status=st,url=final,title=_html.unescape(title.group(1).strip()) if title else "",chars=len(text),content=text[:int(a.get("limit",8000))])
        if tool in ("search","web_search"):
            q=a.get("query") or a.get("q") or ""
            if not q: return fail(req,t0,"E1005","search needs args.query",tool=tool)
            res=_exa_search(q, a.get("limit",10))
            if res: return _ok(req,t0,tool,query=q,engine="exa",count=len(res),results=res)
            res=[]; engine="duckduckgo"
            st,final,body=_fetch("https://lite.duckduckgo.com/lite/?q="+_up.quote(q))
            for m in _re.finditer(r"class=\"result-link\"[^>]*href=\"([^\"]+)\"[^>]*>(.*?)</a>|<a[^>]*href=\"([^\"]+)\"[^>]*class=\"result-link\"[^>]*>(.*?)</a>",body,_re.S):
                href=_html.unescape(m.group(1) or m.group(3))
                mm=_re.search(r"uddg=([^&]+)",href)
                if mm: href=_up.unquote(mm.group(1))
                res.append({"title":_html.unescape(_re.sub(r"<[^>]+>","",m.group(2) or m.group(4) or "")).strip(),"url":href})
                if len(res)>=int(a.get("limit",10)): break
            if not res:
                engine="bing"
                st,final,body=_fetch("https://www.bing.com/search?q="+_up.quote(q))
                for m in _re.finditer(r"<h2[^>]*>\s*<a[^>]*href=\"([^\"]+)\"[^>]*>(.*?)</a>",body,_re.S):
                    href=_html.unescape(m.group(1))
                    mm=_re.search(r"[?&]u=a1([^&]+)",href)
                    if mm:
                        import base64 as _b64
                        try: href=_b64.urlsafe_b64decode(mm.group(1)+"==").decode("utf-8","replace")
                        except Exception: pass
                    res.append({"title":_html.unescape(_re.sub(r"<[^>]+>","",m.group(2))).strip(),"url":href})
                    if len(res)>=int(a.get("limit",10)): break
            if not res: return fail(req,t0,"E2002","search returned no results (engine may block)",tool=tool,status=st)
            return _ok(req,t0,tool,query=q,engine=engine,count=len(res),results=res)
        return fail(req,t0,"E1003","unknown web tool: "+str(tool),tool=tool)
    except Exception as e: return fail(req,t0,"E2007","web failed: "+str(e)[:200],tool=tool)

KB_DIRS=[r"D:\xray-vm\deploy\kb"]
def run_kb(req,t0):
    tool=req.get("tool"); a=_args(req) or {}
    dirs=a.get("dirs") or KB_DIRS
    try:
        files=[]
        for d in dirs:
            for fp in _glob.glob(os.path.join(d,"**","*.*"),recursive=True):
                if fp.lower().endswith((".md",".txt")): files.append(fp)
        if tool=="list":
            return _ok(req,t0,tool,count=len(files),files=[{"path":f,"bytes":os.path.getsize(f)} for f in sorted(files)])
        if tool=="read":
            name=a.get("path") or a.get("name") or ""
            hit=[f for f in files if f==name or os.path.basename(f)==name or name in os.path.basename(f)]
            if not hit: return fail(req,t0,"E2006","kb file not found: "+str(name),tool=tool)
            data=open(hit[0],encoding="utf-8",errors="replace").read()
            return _ok(req,t0,tool,path=hit[0],chars=len(data),content=data[:int(a.get("limit",8000))])
        if tool=="search":
            q=a.get("query") or a.get("pattern") or ""
            if not q: return fail(req,t0,"E1005","kb search needs args.query",tool=tool)
            hits=[]; rx=_re.compile(_re.escape(q),_re.I)
            for fp in files:
                try:
                    for i,line in enumerate(open(fp,encoding="utf-8",errors="ignore")):
                        if rx.search(line):
                            hits.append({"file":os.path.basename(fp),"line":i+1,"text":line.strip()[:200]})
                            if len(hits)>=int(a.get("limit",30)): return _ok(req,t0,tool,count=len(hits),hits=hits,truncated=True)
                except Exception: pass
            return _ok(req,t0,tool,count=len(hits),hits=hits)
        return fail(req,t0,"E1003","unknown kb tool: "+str(tool),tool=tool)
    except Exception as e: return fail(req,t0,"E9999","kb failed: "+str(e)[:200],tool=tool)


def auto_allow_clipboard(req=None, t0=None):
    """UIA 在 Chrome 找站点权限气泡里的 '允许' 按钮并 Invoke; 没气泡 found=false 不报错。"""
    import time as _t
    t0 = t0 or _t.time()
    ps = r"""
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$root = [System.Windows.Automation.AutomationElement]::RootElement
$cond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Button)
$wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)
$target = $null
foreach ($w in $wins) {
  $nm = $w.Current.Name
  # UIAFIX_V1: 标题不含Chrome但class=Chrome_WidgetWin_1的真Chrome窗也要认; 排除msedge
  $cls = $w.Current.ClassName
  if ($cls -ne 'Chrome_WidgetWin_1') { continue }
  $wpid = 0; [void][System.Windows.Automation.AutomationElement]::FromHandle([IntPtr][int64]$w.Current.NativeWindowHandle)
  try { $pnm = (Get-Process -Id $w.Current.ProcessId -ErrorAction Stop).ProcessName } catch { $pnm = '' }
  if ($pnm -eq 'msedge') { continue }
  if ($nm -notmatch 'Chrome' -and $cls -ne 'Chrome_WidgetWin_1') { continue }
  $btns = $w.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
  foreach ($b in $btns) {
    $bn = $b.Current.Name
    if ($bn -match '允许|Allow') {
      $r = $b.Current.BoundingRectangle
      if ($r.X -gt 0 -and $r.Width -gt 0) { $target = $b; break }
    }
  }
  if ($target) { break }
}
if ($target) {
  $r = $target.Current.BoundingRectangle
  $ip = $target.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
  $ip.Invoke()
  "FOUND x=$([int]$r.X) y=$([int]$r.Y) w=$([int]$r.Width) h=$([int]$r.Height) name=$($target.Current.Name)"
} else { "NOTFOUND" }
"""
    found, clicked, method, detail = False, False, 'uia-invoke', ''
    try:
        out = subprocess.run(['powershell','-NoProfile','-WindowStyle','Hidden','-ExecutionPolicy','Bypass','-Command',ps],
                             creationflags=NO_WINDOW, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=20)
        detail = (out.stdout or '').strip()[:200]
        if detail.startswith('FOUND'):
            found = True; clicked = True
    except Exception as e:
        detail = 'ERR:' + str(e)[:160]
    return {'ok': True, 'found': found, 'clicked': clicked, 'method': method,
            'detail': detail, 'ms': round((_t.time()-t0)*1000)}

def _clipboard(set_text=None):
    # Win32 clipboard via ctypes: no per-command powershell spawn
    import ctypes
    u=ctypes.windll.user32; k=ctypes.windll.kernel32
    k.GlobalAlloc.restype=ctypes.c_void_p; k.GlobalLock.restype=ctypes.c_void_p
    k.GlobalLock.argtypes=[ctypes.c_void_p]; k.GlobalUnlock.argtypes=[ctypes.c_void_p]
    u.GetClipboardData.restype=ctypes.c_void_p; u.SetClipboardData.argtypes=[ctypes.c_uint,ctypes.c_void_p]
    CF_UNICODETEXT=13; GMEM_MOVEABLE=2
    if not u.OpenClipboard(None): raise RuntimeError("OpenClipboard failed")
    try:
        if set_text is not None:
            u.EmptyClipboard()
            data=str(set_text).encode("utf-16-le")+b"\x00\x00"
            h=k.GlobalAlloc(GMEM_MOVEABLE,len(data))
            ptr=k.GlobalLock(h); ctypes.memmove(ptr,data,len(data)); k.GlobalUnlock(h)
            if not u.SetClipboardData(CF_UNICODETEXT,h): raise RuntimeError("SetClipboardData failed")
            return str(set_text)
        h=u.GetClipboardData(CF_UNICODETEXT)
        if not h: return ""
        ptr=k.GlobalLock(h)
        try: return ctypes.wstring_at(ptr)
        finally: k.GlobalUnlock(h)
    finally: u.CloseClipboard()

def run_sys(req,t0):
    tool=req.get("tool"); a=_args(req) or {}
    try:
        if tool=="sysinfo":
            import shutil as _sh
            du=_sh.disk_usage("C:\\")
            return _ok(req,t0,tool,os=_plat.platform(),python=sys.version.split()[0],cpu=os.cpu_count(),
                       diskC_freeGB=round(du.free/1e9,1),diskC_totalGB=round(du.total/1e9,1),cwd=SAFE_CWD)
        if tool=="process":
            name=(a.get("name") or "").lower()
            out=subprocess.run(["tasklist","/FO","CSV","/NH"],creationflags=NO_WINDOW,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=20).stdout
            procs=[]
            for line in out.splitlines():
                parts=[x.strip('"') for x in line.split('","')]
                if len(parts)>=2 and (not name or name in parts[0].lower()):
                    procs.append({"name":parts[0],"pid":int(parts[1]) if parts[1].isdigit() else parts[1],"mem":parts[4] if len(parts)>4 else None})
            return _ok(req,t0,tool,count=len(procs),processes=procs[:int(a.get("limit",50))])
        if tool=="auto_allow_clipboard":
            return _ok(req,t0,tool,**auto_allow_clipboard(req,t0))
        if tool=="clipboard":
            txt=_clipboard(a.get("text") if a.get("text") is not None else None)
            if a.get("text") is not None: return _ok(req,t0,tool,set=True,chars=len(str(a["text"])))
            return _ok(req,t0,tool,chars=len(txt),text=txt[:8000])
        if tool=="notify":
            title=str(a.get("title") or "executor"); msg=str(a.get("message") or a.get("text") or "")
            if not msg: return fail(req,t0,"E1005","notify needs args.message",tool=tool)
            ps="Add-Type -AssemblyName System.Windows.Forms; $n=New-Object System.Windows.Forms.NotifyIcon; $n.Icon=[System.Drawing.SystemIcons]::Information; $n.Visible=$true; $n.ShowBalloonTip(5000,$env:NT_T,$env:NT_M,[System.Windows.Forms.ToolTipIcon]::Info); Start-Sleep 1; $n.Dispose()"
            subprocess.Popen(["powershell","-NoProfile","-WindowStyle","Hidden","-Command",ps],creationflags=NO_WINDOW,env=dict(os.environ,NT_T=title,NT_M=msg),cwd=SAFE_CWD)
            return _ok(req,t0,tool,notified=True,title=title)
        return fail(req,t0,"E1003","unknown sys tool: "+str(tool),tool=tool)
    except Exception as e: return fail(req,t0,"E9999","sys failed: "+str(e)[:200],tool=tool)

def run_exec(req,t0):
    a=_args(req) or {}
    shell=(req.get("tool") or a.get("shell") or a.get("type") or "").lower()
    cmd=req.get("command") or req.get("code") or a.get("command") or a.get("code") or ""
    if shell in ("cmd","shell","command"):
        if not str(cmd).strip(): return fail(req,t0,"E1004","empty cmd command, nothing ran",done=False)
        out=run_proc(req,t0,str(cmd),shell=True); out["shell"]="cmd"; return out
    if shell in ("powershell","ps","pwsh"):
        if not str(cmd).strip(): return fail(req,t0,"E1004","empty powershell command, nothing ran",done=False)
        out=run_proc(req,t0,["powershell","-NoProfile","-WindowStyle","Hidden","-ExecutionPolicy","Bypass","-Command",str(cmd)]); out["shell"]="powershell"; return out
    if shell in ("python","py"):
        if not str(cmd).strip(): return fail(req,t0,"E1004","empty python code, nothing ran",done=False)
        out=run_proc(req,t0,[sys.executable,"-u","-c",str(cmd)]); out["shell"]="python"; return out
    return fail(req,t0,"E1003","exec tool must be cmd/powershell/python, got: "+str(shell))

def _run_inner(req):
    t0 = time.time()
    if not isinstance(req, dict) or not req.get("id"):
        return fail(req if isinstance(req, dict) else {}, t0, "E1001", "missing id")
    kind = req.get("kind")
    if kind == "batch":
        steps=(req.get("args") or {}).get("steps") or req.get("steps") or []
        if not steps: return fail(req,t0,"E1005","batch needs args.steps[]")
        # BATCH-PARALLEL-20261223: was sequential (3x2s=6430ms); run steps in
        # parallel threads, preserve order in results.
        from concurrent.futures import ThreadPoolExecutor as _TPE
        def _one(i_st):
            i,st=i_st
            sub=dict(st); sub["id"]=str(req.get("id"))+"-"+str(i); sub.setdefault("agent",req.get("agent"))
            _rej=_gate_reject(sub, time.time())
            return _rej if _rej else _run_inner(sub)
        with _TPE(max_workers=min(8,len(steps))) as _ex:
            results=list(_ex.map(_one, list(enumerate(steps))))
        ok=all(r.get("ok") for r in results)
        return {"id":req.get("id"),"agent":req.get("agent"),"ok":ok,"code":"OK" if ok else "E2002","error":None,"ms":int((time.time()-t0)*1000),"count":len(results),"results":results}
    if kind == "browser": return run_browser(req, t0)
    if kind == "desktop": return run_desktop(req, t0)
    if kind in ("winmcp","windows-mcp"): return run_winmcp(req, t0)
    if kind in ("bitbrowser","bit"): return run_bit(req, t0)
    if kind in ("jianying","capcut","jy"): return run_jianying(req, t0)
    if kind == "python":
        code = req.get("code")
        if not code or not str(code).strip():
            return fail(req, t0, "E1004", "empty python code, nothing ran", done=False)
        return run_proc(req, t0, [sys.executable, "-u", "-c", str(code)])
    if kind == "file": return run_file(req, t0)
    if kind == "web": return run_web(req, t0)
    if kind == "kb": return run_kb(req, t0)
    if kind == "sys": return run_sys(req, t0)
    if kind in ("exec","cmd","powershell"): 
        if kind in ("cmd","powershell") and not req.get("tool"): req["tool"]=kind
        return run_exec(req, t0)
    if kind == "shell":
        cmd = req.get("command")
        if not cmd or not str(cmd).strip():
            return fail(req, t0, "E1004", "empty shell command, nothing ran", done=False)
        return run_proc(req, t0, str(cmd), shell=True)
    return fail(req, t0, "E1002", "unknown kind: %r (use browser/desktop/bitbrowser/jianying/python/shell/file/web/kb/sys/exec)" % (kind,))

def _stamp(out):
    # STAMP-20261223: hub-source stamp at single exit (incl batch sub-results)
    if isinstance(out, dict):
        if not out.get("executor"): out["executor"]=os.environ.get("EXECUTOR_NAME") or "默认"
        out.setdefault("stamped_by","hub-source")
        if not out.get("computer"): out["computer"]=os.environ.get("COMPUTERNAME","")
        for _r in out.get("results") or []: _stamp(_r)
    return out

def run(req):
    t0 = time.time()
    if not isinstance(req, dict) or not req.get("id"):
        return fail(req if isinstance(req, dict) else {}, t0, "E1001", "missing id")
    kind = req.get("kind"); tool = req.get("tool")
    if kind == "stopgate":
        return _stamp(run_stopgate(req, t0))
    _rej = _gate_reject(req, t0)
    if _rej:
        return _stamp(_rej)
    if kind in ("cancel", "stop", "tasks") or (kind == "sys" and tool in
            ("cancel", "stop", "cancel_all", "stop_all", "tasks", "running")):
        return _stamp(run_cancel(req, t0))
    entry = _task_reg(req, kind)
    _TL.entry = entry
    try:
        out = _run_inner(req)
    finally:
        _TL.entry = None
        _task_unreg(entry)
    if entry["cancelled"] and isinstance(out, dict) and out.get("code") != "E2008":
        return fail(req, t0, "E2008", "cancelled by user, task stopped",
                    cancelled=True, done=False, tool=tool, origCode=out.get("code"))
    return _stamp(out)

class H(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.1"  # keepalive: pc_bridge reuses one TCP per port
    def log_message(self, *a): pass
    def _j(self, c, o):
        b = json.dumps(o, ensure_ascii=False).encode()
        self.send_response(c); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.send_header("Connection","keep-alive"); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        self._j(200, {"ok": True, "code": "OK", "hub": "realtime-v2",
                      "port": self.server.server_port, "ports": PORTS})
    def do_POST(self):
        req = {}
        try:
            n = int(self.headers.get("Content-Length") or 0)
            req = json.loads(self.rfile.read(n) or b"{}")
            self._j(200, run(req))
        except Exception as e:
            self._j(200, fail(req, time.time(), "E1001", "bad json/format: " + str(e)[:200]))

if __name__ == "__main__":
    for port in PORTS:
        srv = ThreadingHTTPServer(("127.0.0.1", port), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        print("listen", port, flush=True)
    threading.Event().wait()
