# -*- coding: utf-8 -*-
"""日志写入 + 保留期管理（默认 3 天）。

## 为什么需要

relay.log / req.jsonl 只增不减，跑几天就几十 MB，而且还找不到
「昨天那次断连」到底是哪条。所以要：

  1. 按天分文件：relay-2026-12-11.log、req-2026-12-11.jsonl
  2. 超过保留期（默认 3 天）的自动删掉
  3. 单个文件超限（默认 32MB）时切一个 .1 后缀，避免一天写爆

## 为什么不直接用 logging.handlers.TimedRotatingFileHandler

- req.jsonl 是结构化一行一条，需要原子追加（多线程并发写）
- 文件名要能直接用日期 grep（`logs/req-2026-12-11.jsonl`）
- 保留期要能按环境变量调（TRAE_LOG_KEEP_DAYS）

自己实现更简单可控，也没有依赖。
"""
from __future__ import annotations

import os
import pathlib
import threading
import time

_LOCK = threading.Lock()

# 2026-12-18: 日志时间统一走北京时间(UTC+8)。
# 原因：Windows 上 Python 的 localtime 取自「进程启动时的系统时区快照」，
# 12-16 系统时区被临时改成 UTC-5、TRAE 中转正好那刻启动，把美东锁死在内存里；
# 后来系统改回 UTC+8，但已启动的进程不更新，日志比北京时间慢 13 小时。
# 这里不依赖系统时区，直接用 UTC+8 固定偏移算本地时间。
_BJ_OFFSET = 8 * 3600


def bj_time(t: float | None = None) -> time.struct_time:
    """把时间戳转成北京时间(UTC+8)的 struct_time，忽略系统时区。"""
    return time.gmtime((time.time() if t is None else t) + _BJ_OFFSET)


def bj_str(fmt: str, t: float | None = None) -> str:
    """按北京时间格式化，等价 time.strftime(fmt, bj_time(t))。"""
    return time.strftime(fmt, bj_time(t))


def bj_strptime(s: str, fmt: str) -> float:
    """把「北京时间的日期串」还原成时间戳（用于保留期比较）。"""
    return time.mktime(time.strptime(s, fmt)) - time.timezone + _BJ_OFFSET

DEFAULT_KEEP_DAYS = 3
DEFAULT_MAX_BYTES = 32 * 1024 * 1024      # 单文件 32MB 切分


def keep_days() -> int:
    try:
        v = int(os.environ.get("TRAE_LOG_KEEP_DAYS", "") or DEFAULT_KEEP_DAYS)
    except (TypeError, ValueError):
        v = DEFAULT_KEEP_DAYS
    return max(1, v)


def max_bytes() -> int:
    try:
        v = int(os.environ.get("TRAE_LOG_MAX_BYTES", "") or DEFAULT_MAX_BYTES)
    except (TypeError, ValueError):
        v = DEFAULT_MAX_BYTES
    return max(64 * 1024, v)


def dated_path(logs_dir: pathlib.Path, stem: str, suffix: str,
               when: float | None = None) -> pathlib.Path:
    """按天命名：<stem>-YYYY-MM-DD<suffix>。

    stem 里不带扩展名（relay / req / inbound）。
    """
    day = bj_str("%Y-%m-%d", when or time.time())
    return pathlib.Path(logs_dir) / ("%s-%s%s" % (stem, day, suffix))


def _rotate_if_big(path: pathlib.Path) -> None:
    """单文件超过上限就改成 .1（旧 .1 直接覆盖）。"""
    try:
        if path.stat().st_size < max_bytes():
            return
    except OSError:
        return
    try:
        bak = path.with_name(path.name + ".1")
        if bak.exists():
            bak.unlink()
        path.rename(bak)
    except OSError:
        pass


def append_line(logs_dir: pathlib.Path, stem: str, suffix: str,
                line: str) -> None:
    """原子追加一行（自动按天分文件 + 超限切分 + 顺便清过期）。"""
    p = dated_path(logs_dir, stem, suffix)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK:
            # 写入前先看是否已超限；写完再查一次，
            # 保证「单次写入就超限」的情况也能切走。
            _rotate_if_big(p)
            with open(p, "a", encoding="utf-8") as f:
                f.write(line.rstrip("\n") + "\n")
            _rotate_if_big(p)
    except Exception:
        pass


def purge(logs_dir: pathlib.Path, keep: int | None = None) -> list:
    """删除超过保留期的按天日志，返回删掉的文件名。

    keep=3 表示「保留今天 + 前 2 天」，共 3 个自然日。
    即 cutoff = 今天 00:00 - (keep-1) 天，文件日期早于 cutoff 才删。

    只动本模块命名的文件（<stem>-YYYY-MM-DD.<ext>），
    不碰用户的其他文件。
    """
    keep = keep_days() if keep is None else max(1, keep)
    # 今天 00:00 的时间戳，再往前推 keep-1 天 = 最早保留日
    today0 = bj_strptime(bj_str("%Y-%m-%d"), "%Y-%m-%d")
    cutoff = today0 - (keep - 1) * 86400
    removed = []
    d = pathlib.Path(logs_dir)
    if not d.is_dir():
        return removed
    try:
        entries = list(d.iterdir())
    except OSError:
        return removed
    for f in entries:
        if not f.is_file():
            continue
        name = f.name
        # 只处理带日期后缀的：xxx-YYYY-MM-DD.ext 或 .ext.1
        base = name
        if base.endswith(".1"):
            base = base[:-2]
        core, dot, ext = base.rpartition(".")
        if not dot or not core:
            continue
        day = core[-10:]
        if len(day) != 10 or day[4] != "-" or day[7] != "-":
            continue
        try:
            ts = bj_strptime(day, "%Y-%m-%d")
        except ValueError:
            continue
        if ts < cutoff:
            try:
                f.unlink()
                removed.append(name)
            except OSError:
                pass
    return removed


def stats(logs_dir: pathlib.Path) -> dict:
    """当前日志占用情况，给 /healthz 和诊断用。"""
    d = pathlib.Path(logs_dir)
    out = {"files": 0, "bytes": 0, "keep_days": keep_days(),
           "oldest": "", "newest": ""}
    if not d.is_dir():
        return out
    oldest = newest = ""
    for f in d.iterdir():
        if not f.is_file():
            continue
        try:
            st = f.stat()
        except OSError:
            continue
        out["files"] += 1
        out["bytes"] += st.st_size
        t = bj_str("%Y-%m-%d %H:%M", st.st_mtime)
        if not oldest or t < oldest:
            oldest = t
        if not newest or t > newest:
            newest = t
    out["oldest"] = oldest
    out["newest"] = newest
    return out
