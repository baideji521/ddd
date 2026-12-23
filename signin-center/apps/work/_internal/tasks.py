# -*- coding: utf-8 -*-
"""查询账号成长中心任务列表，输出一行 JSON。

只读取 signin.py 已绑定的凭据快照并调用只读接口，不修改任何账号配置。
用法：python tasks.py <账号名>
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import signin  # noqa: E402


def query(name):
    try:
        entry = signin.find_account(name)
        session = signin.load_session_retry(signin.credential_path(entry))
        signin._validate_session(session)
        session = signin.resolve_session(session)
        headers = signin.build_headers(session)
        endpoint = ((session.get("auth") or {}).get("endpoint") or
                    signin.DEFAULT_ENDPOINT).rstrip("/")
        code, body = signin.get(endpoint + "/v2/activity/growth/tasks", headers)
        if code != 200 or not isinstance(body, dict):
            return {"result": "ERROR", "report": "任务查询失败（HTTP %s）" % code}
        tasks = ((body.get("data") or {}).get("tasks")) or []
        rows = []
        for t in tasks:
            progress = t.get("progress") or {}
            rows.append({
                "code": t.get("task_code", ""),
                "title": t.get("title", t.get("task_code", "")),
                "status": t.get("accept_status", ""),
                "current": progress.get("current", 0),
                "target": progress.get("target", 1),
                "locked": bool(t.get("locked")),
            })
        return {"result": "TASKS", "tasks": rows}
    except Exception as exc:
        return {"result": "ERROR", "report": "%s: %s" % (type(exc).__name__, exc)}


if __name__ == "__main__":
    name = sys.argv[1] if len(sys.argv) > 1 else ""
    print(json.dumps(query(name)))
