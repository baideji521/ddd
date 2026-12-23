# -*- coding: utf-8 -*-
"""实时把「配置模型」的选择同步进 Cherry Studio（对齐 WorkBuddy 的 _fast_watch）。

WorkBuddy 的做法：models.json 一变就同步，2 秒粒度。
这里同理——model_state.json 由「配置模型」窗口写入，改完 2 秒内就落到
Cherry Studio 的 user_provider / user_model，不需要重启挂件、也不用再点一次保存。

线程是 daemon，挂件退出自动结束。
"""
from __future__ import annotations

import pathlib
import sys
import threading
import time

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(HERE))

import trae_api as API  # noqa: E402
import install_opencode as IO  # noqa: E402

STATE = API.ACCOUNTS / "model_state.json"
PORT = 8480
_watch_stop = threading.Event()
_started = False
_lock = threading.Lock()


def _sig() -> tuple:
    """状态文件签名：mtime + size（秒级 mtime 可能相同，必须带 size）。"""
    try:
        st = STATE.stat()
        return (st.st_mtime, st.st_size)
    except Exception:
        return (0.0, 0)


def log(msg: str) -> None:
    try:
        API.LOGS.mkdir(parents=True, exist_ok=True)
        with open(API.LOGS / "hook.log", "a", encoding="utf-8") as f:
            f.write("%s [sync] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def sync_once() -> dict:
    """同步前先把客户端的真实信息（倍率/上下文/档位）重读一遍。"""
    try:
        import trae_modelinfo as MI
        MI.save()
    except Exception as exc:
        log("读模型信息失败：%r" % (exc,))
    return IO.install(PORT)


def _db_sig():
    """客户端模型信息的**内容**签名。

    不能用 state.vscdb 的 mtime：客户端一直在写这个库（会话、UI 状态都存里面），
    mtime 每分钟都在变，会导致同步被无意义地频繁触发。
    改成对模型列表做稳定摘要，只有真的变了才动。

    注意用 hashlib 而不是内置 hash()：内置 hash 每进程随机加盐，
    重启后同一份数据会算出不同值，白白触发一次同步。
    """
    try:
        import hashlib
        import trae_modelinfo as MI
        m = MI.read(force=True)
        if not m:
            return (0, "")
        parts = sorted(
            (k, v.get("rate"), v.get("ctx"),
             ",".join(v.get("levels") or ()))
            for k, v in m.items())
        raw = repr(parts).encode("utf-8")
        return (len(m), hashlib.md5(raw).hexdigest())
    except Exception:
        return (0, "")


def _watch() -> None:
    """（2026-12-15 停用）原本 2 秒看一次签名，变了就自动同步到 Cherry。

    现在自动同步已关：只在点「配置模型 → 保存并同步」时才推。
    保留函数体与 start() 接口，直接 return 方便以后重新开启。
    """
    log("自动同步已停用：只有点「保存并同步」才会同步客户端")
    return


def start() -> bool:
    """幂等启动后台同步线程。"""
    global _started
    with _lock:
        if _started:
            return True
        _watch_stop.clear()
        t = threading.Thread(target=_watch, name="trae-sync-watch", daemon=True)
        t.start()
        _started = True
        return True


def stop() -> None:
    global _started
    with _lock:
        _watch_stop.set()
        _started = False


if __name__ == "__main__":
    import json
    if "--once" in sys.argv:
        print(json.dumps(sync_once(), ensure_ascii=False, indent=1))
    else:
        start()
        while True:
            time.sleep(1)
