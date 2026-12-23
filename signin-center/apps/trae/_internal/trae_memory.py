# -*- coding: utf-8 -*-
"""额度/挂件的联网策略：只有本地记忆显示「今天未签到」才允许联网。

规则：
  - 本地 accounts.json 里某个账号 last_run_at 是今天且 last_result=OK → 已签，绝不联网
  - 否则视为未签 → 允许联网签到一次，成功后写回本地记忆
"""
import json
import pathlib
import sys

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(HERE))

import trae_api as API  # noqa: E402


def is_signed_today(entry: dict) -> bool:
    """本地记忆：今天是否签到成功过。"""
    last = str(entry.get("last_run_at") or "")
    today = __import__("time").strftime("%Y-%m-%d")
    return (last.startswith(today) and
            str(entry.get("last_result") or "").upper() == "OK")


def all_signed_today() -> bool:
    accs = API.load_registry().get("accounts", [])
    return bool(accs) and all(is_signed_today(e) for e in accs)


def unsigned_names() -> list:
    return [str(e.get("name") or "") for e in API.load_registry().get("accounts", [])
            if not is_signed_today(e)]


def mark_signed(name: str, ok: bool = True) -> None:
    API.update_entry(name, last_run_at=__import__("time").strftime("%Y-%m-%d %H:%M:%S"),
                     last_result="OK" if ok else "ERROR")


def mark_unsigned(name: str) -> None:
    API.update_entry(name, last_run_at="", last_result="")


if __name__ == "__main__":
    print(json.dumps({"signed_today": all_signed_today(),
                      "unsigned": unsigned_names()}, ensure_ascii=False, indent=1))
