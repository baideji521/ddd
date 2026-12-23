# -*- coding: utf-8 -*-
"""千问办公挂件适配：原样复用 apps\\qwen\\qwen_work_widget.py 的 Widget。

在挂件基础上补了两件事：
  1. 只要合集窗口开着，就盯着中转（healthz + 端口），掉线立刻拉起来；
  2. 中转的每次启动/掉线/重启、stderr 都写进 logs\\relay_watch.log /
     logs\\relay_stderr.log，方便查“为什么动不动未中转”。
"""
import os
import re
import socket
import subprocess
import sys
import threading
import time
import traceback

from PyQt5.QtCore import Qt

from hub import manual, paths, theme

ROOT = paths.QWEN

HUB = paths.HERE
LOGS = paths.LOGS
WATCH_LOG = os.path.join(LOGS, "relay_watch.log")
ERR_LOG = os.path.join(LOGS, "relay_stderr.log")

def bj_str(fmt: str, t=None) -> str:
    """按北京时间(UTC+8)格式化，不依赖系统时区（见 2026-12-18 时区锁死事故）。"""
    return time.strftime(fmt, time.gmtime((time.time() if t is None else t) + 8 * 3600))


_log_lock = threading.Lock()
_err_fh = {"f": None}
_state = {"up": None, "ui": None, "fail": 0, "last_beat": 0.0, "down_at": None}
_starting = {"on": False}
_checking = {"on": False}
_spawn_lock = threading.Lock()
_widget = {"w": None}
_strict_alive = {"fn": None}
_OFFLINE = {"on": False}
# 手动点刷新时置位：这一次刷新无条件联网（见 hub/manual.py）
_MANUAL = manual.manual_flag()


def _log(msg):
    try:
        os.makedirs(LOGS, exist_ok=True)
        line = "%s [hub=%d] %s" % (bj_str("%Y-%m-%d %H:%M:%S"),
                                   os.getpid(), msg)
        with _log_lock:
            with open(WATCH_LOG, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except Exception:
        pass


def ensure_path():
    if ROOT not in sys.path:
        sys.path.append(ROOT)


def _port_open(timeout=0.6):
    try:
        ensure_path()
        import qwen_work_widget as QW
        with socket.create_connection(("127.0.0.1", QW.RELAY_PORT),
                                      timeout=timeout):
            return True
    except Exception:
        return False


# --------------------------------------------------------------- 面板补丁
def _patch(cls):
    if getattr(cls, "_hub_patched", False):
        return
    _orig_refresh = cls.refresh_data
    _orig_tasks = cls.do_tasks

    def refresh_data(self):
        if _MANUAL["on"]:
            _MANUAL["on"] = False
            return _orig_refresh(self)
        # 启动时用缓存秒开，只跳过*那一次*自动刷新；之后必须能正常联网，
        # 否则账号恢复/任务刷新都会永远不生效。
        if getattr(self, "_hub_offline", False):
            self._hub_offline = False
            return
        if _OFFLINE["on"]:
            # 模块级全局标志以前永不复位 → daily 跨日心跳的刷新被永久拦死。
            # 改成用过即清（与 _hub_offline 一致）。
            _OFFLINE["on"] = False
            return
        return _orig_refresh(self)

    def do_tasks(self, manual=False):
        # 手动点「做任务」同样不受今日缓存影响（只影响这一轮）
        if _MANUAL["on"]:
            _MANUAL["on"] = False
            return _orig_tasks(self, manual)
        # 做任务不能被缓存标志永久拦住：过 0 点后靠它把今天的任务做掉。
        if getattr(self, "_hub_offline", False):
            self._hub_offline = False
        if _OFFLINE["on"] and not manual:
            _OFFLINE["on"] = False
            return
        return _orig_tasks(self, manual)

    cls.refresh_data = refresh_data
    cls.do_tasks = do_tasks
    cls._restore_geo = lambda self: None         # 位置尺寸由合集管理
    cls.closeEvent = lambda self, e: e.ignore()  # 关闭面板不能停中转
    # ★ 开机自启重定向到“签到中心.bat → main.pyw”，而不是拉起独立的
    # qwen_work_widget.py（2026-12-14 用户反馈这是 bug）。
    cls._startup_path = staticmethod(paths.hub_startup_bat)

    def _hub_sync_autostart(self):
        try:
            self.chk_auto.blockSignals(True)
            self.chk_auto.setChecked(paths.hub_autostart_enabled())
            self.chk_auto.blockSignals(False)
        except Exception:
            pass

    def _hub_toggle_autostart(self, on):
        ok = paths.hub_autostart_set(bool(on))
        if not ok:
            from PyQt5.QtWidgets import QMessageBox
            QMessageBox.warning(self, "自启设置失败", "写启动项失败")
        _hub_sync_autostart(self)

    cls.sync_autostart = _hub_sync_autostart
    cls.toggle_autostart = _hub_toggle_autostart
    cls._hub_patched = True


def _patch_relay_fns(QW):
    """把挂件自己的 start/stop 也改成带日志的版本（按钮、自启都走这里）。"""
    if not getattr(QW, "_hub_relay_patched", False):
        _strict_alive["fn"] = QW.relay_alive

        def relay_alive(timeout=1.5):
            """healthz 忙（正在转发流式回答）时，端口开着也算在线。"""
            try:
                if _strict_alive["fn"](timeout):
                    return True
            except Exception:
                pass
            return _port_open(min(0.8, max(0.2, float(timeout))))

        QW.relay_alive = relay_alive
        QW.start_relay = _start_relay
        _orig_stop = QW.stop_relay

        def stop_relay():
            try:
                frames = [f.strip().splitlines()[-1]
                          for f in traceback.format_stack()[-5:-1]]
                _log("stop_relay() 被调用，调用链：%s" % " <- ".join(frames))
            except Exception:
                pass
            return _orig_stop()

        QW.stop_relay = stop_relay
        QW._hub_relay_patched = True


def create(offline=False):
    ensure_path()
    import qwen_work_widget as QW
    _OFFLINE["on"] = bool(offline)
    _patch(QW.Widget)
    _patch_relay_fns(QW)
    w = QW.Widget()
    w._hub_offline = bool(offline)
    _widget["w"] = w
    w.setWindowFlags(Qt.Widget)
    # 不再 setFixedWidth：固定宽度会把 min=max 锁死，splitter 横向拖不动、
    # 窗口也缩不下去（2026-12-14 用户反馈“3 个标签横向都锁死”）。
    w.setMinimumWidth(380)
    w.setMaximumWidth(16777215)
    w.resize(400, w.height() or 620)
    # 只调布局节奏（边距/间距），样式表已在 qwen_work_widget.py 里同源更新
    theme.normalize(w, root_spacing=theme.METRICS["root_spacing"],
                    card_spacing=theme.METRICS["card_spacing"])
    try:
        w.sig_relay.done.connect(_on_ui_relay)
    except Exception:
        pass
    # 手动点「刷新」/「做任务」= 一定联网，不受今日缓存影响
    manual.install(w, lambda: _MANUAL.__setitem__("on", True))
    _log("创建千问面板 offline=%s" % offline)
    return w


def _on_ui_relay(_name, info):
    ok = bool((info or {}).get("ok"))
    if _state["ui"] is not ok:
        _state["ui"] = ok
        _log("挂件界面探测：%s" % ("在线" if ok else "未连上"))


# --------------------------------------------------------------- 中转守护
def ensure_alive():
    """定时器入口：放到后台线程，避免 healthz 超时卡住界面。"""
    if _checking["on"]:
        return
    _checking["on"] = True
    threading.Thread(target=_check_relay, name="hub-qwen-watch",
                     daemon=True).start()


def _check_relay():
    try:
        ensure_path()
        import qwen_work_widget as QW
    except Exception as exc:
        _log("导入千问挂件失败：%r" % (exc,))
        return
    try:
        proc = QW._RELAY_PROC.get("p")
        pid = getattr(proc, "pid", 0) or 0
        code = None
        if proc is not None:
            try:
                code = proc.poll()
            except Exception:
                code = None

        try:
            strict = _strict_alive["fn"] or QW.relay_alive
            alive = strict(1.2)
        except Exception:
            alive = False

        if alive:
            _state["fail"] = 0
            _state["down_at"] = None
            if _state["up"] is not True:
                _state["up"] = True
                _log("中转在线 pid=%s" % (pid or "外部进程"))
            elif time.time() - _state["last_beat"] > 600:
                _state["last_beat"] = time.time()
                _log("中转心跳正常 pid=%s" % (pid or "外部进程"))
            return

        if _state["down_at"] is None:
            _state["down_at"] = time.time()
        opened = _port_open(0.8)
        # 端口还在监听：healthz 只是被流式转发占住，算在线，绝不重启
        if opened:
            _state["fail"] = 0
            if _state["up"] is not True:
                _state["up"] = True
                _log("端口 %s 在监听，中转视为在线（healthz 忙）" % QW.RELAY_PORT)
            return

        # 挂件正在切账号时会主动停/起中转，别跟它抢（最多让 90 秒）
        w = _widget.get("w")
        if (w is not None and getattr(w, "_switch_busy", False)
                and time.time() - _state["down_at"] < 90):
            _log("挂件正在切换账号，暂不重启中转")
            return

        if _state["up"] is not False:
            _state["up"] = False
            if proc is None:
                _log("中转不在：端口 %s 未监听" % QW.RELAY_PORT)
            else:
                _log("中转掉线：pid=%s 退出码=%s 端口监听=%s"
                     % (pid or "无", code, opened))
        _state["fail"] = 0

        if _starting["on"]:
            _log("已有重启任务在进行，跳过")
            return
        _starting["on"] = True
        _log("开始重新拉起中转")
        threading.Thread(target=_start_relay, name="hub-qwen-relay",
                         daemon=True).start()
    except Exception:
        _log("守护异常：\n%s" % traceback.format_exc())
    finally:
        _checking["on"] = False


def _start_relay():
    if not _spawn_lock.acquire(False):
        _log("另一个启动任务正在进行，跳过")
        _starting["on"] = False
        return
    try:
        ensure_path()
        import qwen_work_widget as QW

        old = QW._RELAY_PROC.get("p")
        if old is not None and old.poll() is None:
            # 旧进程可能正在启动自检（要 2 秒才监听），等它一会儿
            for _ in range(12):
                if _port_open(0.4):
                    _log("端口 %s 已开（pid=%d），不重复拉起"
                         % (QW.RELAY_PORT, old.pid))
                    return
                if old.poll() is not None:
                    break
                time.sleep(0.5)
            if _port_open(0.4):
                return
            if old.poll() is None:
                _log("旧中转 pid=%d 迟迟不监听，结束它" % old.pid)
                try:
                    old.terminate()
                    old.wait(timeout=3)
                except Exception:
                    try:
                        old.kill()
                    except Exception:
                        pass
                time.sleep(0.4)

        if QW.relay_alive(0.6):
            _log("端口 %s 上已有中转在跑，不重复拉起" % QW.RELAY_PORT)
            return

        script = os.path.join(QW.BASE, "qwenwork_relay.py")
        if not os.path.isfile(script):
            _log("找不到中转脚本：%s" % script)
            return
        exe = QW.RELAY_PY if os.path.isfile(QW.RELAY_PY) else QW.PY

        os.makedirs(LOGS, exist_ok=True)
        if _err_fh["f"] is None:
            try:
                if os.path.getsize(ERR_LOG) > 2 * 1024 * 1024:
                    os.replace(ERR_LOG, ERR_LOG + ".1")
            except OSError:
                pass
            _err_fh["f"] = open(ERR_LOG, "ab", buffering=0)
        p = subprocess.Popen(
            [exe, script, "--port", str(QW.RELAY_PORT),
             "--parent-pid", str(os.getpid())],
            cwd=QW.BASE, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=_err_fh["f"],
            env=QW._py_env(), creationflags=0x08000000)
        QW._RELAY_PROC["p"] = p
        try:
            QW._bind_to_job(p.pid)
        except Exception:
            pass
        _log("已拉起中转 pid=%d parent=%d" % (p.pid, os.getpid()))
    except Exception:
        _log("拉起中转失败：\n%s" % traceback.format_exc())
    finally:
        _starting["on"] = False
        _spawn_lock.release()


def boot():
    """后台清掉旧实例和旧中转（不动本进程拉起的那个）。"""
    # 模型自动更新：账号表 / 轮询池一变就同步进 Cherry Studio
    try:
        import qwen_sync_watch
        qwen_sync_watch.start()
    except Exception:
        pass
    if os.environ.get("SIGNIN_HUB_NO_KILL") == "1":
        return
    threading.Thread(target=_kill_stale, name="hub-qwen-kill",
                     daemon=True).start()


def _kill_stale():
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    ps = r"""
$me = %d
$all = @{}
Get-CimInstance Win32_Process | ForEach-Object { $all[[int]$_.ProcessId] = $_ }
$anc = @{}
$p = $me
while ($p -gt 0 -and $all.ContainsKey($p)) { $anc[$p] = $true; $p = [int]$all[$p].ParentProcessId }
Get-CimInstance Win32_Process | Where-Object {
  -not $anc.ContainsKey([int]$_.ProcessId) -and (
    $_.Name -eq '千问办公签到.exe' -or
    (($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and
     ($_.CommandLine -match 'qwen_work_widget\.py' -or
      ($_.CommandLine -match 'qwenwork_relay' -and $_.CommandLine -notmatch '--parent-pid %d')))
  )
} | ForEach-Object { $_.ProcessId }
""" % (os.getpid(), os.getpid())
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, timeout=30,
                           creationflags=(flags) | 0x08000000)
    except Exception:
        _log("清场脚本执行失败：%s" % traceback.format_exc())
        return
    pids = [b.decode() for b in re.findall(rb"\d+", r.stdout or b"")]
    if not pids:
        return
    _log("清场：结束旧进程 %s" % ", ".join(pids))
    for pid in pids:
        try:
            subprocess.run(["taskkill", "/PID", pid, "/T", "/F"],
                           capture_output=True, timeout=15,
                           creationflags=(flags) | 0x08000000)
        except Exception:
            pass


# --------------------------------------------------------------- 本地快照
def attach_cache(w):
    try:
        ensure_path()
        from hub import cache
        import qwenwork_tasks as T

        def complete(widget):
            """千问只看任务：所有账号今日任务都做满才算完成。"""
            try:
                names = [a.get("name") for a in widget.accounts]
                if not names:
                    return False
                for n in names:
                    st = T.stats(n)
                    if not (st.get("limit") and st.get("used", 0) >= st["limit"]):
                        return False
                return True
            except Exception:
                return False

        def rec(name, data):
            store = dict(getattr(w, "_hub_cache", {}) or {})
            store[name] = data
            w._hub_cache = store
            cache.save("qwen", store, complete(w))

        w.sig.done.connect(rec)
    except Exception:
        pass


def apply_cached(w, payload):
    try:
        w._hub_offline = True
        for name, data in (payload or {}).items():
            w.sig.done.emit(name, data)
        ensure_path()
        import qwenwork_tasks as T
        for name in (payload or {}):
            card = w.cards.get(name)
            if card is not None:
                try:
                    card.set_task(T.stats(name))
                except Exception:
                    pass
        w.update_summary()
        # 回放缓存时也要把按钮文案同步成「✓ 任务完成」，
        # 否则卡片显示 3/3 满额、按钮却还是「做任务」。
        try:
            if hasattr(w, "_sync_task_button"):
                w._sync_task_button()
        except Exception:
            pass
    except Exception:
        pass