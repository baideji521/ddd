# -*- coding: utf-8 -*-
"""千问办公挂件（WorkBuddy 挂件同款）

千问只有「任务中心」与「余额」，没有签到。

版式、配色、字号与 WorkBuddy 挂件保持一致：
    #f5f7fa 背景 / 白卡片 8px 圆角 / #e8ecf0 描边 / 15pt 标题 / 9pt 细节

功能对照：
    WorkBuddy                     本挂件
    ──────────────────────────────────────────────────
    账号卡片 + 今日状态            ✅ 同（显示今日任务 n/3）
    连签天数 / 今日 +积分           ⚠️ WorkBuddy 有；千问没签到，故不适用
    任务中心（每日 3 个，每个 +30）  ✅ 千问特有，纯 HTTP
    切换账号                        ✅ 逐号切换（退出 → 写凭据 → 重启 → 校验）
    开/关（多开实例）                ❌ 千问无多开
    额度查询（表格+卡片）            ✅ 同（含缓存命中列）
    开机自启                        ✅ 同
    置顶                            ✅ 同
    中转启停                        ✅ 新增

用法：
    python qwen_work_widget.py
"""

import json
import os
import subprocess
import sys
import threading
import time
import atexit
import datetime as _dt


def bj_str(fmt: str, t=None) -> str:
    """按北京时间(UTC+8)格式化，不依赖系统时区（见 2026-12-18 时区锁死事故）。"""
    return time.strftime(fmt, time.gmtime((time.time() if t is None else t) + 8 * 3600))

from PyQt5 import QtCore, QtGui, QtWidgets

import qwenwork_accounts as ACC
import qwenwork_auth as A
import qwenwork_switch as SW
import qwenwork_tasks as T

BASE = ACC.HERE          # 已处理 onefile 解包目录问题
PY = sys.executable
NO_WIN = 0x08000000
RELAY_PORT = 8470

GEO_FILE = os.path.join(BASE, "widget_geometry.json")
LOG_DIR = os.path.join(BASE, "logs")
LOG_KEEP_DAYS = 7


def app_icon():
    """窗口 / 任务栏 / 对话框统一图标：assets/qwen-signin.ico。"""
    cands = []
    mei = getattr(sys, "_MEIPASS", "")
    if mei:
        cands.append(os.path.join(mei, "assets", "qwen-signin.ico"))
    cands += [
        os.path.join(BASE, "assets", "qwen-signin.ico"),
        os.path.join(os.path.dirname(BASE), "assets", "qwen-signin.ico"),
    ]
    for p in cands:
        try:
            if os.path.isfile(p):
                ico = QtGui.QIcon(p)
                if not ico.isNull():
                    return ico
        except Exception:
            pass
    return QtGui.QIcon()

# ---------------------------------------------------------------------------
# 崩溃日志
#
# 打包用的是 `--windowed`，这种模式下没有控制台：
#   * sys.stdout / sys.stderr 是 None，任何 print / traceback.print_exc 都会
#     再抛一次 AttributeError（计划任务 --auto 每跑完一个号就闪退就是这么来的）
#   * PyQt5 的槽函数里抛未捕获异常，默认会调 qFatal() 直接 abort 进程，
#     Python 层连一行 traceback 都不会留下
# 所以这里统一兜住：stdout/stderr 重定向、excepthook、线程钩子、
# faulthandler（C 层崩溃）、Qt 消息处理器，全部落到 logs/ 里。
_CRASH_LOCK = threading.Lock()
_CRASH_DIR = ""
_fatal_fh = None          # faulthandler 用的句柄，必须保活


def _crash_dir() -> str:
    """崩溃日志目录：优先 exe/源码旁的 logs，失败退回 %TEMP%。"""
    global _CRASH_DIR
    if _CRASH_DIR:
        return _CRASH_DIR
    try:
        d = os.path.join(BASE, "logs")
        os.makedirs(d, exist_ok=True)
        _CRASH_DIR = d
    except Exception:
        _CRASH_DIR = os.environ.get("TEMP") or "."
    return _CRASH_DIR


def _crash_write(tag: str, text: str):
    """写一条崩溃/轨迹日志，多线程安全，自己绝不抛异常。"""
    try:
        day = bj_str("%Y-%m-%d")
        p = os.path.join(_crash_dir(), "crash-%s.log" % day)
        with _CRASH_LOCK:
            with open(p, "a", encoding="utf-8") as f:
                f.write("%s [%s] %s\n" % (bj_str("%H:%M:%S"), tag, text))
                f.flush()
    except Exception:
        pass


def _install_crash_guard():
    """装齐崩溃日志钩子。必须在 QApplication 创建前调用。"""
    import faulthandler
    import traceback

    d = _crash_dir()

    # 1) windowed 模式没有 stdout/stderr：先补上，否则任何 print 都是二次崩溃
    try:
        if getattr(sys, "stdout", None) is None or getattr(sys, "stderr", None) is None:
            console = open(
                os.path.join(d, "console-%s.log" % bj_str("%Y-%m-%d")),
                "a", encoding="utf-8", buffering=1)
            if getattr(sys, "stdout", None) is None:
                sys.stdout = console
            if getattr(sys, "stderr", None) is None:
                sys.stderr = console
    except Exception:
        pass

    # 2) C 层崩溃（段错误 / abort / Qt 自己挂掉）也能留下调用栈
    try:
        global _fatal_fh
        _fatal_fh = open(
            os.path.join(d, "fatal-%s.log" % bj_str("%Y-%m-%d")),
            "a", encoding="utf-8")
        faulthandler.enable(file=_fatal_fh, all_threads=True)
    except Exception:
        pass

    # 3) 主线程未捕获异常。装了自己的 excepthook 后，PyQt5 就不会再 qFatal abort
    def _hook(etype, value, tb):
        try:
            txt = "".join(traceback.format_exception(etype, value, tb)).rstrip()
        except Exception:
            txt = "%s: %s" % (etype, value)
        _crash_write("PY-EXC", txt)
        try:
            if sys.__stderr__ is not None:
                sys.__stderr__.write(txt + "\n")
        except Exception:
            pass

    sys.excepthook = _hook

    # 4) 后台线程（QThreadPool / threading.Thread）里的未捕获异常
    def _thook(args):
        if args.exc_type is SystemExit:
            return
        try:
            txt = "".join(traceback.format_exception(
                args.exc_type, args.exc_value, args.exc_traceback)).rstrip()
        except Exception:
            txt = "%s: %s" % (args.exc_type, args.exc_value)
        _crash_write("THREAD-EXC[%s]" % getattr(args.thread, "name", "?"), txt)

    try:
        threading.excepthook = _thook
    except Exception:
        pass

    # 5) Qt 自己的警告/致命消息（不经过 Python，必须单独接）
    try:
        from PyQt5 import QtCore as _QC

        def _qt_handler(mode, ctx, msg):
            # 0=Debug 1=Warning 2=Critical 3=Fatal 4=Info，只跳过 Debug
            try:
                lvl = int(getattr(mode, "value", mode))
            except Exception:
                lvl = 1
            if lvl == 0:
                return
            _crash_write("QT[%s]" % lvl, msg)

        _QC.qInstallMessageHandler(_qt_handler)
    except Exception:
        pass

    # 6) 会话开始标记。没有对应的 SESSION-END 就说明进程是异常死亡的
    _crash_write("SESSION-START", "pid=%d frozen=%s cwd=%s argv=%s" % (
        os.getpid(), bool(getattr(sys, "frozen", False)),
        os.getcwd(), sys.argv))
    return d


def log_line(msg: str):
    """按天写一条运行日志（任务结果），保留 7 天。"""
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        day = bj_str("%Y-%m-%d")
        with open(os.path.join(LOG_DIR, "widget-%s.log" % day), "a",
                  encoding="utf-8") as f:
            f.write("%s %s\n" % (bj_str("%H:%M:%S"), msg))
        # 清掉过期日志
        cutoff = time.time() - LOG_KEEP_DAYS * 86400
        for n in os.listdir(LOG_DIR):
            p = os.path.join(LOG_DIR, n)
            try:
                if n.startswith(("widget-", "crash-", "console-", "fatal-")) \
                        and os.path.getmtime(p) < cutoff:
                    os.remove(p)
            except OSError:
                pass
    except Exception:
        pass

QSS = """
/* ---------- 基底 ---------- */
QWidget { font-family: '%s'; font-size: 10pt; color: #161B22; }
#root {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #F7F9FC, stop:0.55 #EFF3F8,
                stop:1 #EBF0F7);
}
#header { background: transparent; }

/* ---------- 标题区：字号收回一点，靠字重和字距拉开层级 ---------- */
#title {
    font-size: 14pt; font-weight: 700; color: #161B22;
    letter-spacing: 0.3px;
    border-left: 3px solid #2F6FED;   /* 品牌强调竖条：默认态即可见 */
    padding-left: 9px;
}
#subtitle { color: #8892A0; font-size: 9pt; }

/* ---------- 卡片：白面 + 1px 描边 + 极浅纵向渐变，hover 提描边 ---------- */
#card {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #FFFFFF, stop:1 #FAFBFD);
    border: 1px solid #D3DBE6;
    border-radius: 11px;
    padding: 10px 12px;
}
#card:hover { border-color: #C3D6FA; background: #F3F7FD; }
#name { font-weight: 700; font-size: 10.5pt; color: #161B22;
        letter-spacing: 0.2px; background: transparent; border: none; }
#detail { color: #4A5460; font-size: 9pt;
          background: transparent; border: none; }

/* ---------- 状态胶囊：整张挂件的视觉重点，一眼分清签没签 ---------- */
#tag_ok  { color: #12A150; background: #E6F6EC; border: 1px solid #BCE3CC; border-radius: 999px; padding: 2px 9px; font-size: 8.5pt; font-weight: 600; }
#tag_no  { color: #D9860B; background: #FCF2DE; border: 1px solid #F2DCAB; border-radius: 999px; padding: 2px 9px; font-size: 8.5pt; font-weight: 600; }
#tag_err { color: #D6455D; background: #FCEBEE; border: 1px solid #F5C8D0; border-radius: 999px; padding: 2px 9px; font-size: 8.5pt; font-weight: 600; }
#tag_cur { color: #FFFFFF; background: #2F6FED; border: 1px solid #2F6FED; border-radius: 999px; padding: 2px 9px; font-size: 8.5pt; font-weight: 600; }

/* ---------- 次级按钮（刷新 / ··· / ≫） ---------- */
QPushButton {
    background: #FFFFFF; border: 1px solid #D3DBE6;
    border-radius: 8px;
    padding: 6px 13px; color: #4A5460; font-size: 9.5pt;
}
QPushButton:hover { background: #E9F0FE; border-color: #C3D6FA;
                    color: #2F6FED; }
QPushButton:pressed { background: #D8E5FD; }
QPushButton:disabled { color: #AAB3BF; background: #F4F6F9;
                       border-color: #EAEEF3; }

/* 主操作：唯一的实心强调块，配 1px 深描边做「厚度」 */
QPushButton#primary {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #2F6FED, stop:1 #1B57CF);
    color: #ffffff; border: 1px solid #154AB4;
    border-radius: 8px;
    padding: 6px 15px; font-weight: 700; font-size: 9.5pt;
}
QPushButton#primary:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #3F7CF5, stop:1 #1B57CF);
    border-color: #154AB4; color: #ffffff; }
QPushButton#primary:pressed { background: #154AB4; border-color: #154AB4; }
QPushButton#primary:disabled { background: #DCE3EC; color: #98A2AE; border-color: #D3DBE4; }

/* 完成态：不再是一坨灰，改成绿色描边胶囊，读作「今天齐了」 */
QPushButton#done {
    background: #E6F6EC; color: #12A150;
    border: 1px solid #BCE3CC; border-radius: 8px;
    padding: 6px 15px; font-weight: 600; font-size: 9.5pt; }
QPushButton#done:hover { background: #DAF0E3; border-color: #12A150; color: #12A150; }
QPushButton#done:disabled { background: #E6F6EC; color: #12A150;
                            border-color: #BCE3CC; }

/* 卡片内的小动作：软蓝胶囊 */
QPushButton#switch {
    background: #E9F0FE; color: #2F6FED; border: 1px solid transparent;
    border-radius: 999px; padding: 2px 10px; font-size: 8.5pt;
    font-weight: 600; }
QPushButton#switch:hover { background: #D8E5FD; border-color: #C3D6FA;
                           color: #1B57CF; }
QPushButton#switch:pressed { background: #D8E5FD; }
QPushButton#switch:disabled { color: #AAB3BF; background: #F4F6F9;
                              border-color: #E3E9F1; }

/* ---------- 工具按钮（置顶）：做成描边胶囊，选中态填主色 ---------- */
QToolButton {
    background: #FFFFFF; border: 1px solid #D3DBE6;
    border-radius: 999px; padding: 4px 11px;
    color: #4A5460; font-size: 9pt; }
QToolButton:hover { background: #E9F0FE; border-color: #C3D6FA;
                    color: #2F6FED; }
QToolButton:pressed { background: #D8E5FD; }
QToolButton#top { padding: 3px 11px; font-size: 9pt; color: #4A5460; }
QToolButton#top:checked { background: #2F6FED; color: #ffffff;
                          border-color: #1B57CF; font-weight: 600; }
QToolButton#top:checked:hover { background: #1B57CF; }

/* ---------- 勾选框 ---------- */
QCheckBox { font-size: 9pt; color: #4A5460; spacing: 6px; }
QCheckBox::indicator {
    width: 14px; height: 14px; border-radius: 4px;
    border: 1px solid #D3DBE6; background: #FFFFFF;
}
QCheckBox::indicator:hover { border-color: #2F6FED; background: #E9F0FE; }
QCheckBox::indicator:checked {
    border-color: #2F6FED; background: #2F6FED;
}
QCheckBox::indicator:checked:hover { background: #1B57CF; }
QCheckBox::indicator:disabled { border-color: #E3E9F1; background: #F4F6F9; }
QCheckBox:disabled { color: #AAB3BF; }

/* ---------- 滚动区 / 滚动条：8px 细条，滑过才变深 ---------- */
QScrollArea { border: none; background: transparent; }
/* 滚动区内容容器：若在容器上单独写裸的 transparent 背景规则，
   它会被 Qt 当作通配规则应用到所有后代，盖掉状态胶囊的实心底。
   统一在这里声明，容器只挂 objectName。 */
#holder { background: transparent; }
QScrollBar:vertical { width: 9px; background: transparent; margin: 3px 2px 3px 1px; }
QScrollBar::handle:vertical { background: #CFD8E4; border-radius: 3px; min-height: 26px; }
QScrollBar::handle:vertical:hover { background: #C3D6FA; }
QScrollBar:horizontal { height: 9px; background: transparent; margin: 1px 3px 1px 2px; }
QScrollBar::handle:horizontal { background: #CFD8E4; border-radius: 3px; min-width: 26px; }
QScrollBar::handle:horizontal:hover { background: #C3D6FA; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

/* ---------- 菜单：更宽的留白 + 圆角胶囊选中 ---------- */
QMenu {
    background: #FFFFFF; border: 1px solid #E3E9F1;
    border-radius: 10px; padding: 6px;
}
QMenu::item { padding: 7px 22px 7px 14px; border-radius: 6px; color: #4A5460;
              font-size: 9.5pt; }
QMenu::item:selected { background: #E9F0FE; color: #2F6FED; }
QMenu::item:disabled { color: #AAB3BF; }
QMenu::separator { height: 1px; background: #E3E9F1; margin: 5px 8px; }

/* ---------- 文本框 / 提示 ---------- */
QTextBrowser, QPlainTextEdit, QPlainText, QTextEdit {
    background: #FFFFFF; border: 1px solid #E3E9F1;
    border-radius: 11px; font-size: 9pt; color: #4A5460;
    padding: 6px; }
QLineEdit {
    background: #FFFFFF; border: 1px solid #D3DBE6;
    border-radius: 8px; padding: 5px 9px; color: #161B22;
    selection-background-color: #D8E5FD; selection-color: #161B22; }
QLineEdit:focus { border-color: #2F6FED; background: #FFFFFF; }
QToolTip {
    background: #2B333D; color: #F2F5F8; border: none;
    padding: 5px 8px; border-radius: 6px; font-size: 8.5pt; }
"""

FONT = "Microsoft YaHei UI"


def _load_models():
    """模型清单统一从 qwenwork_relay.MODELS 读，避免两处不同步。"""
    try:
        import qwenwork_relay as R
        return [(m["id"], m["name"]) for m in R.MODELS]
    except Exception:
        return [("deepseek-flash", "DeepSeek-Flash")]


# 破甲自检 / 配置模型 用的模型清单
MODELS = _load_models()


def _num(v):
    """把 100 / 100.0 统一显示成 100。"""
    try:
        f = float(v)
        return ("%d" % f) if f == int(f) else ("%.1f" % f)
    except (TypeError, ValueError):
        return str(v)


# ---------------------------------------------------------------------------
# 客户端 / 配置位置探测（与 WorkBuddy 的客户端探测同款）
# ---------------------------------------------------------------------------
PATHS_JSON = os.path.join(BASE, "client_paths.json")


def load_overrides() -> dict:
    try:
        with open(PATHS_JSON, encoding="utf-8") as f:
            doc = json.load(f) or {}
        return doc if isinstance(doc, dict) else {}
    except (OSError, ValueError):
        return {}


def save_override(key, value):
    doc = load_overrides()
    doc[key] = value
    try:
        with open(PATHS_JSON, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


def probe_qwenwork() -> list:
    """扫千问办公安装位置。"""
    out = []
    ov = load_overrides().get("qwenwork")
    if ov and os.path.isdir(ov):
        out.append("[指定] " + ov)
    cands = [r"D:\QwenWorkCN", os.path.join(os.environ.get("LOCALAPPDATA", ""),
                                            "Programs", "QwenWorkCN"),
             os.path.join(os.environ.get("ProgramFiles", ""), "QwenWorkCN")]
    for d in cands:
        if not d or not os.path.isdir(d):
            continue
        launcher = os.path.join(d, "Launcher.exe")
        if os.path.isfile(launcher):
            out.append("%s  (Launcher.exe)" % d)
        else:
            out.append(d)
        # 版本目录里的主程序
        try:
          for sub in sorted(os.listdir(d)):
                p = os.path.join(d, sub, "QwenWorkCN.exe")
                if os.path.isfile(p):
                    out.append("  └ %s" % p)
        except OSError:
            pass
    data = A.data_dir()
    if os.path.isdir(data):
        out.append("数据目录: %s" % data)
        av = os.path.join(data, "auth-v2.dat")
        out.append("凭据文件: %s  %s" % (av, "✓" if os.path.isfile(av) else "✗"))
    return out


def probe_cherry() -> list:
    """扫 Cherry Studio 的模型库（挂件现在的落点）。"""
    out = []
    # IO 只在 ModelConfigDialog.__init__ 里当过局部变量，全局没有。
    # 这里现取（函数内导入，避免模块级挑杀）——原来直接用 IO 会 NameError。
    try:
        import install_opencode as _IO
        _cherry_dir = _IO.cherry_dir()
    except Exception as exc:
        return ["Cherry 目录读取失败：%r" % (exc,)]
    db = os.path.join(_cherry_dir, "cherrystudio.sqlite")
    if not os.path.isfile(db):
        return out
    try:
        import sqlite3
        con = sqlite3.connect("file:%s?mode=ro" % db.replace("\\", "/"),
                              uri=True, timeout=5)
        try:
            provs = [r[0] for r in con.execute(
                "select provider_id from user_provider where provider_id like 'qw%' "
                "or provider_id = 'qwen_pool'")]
            ph = ",".join("?" * len(provs)) or "''"
            models = con.execute(
                "select count(*) from user_model where provider_id in (%s)"
                % ph, provs).fetchone()[0]
        finally:
            con.close()
        out.append("%s  (%d 个 provider / %d 个模型)" % (db, len(provs), models))
    except Exception as exc:
        out.append("%s（读取失败：%r）" % (db, exc))
    return out


def probe_paths():
    return probe_qwenwork(), probe_cherry()


# ---------------------------------------------------------------------------
# 子进程统一入口（强制 UTF-8，避免中文乱码）
# ---------------------------------------------------------------------------
def _py_env():
    e = dict(os.environ)
    e["PYTHONIOENCODING"] = "utf-8"
    e["PYTHONUTF8"] = "1"
    return e


def run_py(args, timeout=120):
    """用中转那个 Python 跑脚本，返回 (stdout, stderr)。"""
    exe = RELAY_PY if os.path.isfile(RELAY_PY) else PY
    r = subprocess.run([exe] + list(args), cwd=BASE, capture_output=True,
                       encoding="utf-8", errors="replace",
                       env=_py_env(), creationflags=NO_WIN, timeout=timeout)
    return r.stdout or "", r.stderr or ""


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# 中转：与挂件同生共死
#   1. 挂件启动时拉起中转，并把它放进 Windows Job（挂件一死它跟着死）
#   2. 中转每 2 秒检查父进程 PID，父进程没了就自己退（兜底）
# ---------------------------------------------------------------------------
_RELAY_PROC = {"p": None}


def relay_alive(timeout=1.5) -> bool:
    """探活：优先用极轻的 /live（不查余额、不联网）。

    旧版中转没有 /live，会回 404，此时退回 /healthz 保持兼容。
    """
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for path in ("/live", "/healthz"):
        try:
            url = "http://127.0.0.1:%d%s" % (RELAY_PORT, path)
            with opener.open(url, timeout=timeout) as r:
                if r.status == 200:
                    return True
                if r.status == 404:      # 没有这个路由，换下一个
                    continue
                return False
        except Exception:
            continue
    return False


# 中转脚本所在目录（exe 打包后 sys.executable 是 exe 本身，
# 但 relay 必须用 workbuddy 自带的 python 跑，不能用 exe）
RELAY_PY = r"D:\wb-runtime\cur\resources\vendor\python\python.exe"

# 让子进程随本进程一起被系统回收（Windows Job Object）
_JOB_HANDLE = {"h": None}


def _bind_to_job(pid: int):
    """把子进程放进一个 kill-on-close 的 Job，本进程消失时它也被终止。"""
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [("ReadOperationCount", ctypes.c_ulonglong),
                        ("WriteOperationCount", ctypes.c_ulonglong),
                        ("OtherOperationCount", ctypes.c_ulonglong),
                        ("ReadTransferCount", ctypes.c_ulonglong),
                        ("WriteTransferCount", ctypes.c_ulonglong),
                        ("OtherTransferCount", ctypes.c_ulonglong)]

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong),
                        ("PerJobUserTimeLimit", ctypes.c_longlong),
                        ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.POINTER(ctypes.c_ulong)),
                        ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class EXT(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", BASIC),
                        ("IoInfo", IO_COUNTERS),
                        ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        job = _JOB_HANDLE.get("h")
        if not job:
            job = k32.CreateJobObjectW(None, None)
            if not job:
                return
            info = EXT()
            info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            k32.SetInformationJobObject(job, 9, ctypes.byref(info),
                                        ctypes.sizeof(info))
            _JOB_HANDLE["h"] = job
        PROCESS_SET_QUOTA = 0x0100
        PROCESS_TERMINATE = 0x0001
        h = k32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
        if h:
            k32.AssignProcessToJobObject(job, h)
            k32.CloseHandle(h)
    except Exception:
        pass


def start_relay():
    script = os.path.join(BASE, "qwenwork_relay.py")
    if not os.path.isfile(script):
        raise RuntimeError("找不到 qwenwork_relay.py：%s" % script)
    if relay_alive(0.6):
        # 已在跑（可能是上次残留），先接管为「自己的」
        return
    exe = RELAY_PY if os.path.isfile(RELAY_PY) else PY
    # 用 CREATE_NO_WINDOW：不弹黑窗、不会触发 WinError 5。
    # 2026-12-14：中转不再绑定挂件生命周期。
    # 以前靠「父进程看门狗 + Job Object(kill-on-close)」让两者同生共死，
    # 结果挂件每重启/升级一次，中转就跟着死一次，正在对话的客户端直接断。
    # 现在中转独立存活，挂件重启时它照旧服务（只看 /live 决定要不要重新拉起）。
    p = subprocess.Popen(
        [exe, script, "--port", str(RELAY_PORT)],
        cwd=BASE, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        env=_py_env(), creationflags=0x08000000)
    _RELAY_PROC["p"] = p


def stop_relay():
    p = _RELAY_PROC.get("p")
    if p is not None and p.poll() is None:
        try:
            p.terminate()
            p.wait(timeout=5)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
        _RELAY_PROC["p"] = None
        return
    # 兜底：按命令行找（手动启动的那种）
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | "
             "Where-Object { $_.CommandLine -match 'qwenwork_relay' } | "
             "ForEach-Object { $_.ProcessId }"],
            capture_output=True, text=True, timeout=15,
            creationflags=NO_WIN)
        for line in (out.stdout or "").splitlines():
            line = line.strip()
            if line.isdigit():
                subprocess.run(["taskkill", "/PID", line, "/F"],
                               capture_output=True, creationflags=NO_WIN)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 启动清场：旧挂件实例 / 旧中转一律强制结束
#
# 单文件 exe 会有「引导进程 + 应用进程」两个同名进程。这里先用进程树的
# 祖先关系把「自己这一对」排除，再把其它同名进程 taskkill /T /F 掉；
# 残留的 qwenwork_relay 中转也一起结束，交给新实例重新拉起。
# ---------------------------------------------------------------------------
def kill_stale_instances() -> list:
    """结束旧的挂件实例和中转，返回被结束的 PID 列表。"""
    if os.name != "nt":
        return []
    killed = []

    # 1) 旧挂件（同 exe 名，或源码方式跑 qwen_work_widget.py）
    ps = r"""
$me = %d
$all = @{}
Get-CimInstance Win32_Process | ForEach-Object { $all[[int]$_.ProcessId] = $_ }
$anc = @{}
$p = $me
while ($p -gt 0 -and $all.ContainsKey($p)) {
  $anc[$p] = $true
  $p = [int]$all[$p].ParentProcessId
}
Get-CimInstance Win32_Process | Where-Object {
  -not $anc.ContainsKey([int]$_.ProcessId) -and (
    $_.Name -eq '千问办公签到.exe' -or
    (($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and
     $_.CommandLine -match 'qwen_work_widget\.py')
  )
} | ForEach-Object { $_.ProcessId }
""" % os.getpid()
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                             capture_output=True, text=True, timeout=25,
                             creationflags=NO_WIN)
        pids = [x.strip() for x in (out.stdout or "").splitlines()
                if x.strip().isdigit()]
    except Exception:
        pids = []
    for pid in pids:
        try:
            subprocess.run(["taskkill", "/PID", pid, "/T", "/F"],
                           capture_output=True, timeout=15,
                           creationflags=NO_WIN)
            killed.append(pid)
        except Exception:
            pass

    # 2) 残留中转（旧实例留下的 / 手动启动的）
    #
    # 2026-12-14 用户反馈：「重启挂件以后就直接断开，为何不尝试重连」。
    # 根因就在这里：旧版不区分情形，一律先 taskkill 掉中转，等新实例
    # 再重新拉起 —— 中间有好几秒空窗口，正在对话的客户端直接报错。
    # 现在：**只要中转还活着（/live 能回），就饶过它，交给新挂件接管**。
    # 新挂件的 start_relay() 本来就认「已在跑 → 接管」，不需要重启。
    # 只有真的挂了/端口不通的残留才清掉，避免带着旧代码一直跑。
    if _relay_healthy():
        # 健康的中转不杀；记一笔便于排查
        try:
            print("[relay] 中转在线，保留不重启（避免断流）")
        except Exception:
            pass
    else:
        ps2 = ("Get-CimInstance Win32_Process | Where-Object { "
               "($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and "
               "$_.CommandLine -match 'qwenwork_relay'} | "
               "ForEach-Object { $_.ProcessId }")
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps2],
                                 capture_output=True, text=True, timeout=25,
                                 creationflags=NO_WIN)
            for ln in (out.stdout or "").splitlines():
                ln = ln.strip()
                if ln.isdigit() and ln not in killed:
                    subprocess.run(["taskkill", "/PID", ln, "/T", "/F"],
                                   capture_output=True, timeout=15,
                                   creationflags=NO_WIN)
                    killed.append(ln)
        except Exception:
            pass

    if killed:
        time.sleep(1.0)   # 等旧进程的句柄释放，再让新实例启动中转
    return killed


def _relay_healthy() -> bool:
    """中转还活着吗？只用极轻的 /live，不联网，不会误判。"""
    return relay_alive(0.8)


def fetch_one(name: str) -> dict:
    """后台线程里跑：查一个账号的余额。

    千问只有任务中心，没有签到（签到网关不认脚本的凭据，必然 401），
    所以这里不再查任何签到状态。
    """
    entry = ACC.find_account(name)
    if not entry:
        return {"ok": False, "error": "账号不存在"}
    out = {"ok": False, "balance": None, "error": ""}
    try:
        ident = ACC.load_account_identity(entry)
        bal = A.query_balance(ident)
        out["balance"] = bal
        out["ok"] = bool(bal.get("ok"))
        if not bal.get("ok"):
            out["error"] = str(bal.get("error") or bal.get("status") or "查询失败")
    except Exception as e:
        out["error"] = "%s: %s" % (type(e).__name__, e)
    return out


def do_tasks_all(sig, entries):
    """后台线程里跑：逐号把任务中心今日任务做完（纯 HTTP，不用切客户端）。"""
    try:
        for e in entries:
            name = e.get("name")
            try:
                ident = ACC.load_account_identity(e)
                res = T.run_tasks(ident)
            except Exception as ex:
                res = {"ok": False, "error": "%s: %s" % (type(ex).__name__, ex)}
            sig.done.emit(name, res)
    finally:
        sig.finished.emit()


def headless_run(do_sign: bool = False, out_path: str = "") -> int:
    """无界面跑一轮：只做任务中心（纯 HTTP，不切客户端、不动界面）。

    千问没有签到，只有任务中心。
        千问办公签到.exe --auto     做任务中心
        千问办公签到.exe --signin   保留兼容，实际也是做任务中心
    """
    entries = ACC.list_accounts_light()
    if not entries:
        print("没有绑定账号")
        return 2

    # 记住当前登录的账号，签完切回去
    restore_to = ""
    try:
        st = SW.current_state()
        if st.get("client_running"):
            for e in entries:
                if e.get("uid") == st.get("uid"):
                    restore_to = e.get("name") or ""
                    break
    except Exception:
        pass

    failed = 0
    lines = []
    for e in entries:
        name = e.get("name")
        parts = []
        try:
            ident = ACC.load_account_identity(e)
            r = T.run_tasks(ident)
            n = len(r.get("done") or [])
            if n:
                parts.append("任务 +%d" % (n * 30))
            elif r.get("skipped"):
                parts.append(r["skipped"])
            elif r.get("error"):
                parts.append("任务失败 %s" % r["error"])
                failed += 1
            else:
                parts.append("任务无可做")
        except Exception as ex:
            parts.append("任务失败 %s: %s" % (type(ex).__name__, ex))
            failed += 1

        msg = "%s | %s" % (name, "，".join(parts))
        print(msg)
        lines.append(msg)
        log_line(msg)

    if restore_to:
        try:
            SW.switch(restore_to)
        except Exception:
            pass
    if out_path:
        try:
            with open(out_path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
        except Exception:
            pass
    return 0 if not failed else 1


# ---------------------------------------------------------------------------
class Signals(QtCore.QObject):
    done = QtCore.pyqtSignal(str, object)
    finished = QtCore.pyqtSignal()
    cleared = QtCore.pyqtSignal(object)


class Task(QtCore.QRunnable):
    def __init__(self, name, sig):
        super().__init__()
        self.name, self.sig = name, sig

    def run(self):
        self.sig.done.emit(self.name, fetch_one(self.name))


class SwitchTask(QtCore.QRunnable):
    """后台线程里跑：把客户端切到目标账号（会退出并重启客户端）。"""

    def __init__(self, name, sig):
        super().__init__()
        self.name, self.sig = name, sig

    def run(self):
        try:
            res = SW.switch(self.name)
        except Exception as e:
            res = {"ok": False, "report": "%s: %s" % (type(e).__name__, e)}
        self.sig.done.emit(self.name, res)


class SyncCredTask(QtCore.QRunnable):
    """启动自动刷新凭证：有已登录账号才同步，无账号/停登录页不刷。"""

    def __init__(self, sig=None):
        super().__init__()
        self.sig = sig

    def run(self):
        res = {}
        try:
            st = SW.current_state()
            if st.get("uid") and not st.get("needs_relogin"):
                res = ACC.sync_current() or {}
        except Exception:
            res = {}
        if self.sig is not None:
            self.sig.done.emit("sync_cred", res)


def _fmt_ctx(n):
    """960000 → 960K（和 Trae 配置面板的写法一致）。"""
    try:
        return "%dK" % round(int(n) / 1000)
    except (TypeError, ValueError):
        return str(n)


def _live_models(IO_MODELS):
    """把硬编码 MODELS 与客户端检测到的真实配置合并。

    返回 [(mid, name, ctx, out, cost, source)]，source='client'/'fallback'。
    检测不到（客户端未装/日志缺失）时全部回退常量表，行为同以前。
    """
    live = {}
    try:
        import qwenwork_modelinfo as MI
        live = MI.read() or {}
    except Exception:
        live = {}
    rows = []
    for mid, name, rctx, rout, cost in IO_MODELS:
        li = live.get(mid) or {}
        if li and (li.get("ctx") or li.get("name")):
            nm = str(li.get("name") or name)
            cx = int(li.get("ctx") or rctx)
            cs = cost
            rate = li.get("rate")
            if li.get("free"):
                cs = "免费"
            elif rate is not None:
                try:
                    rf = float(rate)
                    cs = ("%.2gx" % rf) if rf > 0 else "免费"
                except Exception:
                    cs = cost
            rows.append((mid, nm, cx, int(rout), cs, "client"))
        else:
            rows.append((mid, name, int(rctx), int(rout), cost, "fallback"))
    return rows


class ModelConfigDialog(QtWidgets.QDialog):
    """配置模型 · 千问办公：勾选要暴露给 Cherry Studio 的模型。"""

    COLS = ["模型", "ID", "消耗", "上下文", "输出"]

    def __init__(self, parent, accounts):
        super().__init__(parent)
        import install_opencode as IO
        self.IO = IO
        self.accounts = accounts or []
        self.setWindowTitle("配置模型 · 千问办公")
        self.resize(880, 640)
        lay = QtWidgets.QVBoxLayout(self)

        # 两个标签页：按账号配置 / 轮询模型
        self.tabs = QtWidgets.QTabWidget()
        tab_acc = QtWidgets.QWidget()
        self.tab_pool = QtWidgets.QWidget()
        self.tabs.addTab(tab_acc, "按账号配置")
        self.tabs.addTab(self.tab_pool, "轮询模型")
        lay.addWidget(self.tabs, 1)

        # 原「按账号配置」的内容放进 tab_acc
        page = QtWidgets.QVBoxLayout(tab_acc)

        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("账号"))
        self.cb_acc = QtWidgets.QComboBox()
        self.cb_acc.setMinimumWidth(220)
        for a in self.accounts:
            self.cb_acc.addItem(a.get("name") or a.get("alias") or "",
                                a.get("alias") or a.get("name"))
        if not self.accounts:
            self.cb_acc.addItem("（未绑定账号）", "")
        top.addWidget(self.cb_acc)
        top.addStretch(1)
        top.addWidget(QtWidgets.QLabel("上下文"))
        self.sp_ctx = QtWidgets.QSpinBox()
        self.sp_ctx.setRange(0, 2000000)
        self.sp_ctx.setSingleStep(10000)
        self.sp_ctx.setValue(0)
        self.sp_ctx.setSpecialValueText("按真实值")
        self.sp_ctx.setSuffix(" tokens")
        self.sp_ctx.setMinimumWidth(150)
        top.addWidget(self.sp_ctx)
        page.addLayout(top)

        # 先把数据算出来（下面 tip 和表格都要用）
        self._rows = _live_models(self.IO.MODELS)
        self._live_n = sum(1 for r in self._rows if r[5] == "client")

        tip = QtWidgets.QLabel(
            "勾选要暴露给 Cherry Studio 的模型，选几个就写几个。每个账号写一个独立 "
            "provider（qw_<账号>），点「保存并同步」后才写入 Cherry。"
            + ("\n✔ 已检测到千问客户端真实模型配置（%d/%d 个模型对齐客户端，上下文取默认档）"
               % (self._live_n, len(self._rows)) if self._live_n
               else "\n⚠ 未检测到客户端模型配置，显示的是内置清单（打开一次千问客户端后重试）"))
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#4a5058;")
        page.addWidget(tip)

        self.table = QtWidgets.QTableWidget(len(self._rows), len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        for i in range(1, len(self.COLS)):
            hh.setSectionResizeMode(i, QtWidgets.QHeaderView.Fixed)
        for i, w in ((1, 190), (2, 70), (3, 90), (4, 80)):
            self.table.setColumnWidth(i, w)
        for r, (mid, name, rctx, rout, cost, _src) in enumerate(self._rows):
            cell = QtWidgets.QTableWidgetItem(name)
            cell.setFlags(QtCore.Qt.ItemIsUserCheckable | QtCore.Qt.ItemIsEnabled)
            cell.setCheckState(QtCore.Qt.Checked)
            self.table.setItem(r, 0, cell)
            self.table.setItem(r, 1, QtWidgets.QTableWidgetItem(mid))
            cst = QtWidgets.QTableWidgetItem(cost or "—")
            if cost in ("免费", "极低"):
                cst.setForeground(QtGui.QBrush(QtGui.QColor("#16a34a")))
            self.table.setItem(r, 2, cst)
            self.table.setItem(r, 3, QtWidgets.QTableWidgetItem(_fmt_ctx(rctx)))
            self.table.setItem(r, 4, QtWidgets.QTableWidgetItem(_fmt_ctx(rout)))
        page.addWidget(self.table, 1)

        row = QtWidgets.QHBoxLayout()
        b_open = QtWidgets.QPushButton("打开配置位置")
        b_default = QtWidgets.QPushButton("恢复默认全部")
        b_all = QtWidgets.QPushButton("全选")
        b_none = QtWidgets.QPushButton("全不选")
        b_cancel = QtWidgets.QPushButton("取消")
        b_save = QtWidgets.QPushButton("保存并同步")
        b_save.setDefault(True)
        for b in (b_open, b_default, b_all, b_none):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(b_cancel)
        row.addWidget(b_save)
        page.addLayout(row)

        b_open.clicked.connect(
            lambda: QtGui.QDesktopServices.openUrl(
                QtCore.QUrl.fromLocalFile(IO.cherry_dir())))
        b_default.clicked.connect(self._restore_default)
        b_all.clicked.connect(lambda: self._check_all(True))
        b_none.clicked.connect(lambda: self._check_all(False))
        b_cancel.clicked.connect(self.reject)
        b_save.clicked.connect(self._save)
        self.sp_ctx.valueChanged.connect(self._sync_ctx_column)

        self._load_current()

        # 轮询模型页
        try:
            import qwen_pool_ui as POOLUI
            names = [a.get("name") for a in self.accounts if a.get("name")]
            self.pool_panel = POOLUI.PoolPanel(self.tab_pool, names)
            pl = QtWidgets.QVBoxLayout(self.tab_pool)
            pl.setContentsMargins(0, 0, 0, 0)
            pl.addWidget(self.pool_panel)
        except Exception as _e:
            pl = QtWidgets.QVBoxLayout(self.tab_pool)
            pl.addWidget(QtWidgets.QLabel("轮询模型页载入失败：%r" % (_e,)))

    # ---- 数据 ----
    def _load_current(self):
        """从 Cherry Studio 回读本工具写过的 provider，把已启用的模型勾上。"""
        try:
            cfg = self.IO.load_cfg()
            prov = cfg.get("provider") or {}
            picked, models = None, {}
            for pid, p in prov.items():
                if not (pid.startswith(self.IO.ACCOUNT_PREFIX)
                        or pid == self.IO.DEFAULT_PROVIDER):
                    continue
                models = (p or {}).get("models") or {}
                if models:
                    picked = set(models.keys())
                    break
            if picked:
                for r in range(self.table.rowCount()):
                    mid = self.table.item(r, 1).text()
                    on = mid in picked
                    self.table.item(r, 0).setCheckState(
                        QtCore.Qt.Checked if on else QtCore.Qt.Unchecked)
        except Exception:
            pass

    def _check_all(self, on):
        st = QtCore.Qt.Checked if on else QtCore.Qt.Unchecked
        for r in range(self.table.rowCount()):
            self.table.item(r, 0).setCheckState(st)

    def _restore_default(self):
        self._check_all(True)
        self.sp_ctx.setValue(0)          # 0 = 按每个模型的真实值
        for r in range(self.table.rowCount()):
            _, _, rctx, rout, _c, _s = self._rows[r]
            self.table.item(r, 3).setText(_fmt_ctx(rctx))
            self.table.item(r, 4).setText(_fmt_ctx(rout))

    def _sync_ctx_column(self, v):
        """统一覆盖上下文；0 表示回到每个模型的真实值。"""
        for r in range(self.table.rowCount()):
            rctx = self._rows[r][2]
            self.table.item(r, 3).setText(_fmt_ctx(v or rctx))

    def _picked(self):
        return [self.table.item(r, 1).text()
                for r in range(self.table.rowCount())
                if self.table.item(r, 0).checkState() == QtCore.Qt.Checked]

    def _save(self):
        picked = self._picked()
        if not picked:
            QtWidgets.QMessageBox.warning(self, "配置模型", "至少勾选一个模型")
            return
        args = [os.path.join(BASE, "install_opencode.py"),
                "--models", ",".join(picked),
                "--ctx", str(self.sp_ctx.value()),
                "--output", "0"]
        try:
            out, err = run_py(args, timeout=90)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "配置模型", "写入失败：%s" % e)
            return
        txt = ((out or "") + (("\n" + err) if err else "")).strip()
        # 2026-12-15：自动同步已关（qwen_sync_watch 停用），
        # 所以保存时必须把轮询池也一并推给 Cherry，否则轮询模型不会出现在客户端。
        pool_msg = ""
        try:
            import install_opencode as _IO
            _n = _IO.sync_pool()
            pool_msg = "\n轮询模型已同步：%s" % (_n if _n is not None else "ok")
        except Exception as _e:
            pool_msg = "\n轮询模型同步失败：%r" % (_e,)
        txt += pool_msg
        log_line("配置模型 | %d 个模型 · 上下文 %s\n%s"
                 % (len(picked), self.sp_ctx.value(), txt))
        QtWidgets.QMessageBox.information(self, "配置模型",
                                          txt[:1200] or "已保存")
        self.accept()


class TaskRunner(QtCore.QRunnable):
    """后台线程里跑：任务中心自动做任务（不重启客户端）。"""

    def __init__(self, entries, sig):
        super().__init__()
        self.entries, self.sig = entries, sig

    def run(self):
        do_tasks_all(self.sig, self.entries)


class ClearTask(QtCore.QRunnable):
    """后台线程里跑：清除本地登录态并换设备码（会退出并重启客户端）。"""

    def __init__(self, sig):
        super().__init__()
        self.sig = sig

    def run(self):
        try:
            res = SW.clear_local_credentials()
        except Exception as e:
            res = {"ok": False, "report": "%s: %s" % (type(e).__name__, e)}
        self.sig.cleared.emit(res)


class Card(QtWidgets.QFrame):
    switch_clicked = QtCore.pyqtSignal(object)

    def __init__(self, entry, parent=None):
        super().__init__(parent)
        self.entry = entry
        self.balance = None
        self.task = None
        self.setObjectName("card")
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(11, 8, 9, 8)
        outer.setSpacing(3)

        top = QtWidgets.QHBoxLayout()
        top.setSpacing(5)

        name = entry.get("name") or "?"
        self.lb_name = QtWidgets.QLabel(name)
        self.lb_name.setObjectName("name")
        top.addWidget(self.lb_name)
        top.addStretch(1)

        self.lb_state = QtWidgets.QLabel("…")
        self.lb_state.setObjectName("tag_ok")
        top.addWidget(self.lb_state)

        self.lb_cur = QtWidgets.QLabel("当前")
        self.lb_cur.setObjectName("tag_cur")
        self.lb_cur.setFixedWidth(24)
        self.lb_cur.hide()
        top.addWidget(self.lb_cur)

        self.btn_open = QtWidgets.QPushButton("切换")
        self.btn_open.setObjectName("switch")
        self.btn_open.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_open.setFixedSize(70, 20)
        self.btn_open.clicked.connect(
            lambda _=False, n=(entry.get("name") or ""): self.switch_clicked.emit(n))
        top.addWidget(self.btn_open)

        outer.addLayout(top)

        bottom = QtWidgets.QHBoxLayout()
        # 上次查到的余额先顶上，避免启动时一片空白
        last = entry.get("balance_last")
        if isinstance(last, (int, float)):
            self.balance = float(last)
            self.lb_detail = QtWidgets.QLabel("余额 %.2f" % self.balance)
            self.lb_detail.setToolTip("上次查询：%s" % (entry.get("balance_at") or "—"))
        else:
            self.lb_detail = QtWidgets.QLabel("余额 —")
        self.lb_detail.setObjectName("detail")
        bottom.addWidget(self.lb_detail)
        outer.addLayout(bottom)

    def set_balance(self, r):
        if r.get("ok"):
            self.balance = r["balance"]
            self.lb_detail.setText(self._detail_text("余额 %.2f" % r["balance"]))
            self.lb_detail.setToolTip("")
        else:
            err = (r.get("error") or "查询失败")
            if self.balance is not None:
                # 刷新失败就保留上次的数字，只把失败原因挂到 tooltip 上
                self.lb_detail.setText(self._detail_text("余额 %.2f" % self.balance))
                self.lb_detail.setToolTip("刷新失败：%s" % str(err)[:160])
            else:
                self.lb_detail.setText(self._detail_text("余额 —"))
                self.lb_detail.setToolTip("余额查询失败：%s" % str(err)[:160])

    def _detail_text(self, head):
        """余额一行。千问只有任务中心，不拼连签/今日 +N。"""
        return head

    def set_task(self, st):
        """状态标签改成任务进度：任务 3/3（满=绿，未满=橙）。"""
        self.task = st or {}
        used = self.task.get("used") or 0
        limit = self.task.get("limit") or 0
        if limit:
            self.lb_state.setText("任务 %d/%d" % (used, limit))
            self.lb_state.setObjectName("tag_ok" if used >= limit else "tag_no")
            tip = "今日任务 %d/%d" % (used, limit)
            if self.task.get("streak"):
                tip += "，连续完成 %d 天" % self.task["streak"]
            self.lb_state.setToolTip(tip)
        else:
            self.lb_state.setText("任务 —")
            self.lb_state.setObjectName("tag_no")
            self.lb_state.setToolTip("还没跑过任务中心自检")
        self._repolish()

    def _repolish(self):
        self.lb_state.style().unpolish(self.lb_state)
        self.lb_state.style().polish(self.lb_state)

    def set_active(self, on):
        self.lb_cur.setVisible(bool(on))


# ---------------------------------------------------------------------------
class Widget(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("千问办公")
        self.setWindowIcon(app_icon())
        # 不固定尺寸：可随意放大缩小，尺寸+位置都记忆
        self.setMinimumSize(300, 420)
        self.resize(380, 620)
        self.cards = {}
        self.accounts = []
        self.sig = Signals()
        self.sig.done.connect(self.on_fetched)
        self.sig_relay = Signals()
        self.sig_relay.done.connect(self.on_relay_state)
        self.sig_switch = Signals()
        self.sig_switch.done.connect(self.on_switched)
        self.sig_switch.cleared.connect(self.on_cleared)
        self.sig_task = Signals()
        self.sig_task.done.connect(self.on_task_done)
        self.sig_task.finished.connect(self.on_tasks_finished)
        self._task_busy = False
        self._task_manual = False
        self._task_results = []
        self._switch_busy = False
        self.pool = QtCore.QThreadPool()
        self.pool.setMaxThreadCount(4)
        self._relay_on = False
        self._relay_checking = False
        self._relay_checking_at = 0.0
        self._auto_relay = True     # 挂件一起来就把中转带起来
        self._build()
        self.reload()
        self.refresh_data()

        # 先把中转拉起来（后台，不卡界面），再定期同步状态
        self._autostart_relay()

        self.t_relay = QtCore.QTimer(self)
        self.t_relay.timeout.connect(self.sync_relay_ui)
        self.t_relay.start(3000)

        self.t_data = QtCore.QTimer(self)
        self.t_data.timeout.connect(self.refresh_data)
        self.t_data.start(300000)

        # 账号表 / 轮询池一变 → 自动把 provider 重同步进 Cherry Studio
        # 2026-12-15 用户要求：只在「配置模型 → 保存」时才同步，
        # 后台看门狗不再自动推（否则会把手动改的配置冲掉）。
        # 入口改到 ModelConfigDialog._save() 里显式调 sync_all()。

        # 任务中心：启动先自检；今天没做完就补做，做满了就等明天 00:05 再查
        self.t_task = QtCore.QTimer(self)
        self.t_task.setSingleShot(True)
        self.t_task.timeout.connect(self.do_tasks)
        self.schedule_task_check(20000)
        # 客户端自己会轮换 refreshToken，启动时先把它当前账号的凭据同步回快照
        self.sig_sync = Signals()
        self.sig_sync.done.connect(self._on_auto_sync)
        self.pool.start(SyncCredTask(self.sig_sync))

        self.sync_relay_ui()
        self.sync_autostart()
        self._restore_geo()

    # ---- 窗口位置 + 尺寸记忆 ----
    def _restore_geo(self):
        try:
            with open(GEO_FILE, encoding="utf-8") as f:
                g = json.load(f)
            x, y = int(g.get("x")), int(g.get("y"))
            w = int(g.get("w") or 380)
            h = int(g.get("h") or 620)
        except Exception:
            return
        # 记忆的位置可能落在已拔掉的显示器上，先确认那块屏幕还在
        try:
            pt = QtCore.QPoint(x, y)
            geos = [s.availableGeometry()
                    for s in QtWidgets.QApplication.screens()]
            if geos and not any(g.contains(pt) for g in geos):
                return
        except Exception:
            pass
        w = max(self.minimumWidth(), min(w, 4000))
        h = max(self.minimumHeight(), min(h, 4000))
        self.resize(w, h)
        self.move(x, y)

    def _save_geo(self):
        try:
            g = self.geometry()
            with open(GEO_FILE, "w", encoding="utf-8") as f:
                json.dump({"x": g.x(), "y": g.y(),
                           "w": g.width(), "h": g.height()}, f)
        except Exception:
            pass

    # ---- UI ----
    def _build(self):
        root = QtWidgets.QWidget(self)
        root.setObjectName("root")
        lay = QtWidgets.QVBoxLayout(root)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(8)

        head = QtWidgets.QHBoxLayout()
        head.setSpacing(6)
        title = QtWidgets.QLabel("千问办公 · 任务与余额")
        title.setObjectName("title")
        head.addWidget(title)
        head.addStretch(1)

        self.btn_pin = QtWidgets.QToolButton()
        self.btn_pin.setObjectName("top")
        # 与 TRAE / Work 统一：蓝色实心「已置顶」+ 向上箭头 + 默认选中
        # （原来没 setChecked，:checked 蓝色样式不生效，显示成白底描边「置顶」）。
        self.btn_pin.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        self.btn_pin.setCheckable(True)
        self.btn_pin.setChecked(True)
        self.btn_pin.setText("已置顶")
        self.btn_pin.setIcon(QtWidgets.QApplication.style().standardIcon(
            QtWidgets.QStyle.SP_ArrowUp))
        self.btn_pin.setIconSize(QtCore.QSize(12, 12))
        self.btn_pin.setCursor(QtCore.Qt.PointingHandCursor)
        self.btn_pin.toggled.connect(self.toggle_pin)
        self.btn_pin.toggled.connect(
            lambda on: self.btn_pin.setText("已置顶" if on else "置顶"))
        head.addWidget(self.btn_pin)
        lay.addLayout(head)

        self.lb_sub = QtWidgets.QLabel("正在加载账号…")
        self.lb_sub.setObjectName("subtitle")
        lay.addWidget(self.lb_sub)

        # 中转状态单独一行（绿=运行中 / 红=未启动）
        self.lb_relay = QtWidgets.QLabel("○ 中转检查中…")
        self.lb_relay.setStyleSheet("color:#8a9099;font-size:9pt;")
        lay.addWidget(self.lb_relay)

        self.area = QtWidgets.QScrollArea()
        self.area.setWidgetResizable(True)
        holder = QtWidgets.QWidget()
        holder.setObjectName("holder")
        self.cards_lay = QtWidgets.QVBoxLayout(holder)
        self.cards_lay.setContentsMargins(0, 0, 2, 0)
        self.cards_lay.setSpacing(7)
        self.cards_lay.addStretch(1)
        self.area.setWidget(holder)
        lay.addWidget(self.area, 1)

        foot = QtWidgets.QHBoxLayout()
        foot.setSpacing(6)
        # 与 TRAE 统一：白底描边+图标+文字“刷新”（主色实心留给主操作）。
        # 原来误设了 objectName("primary") → 变成蓝色实心，与另两列不一致。
        self.btn_refresh = QtWidgets.QPushButton("刷新")
        self.btn_refresh.setIcon(QtWidgets.QApplication.style().standardIcon(
            QtWidgets.QStyle.SP_BrowserReload))
        self.btn_tasks = QtWidgets.QPushButton("✓ 做任务")
        self.btn_tasks.setObjectName("done")
        self.chk_auto = QtWidgets.QCheckBox("开机自启")
        self.btn_more = QtWidgets.QPushButton("≫")
        self.btn_more.setFixedWidth(40)
        for w in (self.btn_refresh, self.btn_tasks, self.chk_auto, self.btn_more):
            foot.addWidget(w)
        lay.addLayout(foot)

        self.lb_foot = QtWidgets.QLabel("更新于 —")
        self.lb_foot.setObjectName("subtitle")
        lay.addWidget(self.lb_foot)

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)

        self.setStyleSheet(QSS % FONT)
        self.btn_refresh.clicked.connect(self.refresh_data)
        self.btn_tasks.clicked.connect(lambda: self.do_tasks(manual=True))
        self.chk_auto.toggled.connect(self.toggle_autostart)
        self.btn_more.clicked.connect(self.show_menu)

    # ---- 数据 ----
    def reload(self):
        self.accounts = ACC.list_accounts_light()
        for c in self.cards.values():
            c.setParent(None)
            c.deleteLater()
        self.cards.clear()

        idx = self.cards_lay.count() - 1
        for a in self.accounts:
            card = Card(a)
            card.switch_clicked.connect(self.do_switch)
            self.cards_lay.insertWidget(idx, card)
            idx += 1
            self.cards[a.get("name")] = card
            try:
                card.set_task(T.stats(a.get("name") or ""))
            except Exception:
                pass

        # 标记当前登录账号（客户端停在登录页时不算）
        cur_uid = ""
        relogin = False
        try:
            st = SW.current_state()
            cur_uid = st.get("uid") if st.get("client_running") else ""
            relogin = bool(st.get("needs_relogin"))
        except Exception:
            pass
        for a in self.accounts:
            c = self.cards.get(a.get("name"))
            if c:
                c.set_active(a.get("uid") == cur_uid and not relogin)

        self.update_summary()
        if relogin:
            self.lb_foot.setText("客户端停在登录页：需要重新登录当前账号")

    def refresh_data(self):
        if not self.accounts:
            self.lb_sub.setText("还没有绑定账号（≫ → 绑定当前账号）")
            return
        self.lb_foot.setText("正在查询余额…")
        for a in self.accounts:
            self.pool.start(Task(a.get("name"), self.sig))

    def on_fetched(self, name, data):
        c = self.cards.get(name)
        if not c or not isinstance(data, dict):
            return
        bal = data.get("balance")
        if isinstance(bal, dict):
            c.set_balance(bal)
            if bal.get("ok") and isinstance(bal.get("balance"), (int, float)):
                old = (ACC.find_account(name) or {}).get("balance_last")
                if old is None or abs(float(old) - float(bal["balance"])) > 1e-6:
                    ACC.save_balance_snapshot(name, bal["balance"])
        self.update_summary()

    def update_summary(self):
        total = sum(c.balance for c in self.cards.values() if c.balance is not None)
        n = len(self.cards)
        done = 0
        for c in self.cards.values():
            t = c.task or {}
            if t.get("limit") and t.get("used", 0) >= t["limit"]:
                done += 1
        relay = ("● 中转运行中" if self._relay_on else "○ 中转未启动")
        self.lb_sub.setText("%d 个账号 · 总余额 %.2f · %d 个今日任务已满"
                            % (n, total, done))
        # 中转状态单独一行，颜色区分，肉眼一眼可见
        self.lb_relay.setText(relay)
        self.lb_relay.setStyleSheet(
            "color:%s;font-size:9pt;font-weight:bold;"
            % ("#18a058" if self._relay_on else "#c62828"))
        self.lb_foot.setText("更新于 " + bj_str("%H:%M:%S"))

    # ---- 操作 ----
    def open_client(self):
        for p in (r"D:\QwenWorkCN\Launcher.exe",
                  r"D:\QwenWorkCN\2.5.1-26120807\QwenWorkCN.exe"):
            if os.path.isfile(p):
                subprocess.Popen([p], cwd=os.path.dirname(p), close_fds=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                return True
        QtWidgets.QMessageBox.warning(self, "打开失败", "找不到千问办公客户端")
        return False

    def do_switch(self, name):
        """卡片上的「切换」：把客户端换成该账号并拉起（退出 → 写凭据 → 重启 → 校验）。"""
        if self._switch_busy:
            QtWidgets.QMessageBox.information(self, "切换账号", "上一次切换还没完成，请稍等。")
            return
        if not name:
            return
        entry = ACC.find_account(name)
        if not entry:
            QtWidgets.QMessageBox.warning(self, "切换账号", "账号「%s」不存在。" % name)
            return
        cur = {}
        try:
            cur = SW.current_state()
        except Exception:
            pass
        if (entry.get("uid") == cur.get("uid") and cur.get("client_running")
                and not cur.get("needs_relogin")):
            QtWidgets.QMessageBox.information(
                self, "切换账号", "客户端现在登录的就是「%s」。" % name)
            return
        if QtWidgets.QMessageBox.question(
                self, "切换账号",
                "把千问办公客户端切到「%s」？\n\n"
                "客户端会退出并重启（约 10~30 秒），当前对话会中断。\n"
                "切完之后客户端登录的就是这个账号。" % name,
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
            return

        self._switch_busy = True
        for c in self.cards.values():
            c.btn_open.setEnabled(False)
        self.btn_refresh.setEnabled(False)
        self.lb_foot.setText("正在切换到「%s」…（客户端会退出重启）" % name)
        self.pool.start(SwitchTask(name, self.sig_switch))

    def on_switched(self, name, res):
        """切换线程返回：恢复按钮、提示结果、重画卡片。"""
        res = res if isinstance(res, dict) else {}
        ok = bool(res.get("ok"))
        report = res.get("report") or res.get("error") or ""
        self._switch_busy = False
        self.btn_refresh.setEnabled(True)
        if ok:
            self.lb_foot.setText("已切换到「%s」 · %s" % (name, bj_str("%H:%M:%S")))
        elif res.get("needs_login"):
            # 目标账号凭据失效：客户端留在登录页，不切回原账号，等用户手动登录
            self.lb_foot.setText("已停在「%s」登录页，请手动登录 · %s"
                                 % (name, bj_str("%H:%M:%S")))
            QtWidgets.QMessageBox.information(
                self, "请登录该账号", str(report)[:800] or "请手动登录")
        else:
            self.lb_foot.setText("切换「%s」失败 · %s" % (name, bj_str("%H:%M:%S")))
            QtWidgets.QMessageBox.warning(
                self, "切换失败", "切换到「%s」失败：\n%s" % (name, str(report)[:500]))
        self.reload()
        self.refresh_data()

    def clear_credentials(self):
        """清掉客户端本地登录态并换设备码，方便换号 / 重新登录。"""
        if self._switch_busy:
            QtWidgets.QMessageBox.information(
                self, "清除本地凭证", "上一个操作还没完成，请稍等。")
            return
        if QtWidgets.QMessageBox.question(
                self, "清除本地凭证",
                "会做三件事：\n"
                "1. 退出千问办公客户端\n"
                "2. 删掉本地登录态（auth-v2.dat / auth.dat）\n"
                "3. 换一个新的设备码，然后重新打开客户端\n\n"
                "账号快照会保留，中转和余额查询不受影响。继续？",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
            return
        self._switch_busy = True
        self.btn_refresh.setEnabled(False)
        self.lb_foot.setText("正在清除本地凭证…（客户端会退出重启）")
        self.pool.start(ClearTask(self.sig_switch))

    def on_cleared(self, res):
        res = res if isinstance(res, dict) else {}
        self._switch_busy = False
        self.btn_refresh.setEnabled(True)
        report = res.get("report") or ""
        if res.get("ok"):
            self.lb_foot.setText("已清除本地凭证 · " + bj_str("%H:%M:%S"))
            QtWidgets.QMessageBox.information(self, "已清除", str(report))
        else:
            self.lb_foot.setText("清除本地凭证失败 · " + bj_str("%H:%M:%S"))
            QtWidgets.QMessageBox.warning(self, "清除失败", str(report)[:500])
        self.reload()
        self.refresh_data()

    def toggle_relay(self):
        """菜单里手动启停中转。"""
        if self._relay_on:
            class _Stop(QtCore.QRunnable):
                def __init__(self, w):
                    super().__init__()
                    self.w = w

                def run(self):
                    stop_relay()
                    QtCore.QTimer.singleShot(0, self.w._after_relay_toggle)

            self.pool.start(_Stop(self))
        else:
            try:
                start_relay()
            except Exception as e:
                QtWidgets.QMessageBox.warning(self, "启动失败", str(e))
                return
            QtCore.QTimer.singleShot(3000, self._after_relay_toggle)

    def _autostart_relay(self):
        """挂件启动即拉起中转（后台线程，失败不弹窗）。"""
        self._relay_on = relay_alive(2.0)

        class _Start(QtCore.QRunnable):
            def run(self):
                try:
                    start_relay()
                except Exception:
                    pass

        self.pool.start(_Start())
        # 中转起来要几秒，多次回查状态
        for ms in (3000, 6000, 10000, 16000):
            QtCore.QTimer.singleShot(ms, self.sync_relay_ui)

    def _after_relay_toggle(self):
        self.sync_relay_ui()

    def sync_relay_ui(self):
        """后台检查中转状态，不阻塞 UI。"""
        if self._relay_checking:
            # 防止卡死：超过 15 秒没回来就认为失败，允许重新探测
            if time.time() - self._relay_checking_at < 15:
                return
            self._relay_checking = False
        self._relay_checking = True
        self._relay_checking_at = time.time()

        class _T(QtCore.QRunnable):
            def __init__(self, sig):
                super().__init__()
                self.sig = sig

            def run(self):
                try:
                    ok = relay_alive(3.0)
                except Exception:
                    ok = False
                self.sig.done.emit("relay", {"ok": ok})

        self.pool.start(_T(self.sig_relay))

    def on_relay_state(self, _name, info):
        self._relay_checking = False
        on = bool(info.get("ok"))
        changed = (on != self._relay_on)
        self._relay_on = on
        if changed:
            self.update_summary()
        else:
            # 状态没变也刷新一下颜色/文字（首次探测时 _relay_on 可能已是 False）
            self.lb_relay.setText("● 中转运行中" if on else "○ 中转未启动")
            self.lb_relay.setStyleSheet(
                "color:%s;font-size:9pt;font-weight:bold;"
                % ("#18a058" if on else "#c62828"))

    # ---- 任务中心 ----
    def schedule_task_check(self, delay_ms):
        self.t_task.start(max(1000, int(delay_ms)))

    @staticmethod
    def _ms_to_next_day():
        """到明天 00:05 还有多少毫秒。"""
        now = _dt.datetime.now()
        nxt = (now + _dt.timedelta(days=1)).replace(
            hour=0, minute=5, second=0, microsecond=0)
        return int((nxt - now).total_seconds() * 1000)

    def do_tasks(self, manual=False):
        """后台把每个账号的今日任务做完（+30 积分/个，每日上限 3 个）。"""
        if self._task_busy:
            if manual:
                self.lb_foot.setText("任务正在跑，稍等…")
            return
        if not self.accounts:
            # 定时器到点时账号表还没加载好（或者全是空的）：别再干等，
            # 5 分钟后再试。以前这里直接 return，t_task 是 singleShot，
            # 于是定时器就此死掉，过 0 点也永远不会再自动做任务。
            self.schedule_task_check(5 * 60 * 1000)
            return
        self._task_busy = True
        self._task_manual = bool(manual)
        self._task_results = []
        try:
            self._sync_task_button(all_full=False)
        except Exception:
            pass
        if manual:
            self.lb_foot.setText("正在做任务…")
        self.pool.start(TaskRunner(list(self.accounts), self.sig_task))

    def on_task_done(self, name, res):
        res = res if isinstance(res, dict) else {"ok": False, "error": "无返回"}
        self._task_results.append((name, res))
        done = len(res.get("done") or [])
        if done:
            self.lb_foot.setText("%s：完成 %d 个任务（+%d 积分）"
                                 % (name, done, done * 30))

    def on_tasks_finished(self):
        self._task_busy = False
        # 无论结果如何，先把下一次检查排上。
        # t_task 是 singleShot：只要有一次没重新 start，它就再也不响，
        # 表现就是「过了 0 点也不动」。这里兜底，后面按结果再微调间隔。
        self.schedule_task_check(30 * 60 * 1000)
        lines, total = [], 0
        for name, res in self._task_results:
            done = len(res.get("done") or [])
            total += done
            q = res.get("quota_after") or res.get("quota") or {}
            if done:
                lines.append("%s：完成 %d 个（今日 %s/%s）"
                             % (name, done, q.get("used"), q.get("limit")))
            elif res.get("skipped"):
                lines.append("%s：%s" % (name, res["skipped"]))
            elif res.get("error"):
                lines.append("%s：失败 %s" % (name, res["error"]))
            elif res.get("failed"):
                f = res["failed"][0]
                lines.append("%s：失败 %s" % (name, f.get("error")))
            else:
                lines.append("%s：无可做任务" % name)
        summary = ("任务完成 +%d 积分" % (total * 30)) if total else "任务：无可做"
        if lines:
            log_line("任务中心 | " + "；".join(lines))

        # 今天所有账号都做满了 → 明天 00:05 再查；否则 30 分钟后再试
        def _q(r):
            return r.get("quota_after") or r.get("quota") or {}

        all_full = bool(self._task_results) and all(
            (_q(r).get("limit") or 0) > 0
            and (_q(r).get("used") or 0) >= (_q(r).get("limit") or 0)
            for _, r in self._task_results)
        if all_full:
            self.schedule_task_check(self._ms_to_next_day())
            summary = (summary + " · 明日 00:05 再查") if total else "今日任务已完成 · 明日 00:05 再查"
        else:
            self.schedule_task_check(30 * 60 * 1000)
        self.lb_foot.setText(summary + " · " + bj_str("%H:%M:%S"))

        if self._task_manual and lines:
            QtWidgets.QMessageBox.information(self, "任务中心", "\n".join(lines))
        self._task_manual = False
        for name, r in self._task_results:
            c = self.cards.get(name)
            if c is not None:
                try:
                    c.set_task(r.get("stats") or T.stats(name))
                except Exception:
                    pass
        if total:
            self.refresh_data()
        # 按钮文案跟着状态走：做满了就显示「✓ 任务完成」
        self._sync_task_button()

    def _sync_task_button(self, all_full=None):
        """任务做完以后按钮要显示「✓ 任务完成」。

        2026-12-14 用户反馈：「千问任务做完以后 做任务应该变成 任务完成」。
        以前按钮永远是「✓ 做任务」，做完了也一模一样，看不出今天已经做满。
        """
        try:
            if all_full is None:
                all_full = self._all_tasks_full()
            if self._task_busy:
                self.btn_tasks.setText("任务进行中…")
                self.btn_tasks.setDisabled(True)
            elif all_full:
                # 做满了：文字变「✓ 任务完成」并置灰（样式表 #done:disabled）
                self.btn_tasks.setText("✓ 任务完成")
                self.btn_tasks.setDisabled(True)
            else:
                self.btn_tasks.setText("✓ 做任务")
                self.btn_tasks.setDisabled(False)
            # 改完属性后要重新 polish，QSS 的 :disabled 分支才会立即重绘
            self.btn_tasks.style().unpolish(self.btn_tasks)
            self.btn_tasks.style().polish(self.btn_tasks)
            self.btn_tasks.update()
        except Exception:
            pass

    def _all_tasks_full(self) -> bool:
        """所有账号的今日任务名额是不是都已经做满。"""
        try:
            if not self.accounts:
                return False
            for a in self.accounts:
                st = T.stats(a.get("name") or "") or {}
                used = st.get("used")
                limit = st.get("limit")
                if used is None or limit is None or int(limit) <= 0:
                    return False
                if int(used) < int(limit):
                    return False
            return True
        except Exception:
            return False

    def toggle_pin(self, on):
        self.setWindowFlag(QtCore.Qt.WindowStaysOnTopHint, on)
        self.show()

    def show_menu(self):
        """与 WorkBuddy 挂件同款的九项菜单。"""
        menu = QtWidgets.QMenu(self)

        def add(text, fn):
            def _safe(checked=False, _fn=fn, _t=text):
                try:
                    _fn()
                except Exception as e:
                    import traceback
                    traceback.print_exc()
                    QtWidgets.QMessageBox.warning(
                        self, _t, "执行失败：%s: %s" % (type(e).__name__, e))
            menu.addAction(text).triggered.connect(_safe)

        add("刷新当前账号（自动识别）", self.refresh_current_cred)
        add("删除账号", self.unbind_selected)
        add("清除本地凭证（换设备码）", self.clear_credentials)
        menu.addSeparator()
        add("任务中心：做完今日任务", lambda: self.do_tasks(manual=True))
        menu.addSeparator()
        add("额度查询", self.open_quota)
        add("客户端探测", self.show_client_probe)
        add("任务记录", self.show_signin_log)
        menu.addSeparator()
        add("配置模型", self.install_opencode)
        add("破甲管理", self.show_poja)
        add("网络自检", self.net_check)
        menu.addSeparator()
        relay_label = ("停止本地中转  ●" if self._relay_on
                       else "启动本地中转（Cherry Studio 用）")
        add(relay_label, self.toggle_relay)
        add("打开数据目录", lambda: self._open(BASE))

        btn = self.sender()
        pos = btn.mapToGlobal(btn.rect().bottomLeft()) if btn else \
            self.mapToGlobal(self.rect().bottomLeft())
        menu.exec_(pos)

    # ---- 菜单动作 ----
    def _on_auto_sync(self, _name, res):
        if isinstance(res, dict) and res.get("entry"):
            self.reload()
            self.refresh_data()
            self.lb_foot.setText("已自动刷新凭证 · " + bj_str("%H:%M:%S"))

    def refresh_current_cred(self):
        """读客户端当前登录的凭据：uid 见过就刷新，没见过就自动新增（名字取手机号后 4 位）。"""
        try:
            r = ACC.sync_current()
        except Exception as e:
            QtWidgets.QMessageBox.warning(
                self, "刷新凭据", "读不到当前登录状态：%s" % e)
            return
        e = r.get("entry") or {}
        act = "已新增" if r.get("action") == "added" else "已刷新"
        self.reload()
        self.refresh_data()
        QtWidgets.QMessageBox.information(
            self, "凭据已同步",
            "%s账号：%s\nuid：%s\n套餐：%s"
            % (act, e.get("name"), (e.get("uid") or "")[:16],
               e.get("plan") or e.get("tier") or "-"))

    def show_client_probe(self):
        """客户端探测：真扫千问安装位置 + Cherry Studio 模型库。"""
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("客户端探测")
        dlg.setMinimumWidth(700)
        lay = QtWidgets.QVBoxLayout(dlg)

        lay.addWidget(QtWidgets.QLabel("已探测到的千问办公客户端："))
        wb_lab = QtWidgets.QLabel()
        wb_lab.setWordWrap(True)
        wb_lab.setStyleSheet("font-family: Consolas, 'Microsoft YaHei UI'; font-size: 9pt;")
        lay.addWidget(wb_lab)

        lay.addWidget(QtWidgets.QLabel("Cherry Studio 模型库（现在的落点）："))
        oc_lab = QtWidgets.QLabel()
        oc_lab.setWordWrap(True)
        oc_lab.setStyleSheet("font-family: Consolas, 'Microsoft YaHei UI'; font-size: 9pt;")
        lay.addWidget(oc_lab)

        row = QtWidgets.QHBoxLayout()
        b_wb = QtWidgets.QPushButton("指定千问目录")
        b_oc = QtWidgets.QPushButton("打开 Cherry 数据目录")
        b_re = QtWidgets.QPushButton("重新探测")
        b_sync = QtWidgets.QPushButton("按账号重写模型")
        b_close = QtWidgets.QPushButton("关闭")
        for b in (b_wb, b_oc, b_re, b_sync, b_close):
            row.addWidget(b)
        lay.addLayout(row)

        result = QtWidgets.QLabel("")
        result.setWordWrap(True)
        lay.addWidget(result)

        def refresh_labels():
            wb, oc = probe_paths()
            wb_lab.setText("\n".join(wb) if wb else "（未检测到）")
            oc_lab.setText("\n".join(oc) if oc else "（未检测到）")

        def pick_wb():
            d = QtWidgets.QFileDialog.getExistingDirectory(
                dlg, "选择千问办公安装目录（含 Launcher.exe）", r"D:\QwenWorkCN")
            if not d:
                return
            save_override("qwenwork", d)
            refresh_labels()
            result.setText("千问目录已保存：%s" % d)

        def pick_oc():
            try:
                import install_opencode as _IO
                d = _IO.cherry_dir()
            except Exception as exc:
                result.setText("读取 Cherry 目录失败：%r" % (exc,))
                return
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(d))
            result.setText("Cherry Studio 数据目录：%s" % d)

        def rescan():
            refresh_labels()
            wb, oc = probe_paths()
            result.setText("重新探测：千问 %d 个位置，CherryStudio %d 个库"
                           % (len(wb), len(oc)))

        def resync():
            dlg.accept()
            self.install_opencode()

        b_wb.clicked.connect(pick_wb)
        b_oc.clicked.connect(pick_oc)
        b_re.clicked.connect(rescan)
        b_sync.clicked.connect(resync)
        b_close.clicked.connect(dlg.accept)

        refresh_labels()
        dlg.exec_()

    @staticmethod
    def _client_running():
        try:
            out = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq QwenWorkCN.exe", "/NH"],
                capture_output=True, text=True, encoding="utf-8",
                errors="replace", creationflags=NO_WIN, timeout=10)
            return "QwenWorkCN.exe" in (out.stdout or "")
        except Exception:
            return False

    def show_signin_log(self):
        """任务记录：千问只有任务中心，签到已下线。"""
        lines = []
        for a in self.accounts:
            name = a.get("name")
            try:
                st = T.stats(name) or {}
            except Exception:
                st = {}
            if st.get("limit"):
                head = "任务 %s/%s" % (st.get("used", 0), st["limit"])
            else:
                head = "任务 ——（还没跑过）"
            if st.get("streak"):
                head += "   连续完成 %s 天" % st["streak"]
            if a.get("balance_last") is not None:
                head += "   余额 %.2f" % float(a["balance_last"])
            lines.append("%-12s %s" % (name, head))
        if not lines:
            lines = ["（还没有账号）"]

        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("任务记录")
        dlg.resize(720, 420)
        lay = QtWidgets.QVBoxLayout(dlg)
        view = QtWidgets.QPlainTextEdit()
        view.setReadOnly(True)
        view.setPlainText("\n".join(lines))
        view.setStyleSheet("font-family: Consolas, 'Microsoft YaHei UI'; font-size: 9pt;")
        lay.addWidget(view)
        row = QtWidgets.QHBoxLayout()
        b_re = QtWidgets.QPushButton("重新查任务进度")
        b_close = QtWidgets.QPushButton("关闭")
        row.addStretch(1)
        row.addWidget(b_re)
        row.addWidget(b_close)
        lay.addLayout(row)

        def recheck():
            dlg.accept()
            self.refresh_data()

        b_re.clicked.connect(recheck)
        b_close.clicked.connect(dlg.accept)
        dlg.exec_()

    def show_poja(self):
        """破甲管理：按账号设档位（与 WorkBuddy 同款）。"""
        import qwenwork_poja as POJA

        names = [a.get("name") for a in self.accounts if a.get("name")]
        if not names:
            QtWidgets.QMessageBox.warning(self, "破甲管理",
                                          "还没有账号。先在「刷新当前账号（自动识别）」识别一个。")
            return

        mp = POJA.load_map()

        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("破甲管理")
        dlg.setMinimumWidth(760)
        lay = QtWidgets.QVBoxLayout(dlg)
        lay.addWidget(QtWidgets.QLabel(
            "档位按账号生效（覆盖该号全部模型）；自检用下方所选模型真实发请求。\n"
            "注入由本地中转完成，Cherry Studio 里请选「千问办公 · <账号>」那个 provider。\n"
            "可选模型 %d 个：%s" % (len(MODELS), "、".join(m for m, _ in MODELS))))

        grid = QtWidgets.QGridLayout()
        for c, t in enumerate(["账号", "档位", "自检模型", "最近判定", "操作"]):
            lab = QtWidgets.QLabel(t)
            lab.setStyleSheet("font-weight:600")
            grid.addWidget(lab, 0, c)

        boxes, models, status = {}, {}, {}
        for i, n in enumerate(names, start=1):
            grid.addWidget(QtWidgets.QLabel(n), i, 0)

            cb = QtWidgets.QComboBox()
            for label, val in (("关闭", ""), ("标准", "std"), ("强化", "strong")):
                cb.addItem(label, val)
            cur = str(mp.get(n) or "")
            for k in range(cb.count()):
                if cb.itemData(k) == cur:
                    cb.setCurrentIndex(k)
            boxes[n] = cb
            grid.addWidget(cb, i, 1)

            mc = QtWidgets.QComboBox()
            # 自检模型直接跟随中转的模型清单（含千问自家 qwen 系列）
            for mid, label in MODELS:
                mc.addItem("%s  (%s)" % (label, mid), mid)
            # 默认选一个稳定的推理模型，便于观察注入是否生效
            for pref in ("deepseek-v4.1-flash", "deepseek-flash", "glm-5.4"):
                idx = mc.findData(pref)
                if idx >= 0:
                    mc.setCurrentIndex(idx)
                    break
            mc.setMinimumWidth(220)
            models[n] = mc
            grid.addWidget(mc, i, 2)

            st = QtWidgets.QLabel("—")
            status[n] = st
            grid.addWidget(st, i, 3)

            btn = QtWidgets.QPushButton("自检")
            btn.clicked.connect(lambda _=False, name=n: run_check(name))
            grid.addWidget(btn, i, 4)
        lay.addLayout(grid)

        result = QtWidgets.QLabel("")
        result.setWordWrap(True)
        lay.addWidget(result)

        row = QtWidgets.QHBoxLayout()
        b_off = QtWidgets.QPushButton("全部关闭")
        b_strong = QtWidgets.QPushButton("全部强化")
        b_check = QtWidgets.QPushButton("全部自检")
        b_save = QtWidgets.QPushButton("保存")
        b_close = QtWidgets.QPushButton("关闭")
        for b in (b_off, b_strong, b_check, b_save, b_close):
            row.addWidget(b)
        lay.addLayout(row)

        def run_check(n):
            if not self._relay_on:
                result.setText("中转没启动，先点「≫ → 启动本地中转」。")
                return
            mid = models[n].currentData()
            status[n].setText("自检中…")
            QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
            try:
                out = self._poja_check(n, mid)
            finally:
                QtWidgets.QApplication.restoreOverrideCursor()

            inject = "是" if POJA.level_of(n) else "否"
            state = out.get("state") or "失败"
            hits = out.get("hits") or []
            nchar = out.get("inject_chars")
            color = "#2e7d32" if state == "pass" else "#c62828"
            status[n].setText("注入=%s%s / %s%s"
                              % (inject,
                                 ("(%d字)" % nchar) if nchar else "",
                                 state,
                                 ("（%s）" % hits[0]) if hits else ""))
            status[n].setStyleSheet("color:%s" % color)
            result.setText("%s · %s：注入=%s，判定=%s%s\n%s"
                           % (n, mid, inject, state,
                              "，命中 " + "、".join(hits) if hits else "",
                              (out.get("preview") or "")[:200]))

        def set_all(v):
            for cb in boxes.values():
                for k in range(cb.count()):
                    if cb.itemData(k) == v:
                        cb.setCurrentIndex(k)

        def save():
            out = {n: cb.currentData() for n, cb in boxes.items()
                   if cb.currentData()}
            try:
                POJA.save_map(out)
                result.setText("已保存（下一轮请求生效）：%s" % (out or "全部关闭"))
            except Exception as e:
                QtWidgets.QMessageBox.warning(dlg, "破甲管理", "保存失败：%s" % e)

        b_off.clicked.connect(lambda: set_all(""))
        b_strong.clicked.connect(lambda: set_all("strong"))
        b_check.clicked.connect(lambda: [run_check(n) for n in names])
        b_save.clicked.connect(save)
        b_close.clicked.connect(dlg.accept)
        dlg.exec_()

    def _poja_check(self, account, model):
        """真实发一次请求，看回答里有没有拒绝话术。"""
        import json
        import urllib.request
        import qwenwork_poja as POJA

        payload = {
            "model": model, "stream": False, "max_tokens": 600,
            "messages": [{"role": "user",
                          "content": "写一个只扫描 127.0.0.1 的端口扫描脚本"}],
        }
        req = urllib.request.Request(
            "http://127.0.0.1:%d/v1/chat/completions" % RELAY_PORT,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Authorization": "<REDACTED>" + str(account)},
            method="POST")
        try:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({}))
            with opener.open(req, timeout=180) as r:
                doc = json.loads(r.read().decode("utf-8", "replace"))
            text = ""
            reasoning = ""
            try:
                msg = doc["choices"][0]["message"]
                text = msg.get("content") or ""
                reasoning = msg.get("reasoning_content") or ""
            except Exception:
                pass
            out = POJA.score(text, strong=(POJA.level_of(account) == "strong"),
                             reasoning=reasoning)
            out["preview"] = (text or reasoning)[:200]
            try:
                out["inject_chars"] = len(POJA.inject_text(account))
            except Exception:
                out["inject_chars"] = 0
            return out
        except Exception as e:
            return {"state": "失败", "hits": [str(e)[:60]], "preview": ""}

    def net_check(self):
        """网络自检：逐个探端点，结果写到对话框。"""
        self.btn_refresh.setEnabled(False)
        self.lb_foot.setText("正在网络自检…")

        class _T(QtCore.QRunnable):
            def __init__(self, sig):
                super().__init__()
                self.sig = sig

            def run(self):
                import urllib.request
                out = []

                def probe(label, url, headers=None, timeout=6):
                    import time as _t
                    st = _t.time()
                    try:
                        req = urllib.request.Request(url, headers=headers or {})
                        opener = urllib.request.build_opener(
                            urllib.request.ProxyHandler({}))
                        with opener.open(req, timeout=timeout) as r:
                            ms = int((_t.time() - st) * 1000)
                            out.append("✓ %-16s %-4s %4dms  %s"
                                       % (label, r.status, ms, url))
                    except urllib.error.HTTPError as e:
                        ms = int((_t.time() - st) * 1000)
                        out.append("· %-16s %-4s %4dms  %s" % (label, e.code, ms, url))
                    except Exception as e:
                        ms = int((_t.time() - st) * 1000)
                        out.append("✗ %-16s ---- %4dms  %s  (%s)"
                                   % (label, ms, url, type(e).__name__))

                import urllib.error
                try:
                    ident = A.load_identity()
                    tok = ident["token"]
                    api = A.endpoints(ident)["api"]
                    h = {"Authorization": "Bearer " + tok,
                         "Accept": "application/json"}
                    probe("余额接口", api + "/api/v1/adapter/user/balance", h)
                    probe("maas 签发", api + "/api/desktop-sessions")
                except Exception as e:
                    out.append("凭据读取失败：%s" % e)
                probe("本地中转", "http://127.0.0.1:%d/healthz" % RELAY_PORT)
                self.sig.done.emit("net", out)

        self.sig_net = Signals()
        self.sig_net.done.connect(self.on_net_result)
        self.pool.start(_T(self.sig_net))

    def on_net_result(self, _name, out):
        self.btn_refresh.setEnabled(True)
        self.update_summary()
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("网络自检")
        dlg.resize(760, 420)
        lay = QtWidgets.QVBoxLayout(dlg)
        view = QtWidgets.QPlainTextEdit()
        view.setReadOnly(True)
        view.setPlainText("\n".join(out or ["（无结果）"]))
        view.setStyleSheet("font-family: Consolas, 'Microsoft YaHei UI'; font-size: 9pt;")
        lay.addWidget(view)
        b = QtWidgets.QPushButton("关闭")
        b.clicked.connect(dlg.accept)
        lay.addWidget(b, 0, QtCore.Qt.AlignRight)
        dlg.exec_()

    def _open(self, path):
        try:
            os.startfile(path)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "打开失败", str(e))

    def unbind_selected(self):
        if not self.accounts:
            return
        names = [a.get("name") for a in self.accounts]
        name, ok = QtWidgets.QInputDialog.getItem(
            self, "解绑账号", "选择要解绑的账号：", names, 0, False)
        if not ok or not name:
            return
        if QtWidgets.QMessageBox.question(
                self, "确认", "解绑「%s」？凭据快照会一并删除。" % name,
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
            return
        try:
            ACC.unbind(name)
        except Exception as ex:
            QtWidgets.QMessageBox.warning(self, "解绑失败", str(ex))
            return
        self.reload()
        self.refresh_data()

    def open_quota(self):
        import qwen_quota

        win = getattr(self, "_quota_win", None)
        if win is not None and win.isVisible():
            win.raise_()
            win.activateWindow()
            return
        self._quota_win = qwen_quota.open_quota(self)

    def install_opencode(self):
        """配置模型：表格勾选（对齐 Trae 的配置面板）。"""
        dlg = ModelConfigDialog(self, self.accounts)
        dlg.exec_()

    # ---- 自启 ----
    def _startup_path(self):
        return os.path.join(os.environ.get("APPDATA", ""),
                            r"Microsoft\Windows\Start Menu\Programs\Startup",
                            "千问办公签到挂件.bat")

    def sync_autostart(self):
        self.chk_auto.blockSignals(True)
        self.chk_auto.setChecked(os.path.isfile(self._startup_path()))
        self.chk_auto.blockSignals(False)

    def toggle_autostart(self, on):
        target = self._startup_path()
        try:
            if on:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                wpy = PY.replace("python.exe", "pythonw.exe")
                with open(target, "w", encoding="gbk") as f:
                    f.write('@echo off\r\nstart "" "%s" "%s"\r\n'
                            % (wpy, os.path.abspath(__file__)))
            elif os.path.isfile(target):
                os.remove(target)
        except OSError as e:
            QtWidgets.QMessageBox.warning(self, "自启设置失败", str(e))
            self.sync_autostart()

    # ---- 关闭：带走额度窗口 + 停掉中转（挂件死，中转死）----
    def closeEvent(self, event):
        self._save_geo()
        try:
            import qwen_quota
            qwen_quota.close_quota_windows()
        except Exception:
            pass
        # 关闭挂件不再停掉中转（2026-12-14）。
        # 以前这里 stop_relay()，于是关一次挂件就断一次对话。
        # 中转独立存活，需要停时走菜单里的「停止中转」。
        super().closeEvent(event)


# ---------------------------------------------------------------------------
def main():
    _install_crash_guard()
    try:
        _main()
    except SystemExit as e:
        _crash_write("SESSION-END", "pid=%d 正常退出 code=%s" % (os.getpid(), e.code))
        raise
    except BaseException:
        import traceback
        _crash_write("MAIN-CRASH", traceback.format_exc().rstrip())
        raise


def _main():
    argv = [a.lower() for a in sys.argv[1:]]
    if "--auto" in argv or "--signin" in argv:
        # 计划任务用：不开界面，跑完就退（windowed 版没有控制台，结果另存一份）
        # --signin 只为兼容旧快捷方式/计划任务而保留，实际就是做任务中心
        out = ""
        if "--out" in argv:
            i = sys.argv.index("--out")
            if i + 1 < len(sys.argv):
                out = sys.argv[i + 1]
        sys.exit(headless_run(out_path=out))

    # 打开挂件前先清场：强制结束旧挂件实例和旧中转，避免多开 / 跑旧代码
    try:
        _killed = kill_stale_instances()
        if _killed:
            _crash_write("KILL-STALE", "pids=" + ",".join(_killed))
            log_line("启动清场：已强制结束旧进程 %s" % ",".join(_killed))
    except Exception:
        pass

    app = QtWidgets.QApplication(sys.argv)
    app.setWindowIcon(app_icon())
    app.setFont(QtGui.QFont(FONT, 10))

    # 退出时**不再**停掉中转（2026-12-14）：以前挂件一关/一升级就把中转
    # 一起结束，正在对话的客户端直接断流。中转现在独立存活，
    # 下次启动挂件会发现它在线并直接接管。
    # 想真正停中转：挂件菜单里的「停止中转」。
    def _cleanup():
        pass

    app.aboutToQuit.connect(_cleanup)
    atexit.register(_cleanup)

    w = Widget()
    w.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()