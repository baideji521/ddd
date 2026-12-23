#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""助手等待脚本（Ha 定版 2026-12-20 21:29）

内置命令最高超时 120 秒，挂不住。所以不用内置命令等，
用 Python 跑这个脚本等，调用时把工具超时加满。

用法（1号 a01，其它助手换自己的 id）:
    python D:\\签到中心\\mcp-relay\\wait.py a01 --timeout 86400

行为:
    - 阻塞盯 inbox-ai\\<id> 队列，有任务立刻领走（移到 processing-ai\\<id>），
      把任务 JSON 打到 stdout 后退出。输出就是任务，照着做。
    - 没任务就一直挂着，不输出、不转圈，模型零呼叫。
    - 超时（默认 86400 秒）输出 {"timeout": true} 退出，立刻原样再跑一遍。
    - 进等待时刷一次 assistants.json 的 last_seen，之后冻结=挂住的证据。
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.abspath(__file__))


def touch_last_seen(assistant_id):
    path = os.path.join(BASE, "assistants.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        for a in data.get("assistants", []):
            if a.get("id") == assistant_id:
                a["last_seen"] = now
                a["status"] = "idle"
        tmp = path + ".tmp-wait"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:
        pass  # 刷不上不影响等待


def claim_one(inbox, processing):
    try:
        names = [n for n in os.listdir(inbox) if n.endswith(".json")]
    except FileNotFoundError:
        return None
    if not names:
        return None
    names.sort(key=lambda n: os.path.getmtime(os.path.join(inbox, n)))
    os.makedirs(processing, exist_ok=True)
    for name in names:
        src = os.path.join(inbox, name)
        dst = os.path.join(processing, name)
        try:
            os.rename(src, dst)  # 原子领单，抢不到就跳过
        except OSError:
            continue
        with open(dst, encoding="utf-8-sig") as f:
            return f.read()
    return None


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser()
    p.add_argument("assistant_id")
    p.add_argument("--timeout", type=float, default=86400,
                   help="等待秒数，默认 86400（24小时）")
    args = p.parse_args()

    inbox = os.path.join(BASE, "inbox-ai", args.assistant_id)
    processing = os.path.join(BASE, "processing-ai", args.assistant_id)
    os.makedirs(inbox, exist_ok=True)
    touch_last_seen(args.assistant_id)

    deadline = time.monotonic() + args.timeout
    while True:
        task = claim_one(inbox, processing)
        if task is not None:
            print(task)
            return 0
        if time.monotonic() >= deadline:
            print(json.dumps({"timeout": True, "assistant_id": args.assistant_id}))
            return 0
        time.sleep(0.5)


if __name__ == "__main__":
    sys.exit(main())
