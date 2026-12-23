# -*- coding: utf-8 -*-
"""挂件启动钩子（对齐 WorkBuddy 的 wb_hook.py）。

入口脚本在 GUI 启动前调用 on_widget_start()，退出后 on_widget_exit()。
只做三件事，不动 UI：

1. 账号清单兜底：accounts.json 不存在/为空时，把客户端当前登录账号自动 bind 成 main。
2. 凭据体检：逐个账号看剩余天数，写 logs/hook.log；快到期的不在这里刷（留给挂件定时器）。
3. 清理过期临时文件（accounts/_exchange_success.json 等调试残留）。

日志：logs/hook.log
手动自检：python _internal/trae_hook.py --sync
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import time

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(HERE))

import trae_api as API  # noqa: E402

LOG_PATH = API.LOGS / "hook.log"


def log(msg: str) -> None:
    try:
        API.LOGS.mkdir(parents=True, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def ensure_registry() -> str:
    """没有账号时，自动把客户端当前登录的账号收进来。返回说明文本。"""
    names = API.account_names()
    if names:
        return "账号清单就绪：%d 个（%s）" % (len(names), ", ".join(names))
    try:
        import trae_accounts as A
        e = A.bind("main", force=True)
        return "自动绑定当前账号：main（user_id=%s）" % e.get("user_id")
    except Exception as exc:
        return "自动绑定失败：%s（请先登录 TRAE）" % exc


def credentials_report() -> str:
    parts = []
    for n in API.account_names():
        try:
            left = API.days_left(n)
            parts.append("%s=%.1f天" % (n, left) if left >= 0 else "%s=未知" % n)
        except Exception as exc:
            parts.append("%s=异常(%s)" % (n, exc))
    return "凭据剩余：" + (", ".join(parts) or "无")


def cleanup() -> None:
    for name in ("_exchange_success.json", ".tmp-fetch.json"):
        p = API.ACCOUNTS / name
        try:
            if p.exists():
                p.unlink()
        except Exception:
            pass


def on_widget_start() -> None:
    log("挂件启动")
    log(ensure_registry())
    log(credentials_report())
    cleanup()


def on_widget_exit() -> None:
    log("挂件退出")


def sync() -> dict:
    on_widget_start()
    return {"accounts": API.account_names(),
            "active": API.load_registry().get("active"),
            "days_left": {n: round(API.days_left(n), 2) for n in API.account_names()}}


if __name__ == "__main__":
    if "--sync" in sys.argv:
        print(json.dumps(sync(), ensure_ascii=False, indent=1))
    else:
        on_widget_start()
        print("hook 已执行，日志：%s" % LOG_PATH)
