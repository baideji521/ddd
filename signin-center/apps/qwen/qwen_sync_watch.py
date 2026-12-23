# -*- coding: utf-8 -*-
"""账号表 / 轮询池一变，就把千问的 provider 自动同步进 Cherry Studio。

和 TRAE 的 trae_sync_watch 同一个思路：不轮询网络，只看文件签名
（accounts/qwen-accounts.json + data/pool_config.json），变了才动，3 秒粒度。

为什么需要它：千问的 provider 是「一账号一个 qw_*」。登录新号、删号、
改轮询池之后，Cherry 里的模型必须跟着变，否则会出现「客户端能用的号，
Cherry 里没有对应 provider」。
"""
from __future__ import annotations

import os
import threading

import install_opencode as IO
import qwenwork_accounts as ACC
import qwenwork_pool as POOL

_stop = threading.Event()
_started = False
_lock = threading.Lock()


def _sig():
    out = []
    for p in (ACC.REGISTRY, POOL.CONFIG_PATH):
        try:
            st = os.stat(p)
            out.append((st.st_mtime, st.st_size))
        except OSError:
            out.append((0.0, 0))
    return tuple(out)


def sync_once() -> dict:
    """重同步全部账号 + 轮询池。"""
    r = IO.install_all()
    try:
        IO.sync_pool()
    except Exception:
        pass
    return r


def _watch():
    """（2026-12-15 停用）原本 3 秒看一次账号表/池配置，变了就自动同步。

    现在自动同步已关：只在「配置模型 → 保存并同步」时才推。
    保留函数体与 start() 接口，直接 return 方便以后重新开启。
    """
    return


def start() -> bool:
    """幂等启动后台同步线程（找不到 Cherry 引擎就不启动）。"""
    global _started
    with _lock:
        if _started:
            return True
        if IO._cherry() is None:
            return False
        _stop.clear()
        threading.Thread(target=_watch, name="qwen-cherry-watch",
                         daemon=True).start()
        _started = True
        return True


def stop() -> None:
    global _started
    with _lock:
        _stop.set()
        _started = False