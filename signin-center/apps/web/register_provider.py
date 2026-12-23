# -*- coding: utf-8 -*-
"""把 web-chatgpt 网页中转注册进 Cherry Studio（走 cherry_sync，安全备份+事务）。"""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
HUB = os.path.normpath(os.path.join(HERE, "..", "..", "hub"))
sys.path.insert(0, HUB)
import cherry_sync as cs

PROVIDERS = {
    "web-chatgpt": {
        "name": "网页AI·ChatGPT (web-relay)",
        "presetProviderId": "opencode",   # 让 Cherry 发 x-opencode-session（会话隔离关键）
        "options": {
            "baseURL": "http://127.0.0.1:8461/v1",
            "apiKey": "<REDACTED>",     # 中转不校验 key，占位即可
        },
        "models": {
            "web-chatgpt": {
                "name": "ChatGPT 网页版 (逐字流式)",
                "tool_call": False,
                "attachment": False,
                "reasoning": False,
                "limit": {"context": 128000, "output": 8192},
            },
        },
    },
}

def main():
    print("db:", cs.db_path())
    print("cherry running:", cs.cherry_running())
    rep = cs.sync(PROVIDERS, kind="web", port=8461)
    print("RESULT:", rep.get("status") or rep.get("skipped") or "ok")
    print("providers:", rep.get("providers"))
    if rep.get("backup"):
        print("backup:", rep["backup"])
    if rep.get("error"):
        print("ERROR:", rep["error"])

if __name__ == "__main__":
    main()
