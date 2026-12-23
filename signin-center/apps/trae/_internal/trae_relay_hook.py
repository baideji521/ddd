# -*- coding: utf-8 -*-
"""中转随挂件启停（对齐 WorkBuddy 的 wb_hook.py 做法）。

on_widget_start()：确保 127.0.0.1:8480 在跑（没跑就用当前进程拉起，挂件退出时一起结束）
on_widget_exit() ：结束自己拉起的那个中转

日志：logs/relay.log
自检：python _internal/trae_relay_hook.py --check
"""
from __future__ import annotations

import json
import pathlib
import os
import subprocess
import sys
import threading
import time
import urllib.request

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
sys.path.insert(0, str(HERE))

import trae_api as API  # noqa: E402

PORT = 8480
HEALTH = "http://127.0.0.1:%d/healthz" % PORT
RELAY = HERE / "trae_relay.py"
LOCK = threading.Lock()
PROC = None


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def log(msg: str) -> None:
    line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        API.LOGS.mkdir(parents=True, exist_ok=True)
        with open(API.LOGS / "hook.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def alive(timeout: float = 1.5) -> bool:
    try:
        with _opener().open(HEALTH, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def _kill_old_relay() -> None:
    """关掉占用端口或残留的旧中转进程。

    为什么需要：用户可能先跑源码版中转、再手动打开 exe，
    旧进程占着 8480，新中转起不来（或者你把 exe 里带的那份当旧的）。
    实测表现为「打开 exe 后 OpenCode 还在连老进程」，
    改了代码也不生效。所以 exe 启动时统一清掉旧进程再起新的。

    只杀「命令行里带 trae_relay」的 python 进程 + 占着 8480 的进程，
    不动别的程序；也不会杀自己。
    """
    import os
    me = os.getpid()
    pids = set()

    # 1) 按端口找（谁在监听 8480）
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "tcp"],
                             capture_output=True, text=True, timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        for line in out.splitlines():
            parts = line.split()
            if len(parts) < 5:
                continue
            local, state, pid = parts[1], parts[3].upper(), parts[4]
            if local.endswith(":%d" % PORT) and state == "LISTENING":
                if pid.isdigit():
                    pids.add(int(pid))
    except Exception:
        pass

    # 2) 按命令行找（没监听但没退干净的残留）
    try:
        ps = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe' or "
              "Name='TRAE签到.exe'\" | "
              "Where-Object { $_.CommandLine -match 'trae_relay|--cli-relay' } | "
              "Select-Object -ExpandProperty ProcessId")
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                             capture_output=True, text=True, timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        for line in out.splitlines():
            line = line.strip()
            if line.isdigit():
                pids.add(int(line))
    except Exception:
        pass

    pids.discard(me)
    if not pids:
        return
    for pid in pids:
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                           capture_output=True, timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            log("已关闭旧中转 pid=%s" % pid)
        except Exception:
            pass
    # 等端口真正释放（最多 5 秒）
    for _ in range(10):
        if not alive(timeout=0.5):
            return
        time.sleep(0.5)


def start() -> bool:
    """没在跑就拉起来；返回是否可用。"""
    global PROC
    with LOCK:
        # 2026-12-14：中转在跑就直接沿用，**不再先杀掉重启**。
        # 以前这里 alive() 就 _kill_old_relay()，导致每次升级/重启挂件
        # 都要把中转掐一遍，正在对话的客户端当场断开。
        if alive():
            log("中转已在运行，直接沿用（不重启）")
            return True
        if not RELAY.exists():
            log("找不到 trae_relay.py")
            return False
        # HTTPX-PY-20261223: relay needs httpx; widget python (hub-runtime) lacks it, prefer python with httpx
        py = sys.executable
        for _cand in [os.environ.get("TRAE_RELAY_PYTHON"), r"C:\Program Files\Python312\python.exe", sys.executable]:
            if not _cand or not os.path.exists(_cand): continue
            try:
                if subprocess.run([_cand, "-c", "import httpx"], capture_output=True, timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0:
                    py = _cand; break
            except Exception: pass
        if getattr(sys, "frozen", False):
            cmd = [py, "--cli-relay"]
        else:
            cmd = [py, str(RELAY), "--port", str(PORT)]
        try:
            PROC = subprocess.Popen(
                cmd, cwd=str(HERE),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL)
        except Exception as exc:
            log("拉中转失败：%s" % exc)
            return False
        for _ in range(20):
            time.sleep(0.5)
            if alive():
                log("中转已启动 pid=%s" % PROC.pid)
                return True
        log("中转启动后仍不可用")
        return False


def stop() -> None:
    global PROC
    with LOCK:
        if PROC and PROC.poll() is None:
            try:
                PROC.terminate()
                PROC.wait(timeout=5)
                log("中转已停止")
            except Exception:
                try:
                    PROC.kill()
                except Exception:
                    pass
        PROC = None


def on_widget_start() -> None:
    ok = start()
    try:
        names = API.account_names()
    except Exception:
        names = []
    log("中转 %s；账号 %s" % ("就绪" if ok else "不可用", ", ".join(names) or "无"))


def on_widget_exit() -> None:
    # 2026-12-14：挂件退出**不再停掉中转**。
    # 以前 on_widget_exit → stop()，关一次挂件就断一次对话。
    # 中转改为独立存活，真要停用 hook 的 --stop 或任务管理器。
    log("挂件退出：中转继续运行（不再跟随退出）")


if __name__ == "__main__":
    if "--check" in sys.argv:
        print(json.dumps({"alive": alive(), "port": PORT,
                          "url": "http://127.0.0.1:%d/v1" % PORT},
                         ensure_ascii=False, indent=1))
    elif "--start" in sys.argv:
        print(json.dumps({"ok": start()}, ensure_ascii=False))
    elif "--stop" in sys.argv:
        stop()
        print("stopped")
    else:
        on_widget_start()
        print("relay hook done; alive=%s" % alive())
