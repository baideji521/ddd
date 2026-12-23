# -*- coding: utf-8 -*-
"""挂件启动清场模块 —— 强杀旧进程/旧应用，再拉起当前客户端。

被两处调用：
  1. exe 入口包装 widget_qt_patched.py（启动时自动跑一次，清场后才拉 relay）；
  2. 命令行独立使用：  python _internal\\wb_clean.py [--list] [--client off|stale|all] [--no-start-client]

只依赖标准库 + ctypes（exe 内嵌 Python 里也能跑）。行为可用同目录上层
`clean.conf`（KEY=VALUE）或环境变量 WB_CLEAN_* 覆盖，改这些**不需要重打包 exe**。

默认档（= 用户要求"全部关掉，然后自动重新拉起当前客户端"）：
  kill_widget     1   其它 WorkBuddy签到.exe 实例，整棵子进程树
  kill_relay      1   占着 127.0.0.1:8460 的残留 relay（含孤儿）
  kill_client     all 全部 WorkBuddy 客户端（WorkBuddy-app.exe / WorkBuddy.exe 根进程整棵树）
                      stale = 只关不是 D:\\wb-runtime\\cur 指向版本的
  relaunch_client 0   只出挂件，不自动打开客户端（=1 才重拉）
"""
import ctypes
import os
import socket
import subprocess
import sys
import time


def bj_str(fmt: str, t=None) -> str:
    """按北京时间(UTC+8)格式化，不依赖系统时区（见 2026-12-18 时区锁死事故）。"""
    return time.strftime(fmt, time.gmtime((time.time() if t is None else t) + 8 * 3600))


# 不用 ctypes.wintypes：frozen exe 的 PYZ 里没有它（PyInstaller 不一定收集）
DWORD = ctypes.c_uint32
BOOL = ctypes.c_int
HWND = ctypes.c_void_p
LPARAM = ctypes.c_ssize_t
ULONG = ctypes.c_ulong

_here = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(_here)                       # D:\WorkBuddy签到v18
CONF = os.path.join(ROOT, "clean.conf")
LOG = os.path.join(ROOT, "clean.log")

WIDGET_NAMES = {"workbuddy签到.exe", "workbuddy 签到.exe", "workbuddysignin.exe"}
CLIENT_NAMES = {"workbuddy-app.exe", "workbuddy.exe"}
RELAY_HINTS = ("relay.py",)

DEFAULTS = {
    "enabled": "1",
    "kill_widget": "1",
    "kill_relay": "1",
    "kill_client": "all",
    "relaunch_client": "0",
    "grace_seconds": "3",
    "wait_seconds": "6",
    "port": "8460",
    "client_exe": r"D:\WorkBuddy\WorkBuddy.exe",
}


# ------------------------------------------------------------------ 配置 / 日志
def conf():
    c = dict(DEFAULTS)
    try:
        with open(CONF, encoding="utf-8-sig", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                c[k.strip().lower()] = v.strip()
    except FileNotFoundError:
        pass
    for k in list(c):
        env = os.environ.get("WB_CLEAN_" + k.upper())
        if env:
            c[k] = env
    return c


def log(msg):
    line = "[%s] %s" % (bj_str("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    try:
        import wb_hook
        wb_hook.log("clean: " + msg)
    except Exception:
        pass


# ------------------------------------------------------------------ 进程枚举
k32 = ctypes.windll.kernel32
u32 = ctypes.windll.user32

TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE = ctypes.c_void_p(-1).value
PROCESS_QUERY_LIMITED = 0x1000
PROCESS_TERMINATE = 0x0001


class _PE32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", DWORD), ("cntUsage", DWORD), ("th32ProcessID", DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", DWORD),
        ("cntThreads", DWORD), ("th32ParentProcessID", DWORD),
        ("pcPriClassBase", ctypes.c_long), ("dwFlags", DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def snapshot():
    """返回 [(pid, ppid, name_lower), ...]"""
    h = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    out = []
    if h in (INVALID_HANDLE, None) or h == -1:
        return out
    e = _PE32W()
    e.dwSize = ctypes.sizeof(e)
    if k32.Process32FirstW(h, ctypes.byref(e)):
        while True:
            out.append((int(e.th32ProcessID), int(e.th32ParentProcessID),
                        (e.szExeFile or "").lower()))
            if not k32.Process32NextW(h, ctypes.byref(e)):
                break
    k32.CloseHandle(h)
    return out


def path_of(pid):
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(4096)
        size = DWORD(len(buf))
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value or ""
        return ""
    finally:
        k32.CloseHandle(h)


def ancestors(pid):
    """自身 + 所有祖先 pid（绝不杀自己这条链）。"""
    snap = snapshot()
    by = {p: (q, n) for p, q, n in snap}
    seen = {pid}
    cur = pid
    for _ in range(24):
        par = by.get(cur, (0, ""))[0]
        if not par or par in seen:
            break
        seen.add(par)
        cur = par
    return seen


def descendants(root, children):
    out, stack = [], [root]
    while stack:
        p = stack.pop()
        for c in children.get(p, ()):
            out.append(c)
            stack.append(c)
    return out


# ------------------------------------------------------------------ 关窗 / 杀
def close_windows(pid):
    hit = []
    Pid = DWORD()

    @ctypes.WINFUNCTYPE(ctypes.c_bool, HWND, LPARAM)
    def cb(h, _l):
        if u32.IsWindowVisible(h):
            u32.GetWindowThreadProcessId(h, ctypes.byref(Pid))
            if Pid.value == pid:
                u32.PostMessageW(h, 0x0010, 0, 0)        # WM_CLOSE
                hit.append(h)
        return True

    try:
        u32.EnumWindows(cb, 0)
    except Exception:
        pass
    return hit


def terminate(pid):
    h = k32.OpenProcess(PROCESS_TERMINATE, False, pid)
    if not h:
        return False
    try:
        return bool(k32.TerminateProcess(h, 1))
    finally:
        k32.CloseHandle(h)


def alive(pid, snap_names):
    return pid in snap_names


def kill_tree(root, children, mine, graceful=False, tag=""):
    """先给整棵树发 WM_CLOSE，等 grace，再逐个 TerminateProcess。"""
    tree = descendants(root, children)
    order = tree + [root]
    order = [p for p in order if p not in mine]
    if not order:
        return []
    if graceful:
        for p in order:
            close_windows(p)
        time.sleep(min(2.0, float(_CFG.get("grace_seconds", "3"))))
    gone = []
    for p in order:
        if p in mine:
            continue
        if terminate(p):
            gone.append(p)
    if gone:
        log("  杀 %s 共 %d 个进程（根 %d）：%s" % (tag, len(gone), root,
                                                  ",".join(map(str, gone[:12]))))
    return gone


# ------------------------------------------------------------------ 端口占用者
def port_owner(port):
    """netstat 找 LISTEN 该端口的 pid；找不到返回 0。"""
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "tcp"],
                             capture_output=True, text=True, timeout=15,
                             creationflags=0x08000000).stdout
    except Exception:
        return 0
    want = ":" + str(port)
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0].upper() == "TCP" \
                and parts[1].endswith(want) and parts[3].upper() == "LISTENING":
            try:
                return int(parts[4])
            except ValueError:
                continue
    return 0


def port_open(port):
    s = socket.socket()
    s.settimeout(0.35)
    try:
        s.connect(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def relay_healthy(port):
    """端口上的中转还活着吗（/healthz 能回 200）。

    2026-12-14：清场以前无条件杀占用端口的 relay，于是挂件每次重启/升级
    都断一次中转，正在对话的客户端当场 ERR_CONNECTION_REFUSED。
    现在健康的 relay 一律保留，新挂件直接接管。
    """
    try:
        import urllib.request
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with op.open("http://127.0.0.1:%d/healthz" % port, timeout=0.8) as r:
            return 200 <= r.status < 300
    except Exception:
        return False


# ------------------------------------------------------------------ 目标挑选
def pick(cfg, snap=None):
    """返回 (widget_roots, client_roots, relay_pids, cur_ver)。"""
    snap = snap or snapshot()
    me = os.getpid()
    mine = ancestors(me)
    children = {}
    for pid, ppid, _n in snap:
        children.setdefault(ppid, []).append(pid)
    names = {pid: n for pid, _q, n in snap}
    paths = {}

    def pth(pid):
        if pid not in paths:
            paths[pid] = path_of(pid) or ""
        return paths[pid]

    widgets, clients = [], []
    for pid, ppid, nm in snap:
        if pid == me or pid in mine:
            continue
        if nm in WIDGET_NAMES or "workbuddy签到" in pth(pid).lower():
            if ppid not in names or names[ppid] not in WIDGET_NAMES:
                widgets.append(pid)
            elif ppid not in widgets:
                widgets.append(pid)          # 双开：两个都算根
        elif nm in CLIENT_NAMES:
            # electron 子进程的父进程也是同名 → 只留根
            if names.get(ppid, "") in CLIENT_NAMES:
                continue
            clients.append(pid)

    cur_ver = ""
    try:
        real = os.path.realpath(r"D:\wb-runtime\cur")
        cur_ver = os.path.normcase(real) if os.path.isdir(real) else ""
    except Exception:
        pass
    mode = (cfg.get("kill_client") or "all").lower()
    if mode == "off":
        clients = []
    elif mode == "stale" and cur_ver:
        clients = [p for p in clients if cur_ver not in os.path.normcase(pth(p))]

    relay_pids = []
    if cfg.get("kill_relay", "1") == "1":
        port = int(cfg.get("port", "8460"))
        # 中转活着就不动它（新挂件直接接管）——否则重启一次断一次
        if relay_healthy(port):
            log("中转在线（%d），保留不重启" % port)
        else:
            owner = port_owner(port)
            if owner and owner != me and owner not in mine:
                relay_pids = [owner]
    return widgets, clients, relay_pids, cur_ver, children, mine


# ------------------------------------------------------------------ 重拉客户端
def relaunch_client(cfg):
    exe = cfg.get("client_exe") or DEFAULTS["client_exe"]
    if not os.path.isfile(exe):
        # 兜底：versions 里最新的那个
        vs = r"D:\WorkBuddy\versions"
        try:
            cand = [d for d in os.listdir(vs)
                    if os.path.isfile(os.path.join(vs, d, "WorkBuddy-app.exe"))]
            cand.sort(key=lambda s: [int(x) for x in "".join(
                c if c.isdigit() else "." for c in s).split(".") if x])
            exe = os.path.join(vs, cand[-1], "WorkBuddy-app.exe")
        except Exception:
            log("x 找不到客户端 exe，跳过重拉")
            return False
    env = dict(os.environ)
    env.pop("ELECTRON_RUN_AS_NODE", None)
    base = 0x00000008 | 0x00000200 | 0x08000000          # DETACHED|NEW_GROUP|NO_WINDOW
    kw = dict(cwd=os.path.dirname(exe), env=env, close_fds=True,
              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
              stderr=subprocess.DEVNULL)
    # 挂件自己在 Job 里时 BREAKAWAY 会报 87（参数错误），降级重试
    for flags in (base | 0x01000000, base):
        try:
            subprocess.Popen([exe], creationflags=flags, **kw)
            log("已重新拉起客户端：%s" % exe)
            return True
        except OSError:
            continue
        except Exception as e:
            log("x 重拉客户端失败：%r" % e)
            return False
    log("x 重拉客户端失败：两种 creationflags 都被拒")
    return False


# ------------------------------------------------------------------ 主入口
_CFG = conf()


def run(reason="startup", dry=False, override=None):
    cfg = dict(_CFG)
    cfg.update(override or {})
    if cfg.get("enabled", "1") != "1" and not dry:
        log("enabled=0，跳过清场（%s）" % reason)
        return {"skipped": True}
    port = int(cfg.get("port", "8460"))
    w, c, r, cur, children, mine = pick(cfg)
    res = {"widgets": w, "clients": c, "relay": r, "cur": cur}

    if dry:
        print("client 档 = %s   cur = %s" % (cfg.get("kill_client"), cur))
        print("挂件旧实例 : %s" % (w or "无"))
        print("客户端根   : %s" % (c or "无"))
        print("端口 %d 占用: %s" % (port, r or "无"))
        for pid in w + c:
            print("   %6d  %s" % (pid, path_of(pid)))
        return res

    log("=" * 64)
    log("清场开始（%s）client=%s cur=%s" % (reason, cfg.get("kill_client"), cur))

    if cfg.get("kill_widget", "1") == "1" and w:
        for pid in w:
            kill_tree(pid, children, mine, graceful=False, tag="挂件旧实例")
    if c:
        for pid in c:
            kill_tree(pid, children, mine, graceful=True, tag="客户端")

    # 等客户端彻底没了（凭据文件不再被写回）
    end = time.time() + float(cfg.get("wait_seconds", "6"))
    while time.time() < end and any(alive(p, set(x for x, _, _ in snapshot())) for p in c):
        time.sleep(0.3)

    if cfg.get("kill_relay", "1") == "1" and not relay_healthy(port):
        owner = port_owner(port)
        if owner and owner not in mine:
            log("  端口 %d 仍被 pid=%d 占着，清掉" % (port, owner))
            kill_tree(owner, children, mine, graceful=False, tag="relay残留")
        elif port_open(port):
            log("  端口 %d 有人监听但查不到 owner（非 TCP？）" % port)
        end = time.time() + float(cfg.get("wait_seconds", "6"))
        while port_open(port) and time.time() < end:
            time.sleep(0.3)
        log("  端口 %d %s" % (port, "已释放" if not port_open(port) else "仍占用"))

    if cfg.get("relaunch_client", "1") == "1" and c:
        time.sleep(0.6)
        relaunch_client(cfg)
    res["killed"] = len(w) + len(c) + len(r)
    log("清场结束")
    return res


# ------------------------------------------------------------------ CLI
def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", "--dry-run", action="store_true", dest="dry")
    ap.add_argument("--client", choices=["off", "stale", "all"], default=None)
    ap.add_argument("--no-relaunch", action="store_true")
    ap.add_argument("--reason", default="manual")
    a = ap.parse_args()
    ov = {}
    if a.client:
        ov["kill_client"] = a.client
    if a.no_relaunch:
        ov["relaunch_client"] = "0"
    run(a.reason, dry=a.dry, override=ov, creationflags=0x08000000)
    return 0


if __name__ == "__main__":
    sys.exit(main())
