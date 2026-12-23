# -*- coding: utf-8 -*-
"""签到中心入口。

合集把 TRAE CN / WorkBuddy / 千问办公 三个签到挂件放进一个窗口，
每个挂件仍是各自项目里原来的 Widget，功能互不影响。
"""
import ctypes
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
for p in (os.path.join(HERE, "_shim"), HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

from PyQt5.QtCore import Qt                       # noqa: E402
from PyQt5.QtGui import QFont                     # noqa: E402
from PyQt5.QtWidgets import QApplication          # noqa: E402

# 三个项目里有两份同名 install_opencode.py；提前把分派器注册成正式模块，
# 避免任何一方把项目目录插到 sys.path 前面后抢走这个名字。
import install_opencode as _io_shim               # noqa: E402
sys.modules["install_opencode"] = _io_shim

TITLE = "签到中心"


def _kill_old_hub():
    """后开的赢：关掉已经开着的签到中心（按窗口标题精确找进程）。"""
    u = ctypes.windll.user32
    hwnd = u.FindWindowW(None, TITLE)
    if not hwnd:
        return
    pid = ctypes.c_ulong()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value or pid.value == os.getpid():
        return
    try:
        subprocess.run(["taskkill", "/PID", str(pid.value), "/F"],
                       capture_output=True, timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        time.sleep(0.6)
    except Exception:
        pass


_MUTEX = {"h": None}


def _acquire_single():
    """命名互斥体：保证只有一个签到中心（含旧版本、重复双击）。"""
    try:
        k32 = ctypes.windll.kernel32
        k32.CreateMutexW.restype = ctypes.c_void_p
        h = k32.CreateMutexW(None, False, "Local\\SignInHub_v1")
        if not h:
            return True
        if k32.GetLastError() == 183:      # ERROR_ALREADY_EXISTS
            k32.CloseHandle(h)
            return False
        _MUTEX["h"] = h
        return True
    except Exception:
        return True


def _show_existing():
    """另一个实例还活着：把它叫到前台，返回 True。"""
    u = ctypes.windll.user32
    for _ in range(12):
        hwnd = u.FindWindowW(None, TITLE)
        if hwnd:
            u.ShowWindow(hwnd, 9)          # SW_RESTORE
            u.SetForegroundWindow(hwnd)
            return True
        time.sleep(0.25)
    return False


def main():
    if not _acquire_single():
        if _show_existing():
            return
        # 互斥体在、却找不到窗口：多半是卡死的旧实例，清掉再试一次
        _kill_old_hub()
        time.sleep(0.8)
        if not _acquire_single():
            return
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    app.setApplicationName(TITLE)
    app.setQuitOnLastWindowClosed(False)
    app.setFont(QFont("Microsoft YaHei UI", 10))

    from hub.window import HubWindow
    w = HubWindow()
    w.show()
    w.raise_()
    w.activateWindow()

    if "--selftest" in sys.argv:
        from PyQt5.QtCore import QTimer
        seq = [0, 1, 2, 3, 0]
        state = {"i": 0}

        def step():
            i = state["i"]
            if i >= len(seq):
                app.quit()
                return
            w.select(seq[i])
            app.processEvents()
            print("tab=%d size=%dx%d" % (seq[i], w.width(), w.height()), flush=True)
            state["i"] += 1
            QTimer.singleShot(700, step)

        QTimer.singleShot(600, step)

    sys.exit(app.exec_())


if __name__ == "__main__":
    main()