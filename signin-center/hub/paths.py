# -*- coding: utf-8 -*-
"""签到中心 · 统一路径。

以前三个挂件的目录写死在 panels/*.py、_shim、启动脚本里，搬一次目录要改好几处，
改漏一处就是「启动失败」。现在所有绝对路径都从这里算：
搬目录、改名，只改这一个文件。

    D:\\签到中心
    ├── main.pyw
    ├── hub\\ panels\\ _shim\\ _tests\\
    └── apps\\
        ├── trae\\   TRAE CN 签到
        ├── work\\   WorkBuddy 签到
        └── qwen\\   千问办公签到
"""
import os
import sys

# 项目根：...\签到中心
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APPS = os.path.join(HERE, "apps")

TRAE = os.path.join(APPS, "trae")
WORK = os.path.join(APPS, "work")
QWEN = os.path.join(APPS, "qwen")

TRAE_INTERNAL = os.path.join(TRAE, "_internal")
WORK_INTERNAL = os.path.join(WORK, "_internal")

DATA = os.path.join(HERE, "data")
CACHE = os.path.join(HERE, "cache")
LOGS = os.path.join(HERE, "logs")
ASSETS = os.path.join(HERE, "assets")
SHIM = os.path.join(HERE, "_shim")

# 跑挂件用的解释器（带 PyQt5）。按顺序找，找到就用；
# 也可以用环境变量 SIGNIN_PYTHON / SIGNIN_PYTHONW 覆盖。
_PY_CANDIDATES = [
    r"D:\hub-runtime\Scripts\python.exe",
    r"D:\wb-runtime\cur\resources\vendor\python\python.exe",
]


def _first_existing(paths, fallback):
    for p in paths:
        if p and os.path.isfile(p):
            return p
    return fallback


def python():
    """控制台解释器。"""
    env = os.environ.get("SIGNIN_PYTHON")
    if env and os.path.isfile(env):
        return env
    return _first_existing(_PY_CANDIDATES, sys.executable)


def pythonw():
    """无黑框解释器（托盘程序用）。"""
    env = os.environ.get("SIGNIN_PYTHONW")
    if env and os.path.isfile(env):
        return env
    cands = []
    for p in _PY_CANDIDATES:
        cands.append(os.path.join(os.path.dirname(p), "pythonw.exe"))
    cands.append(os.path.join(os.path.dirname(sys.executable or ""), "pythonw.exe"))
    return _first_existing(cands, sys.executable)


def missing():
    """自检：三个挂件目录是否都在（搬家后最容易踩的坑）。"""
    return [name for name, path in (("trae", TRAE), ("work", WORK), ("qwen", QWEN))
            if not os.path.isdir(path)]


# ---------------------------------------------------------- 统一开机自启
# 面板里三个 widget 自带“开机自启”复选框，原本会把各自独立挂件的
# .bat 写进启动目录（拉起的是单个挂件、不是合集）。在合集里这不对：
# 应该只控制“签到中心.bat → main.pyw”。下面提供统一实现，供 panels 拦截。
def hub_startup_bat():
    return os.path.join(os.environ.get("APPDATA", ""),
                        r"Microsoft\Windows\Start Menu\Programs\Startup",
                        "签到中心.bat")


def hub_autostart_enabled():
    return os.path.isfile(hub_startup_bat())


def hub_autostart_set(on):
    """开/关合集开机自启（写 main.pyw，而不是各独立挂件）。"""
    target = hub_startup_bat()
    try:
        if on:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w", encoding="gbk") as f:
                f.write('@echo off\r\nstart "" "%s" "%s"\r\n'
                        % (pythonw(), os.path.join(HERE, "main.pyw")))
        elif os.path.isfile(target):
            os.remove(target)
        return True
    except OSError:
        return False
