# -*- coding: utf-8 -*-
"""单实例：打开签到挂件前，先把旧的挂件进程全部强制关掉。

为什么需要：
  挂件是托盘程序，很多人的习惯是「再双击一次」而不是去托盘里找图标。
  以前第二次双击会起第二个挂件：任务栏两个图标、两个定时器各自签到、
  两个都去抢 accounts.json 和 model_state.json，还会各自起一个中转，
  最后 8480 端口只能留一个，另一个的请求全打不通。

  所以入口处做成「后开的赢」：杀掉所有旧的 GUI 进程，再启动新的。
  这就是用户说的「启动签到挂件，自动强制关闭旧进程及旧应用」。

不会误杀的情况：
  - 自己（os.getpid()）
  - 命令行里带 --cli / --cli-relay 的进程（命令行签到、中转本体）
  - 环境变量 TRAE_NO_KILL_OLD=1 时完全跳过（排查问题用）

日志：logs/hook.log（和挂件其它流程写同一个文件）
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import time

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(HERE))

import trae_api as API  # noqa: E402


def log(msg: str) -> None:
    line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        API.LOGS.mkdir(parents=True, exist_ok=True)
        with open(API.LOGS / "hook.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


# 这些命令行特征说明是「挂件本体」（要杀）
_WIDGET_MARKS = ("trae_widget.py", "trae_launcher.py", "trae签到.exe")


def _is_widget(cmdline: str) -> bool:
    """判断该进程是不是签到挂件本体。"""
    low = (cmdline or "").lower().replace("\\", "/")
    if not low:
        return False
    toks = low.split()
    # 命令行任务（--cli signin auto）和中转本体（--cli-relay）不是挂件，
    # 杀了会打断正在跑的签到 / 让 8480 掉线。
    if "--cli-relay" in toks or "--cli" in toks:
        return False
    return any(m in low for m in _WIDGET_MARKS)


def _pids_psutil() -> list:
    out = []
    try:
        import psutil
    except Exception:
        return out
    me = os.getpid()
    try:
        my_ppid = psutil.Process(me).ppid()
    except Exception:
        my_ppid = -1
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            pid = p.info.get("pid")
            if not pid or pid == me:
                continue
            # 父进程也要留：如果是从旧挂件里被拉起来的（不太可能，
            # 但出现过 shell 里手动启动的情形），杀掉父进程会连带自己。
            if my_ppid and pid == my_ppid:
                continue
            name = (p.info.get("name") or "").lower()
            if not any(x in name for x in ("trae签到", "python", "pythonw")):
                continue
            cmd = " ".join(p.info.get("cmdline") or [])
            if _is_widget(cmd):
                out.append(int(pid))
        except Exception:
            continue
    return out


def _pids_powershell() -> list:
    """没有 psutil 时的兜底（打包环境里最坏情况）。"""
    me = os.getpid()
    ps = (
        "Get-CimInstance Win32_Process -Filter "
        "\"Name='python.exe' or Name='pythonw.exe' or Name='TRAE签到.exe'\" "
        "| Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, text=True, timeout=20,
                           encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        import json
        raw = (r.stdout or "").strip()
        if not raw:
            return []
        doc = json.loads(raw)
        if isinstance(doc, dict):
            doc = [doc]
        out = []
        for it in doc:
            pid = it.get("ProcessId")
            if not pid or int(pid) == me:
                continue
            if _is_widget(str(it.get("CommandLine") or "")):
                out.append(int(pid))
        return out
    except Exception:
        return []


def kill_old_widgets(timeout: float = 5.0) -> list:
    """强制结束所有旧的挂件进程，返回被结束的 pid 列表。"""
    if os.environ.get("TRAE_NO_KILL_OLD", "").strip() in ("1", "true", "yes"):
        log("单实例：TRAE_NO_KILL_OLD 已设置，跳过清理旧挂件")
        return []

    me = os.getpid()
    pids = set(_pids_psutil())
    if not pids:
        pids |= set(_pids_powershell())
    pids.discard(me)
    if not pids:
        return []

    for pid in sorted(pids):
        try:
            # 注意：**绝对不能加 /T**。
            # 实测挂件进程的子进程里除了中转，还有用户正在用的
            # Trae CN.exe（客户端）。/T 会连客户端一起杀掉，
            # 表现为「开个挂件，编辑器突然没了」。
            # 只结束挂件自己；它留下的中转孤儿子进程由 relay_hook
            # 的 _kill_old_relay() 负责清理并重启。
            subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                           capture_output=True, timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            log("单实例：已强制关闭旧挂件 pid=%s" % pid)
        except Exception as exc:
            log("单实例：关闭 pid=%s 失败：%s" % (pid, str(exc)[:80]))

    # 等它们真的退出，否则新进程起来仍可能抢 accounts.json
    deadline = time.time() + timeout
    alive = set(pids)
    try:
        import psutil
    except Exception:
        psutil = None
    if psutil is not None:
        while time.time() < deadline and alive:
            for pid in list(alive):
                try:
                    if not psutil.pid_exists(pid):
                        alive.discard(pid)
                except Exception:
                    alive.discard(pid)
            if alive:
                time.sleep(0.2)
    else:
        time.sleep(1.0)
    if alive:
        log("单实例：仍有进程未退出 %s" % sorted(alive))
    return sorted(pids)


if __name__ == "__main__":
    killed = kill_old_widgets()
    print("已关闭 %d 个旧挂件进程：%s" % (len(killed), killed or "无"))
