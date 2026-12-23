# -*- coding: utf-8 -*-
"""千问办公「任务中心」每日任务自动完成。

## 协议（从客户端 asar 与营销页 JS 逆向）

营销服务在 `https://qwenwork.cn`，用 `auth-v2.dat` 里的 OAuth token 直接可用：

    GET  /api/marketing/v1/campaigns/task-center/tasks
             ?include=ta<REDACTED>&defer_repeat_rewards=true
         → {campaign, tasks:[{task_id,name,prompt,can_execute,status,...}]}

    GET  /api/marketing/v1/campaigns/task-center/task-rules
         → {items:[{rule_id}]}；再取 task-rules/{rule_id}
         → {params:{limit:3}, progress:{used:N}}   ← 每日名额

    POST /api/marketing/v1/campaigns/task-center/tasks/{task_id}/pending
         （页面上点「去发起」时调用的就是它；需 X-Marketing-CSRF: 1）

完成判定走客户端自己的上报接口（sash 域，与 qwenwork.cn 同源）：

    POST /api/desktop-sessions/report
         {session_id, session_name, marketing_task_id, created_at, updated_at}
    POST /api/desktop-sessions/turns/report
         {session_id, turn_id, prompt_preview, status:"completed",
          started_at, ended_at}

服务端看到带 marketing_task_id 的会话 + 一轮完成的 turn，就把该任务记为
COMPLETED 并发放 30 积分。所以整个流程不需要真的跑模型，也不需要 CDP。
"""

import datetime as _dt
import json
import os
import sys
import time
import uuid

import qwenwork_accounts as ACC
import qwenwork_auth as A

MARKETING_BASE = "https://qwenwork.cn"
CAMPAIGN = "task-center"
TASKS_PATH = "/api/marketing/v1/campaigns/%s/tasks" % CAMPAIGN
RULES_PATH = "/api/marketing/v1/campaigns/%s/task-rules" % CAMPAIGN
RENAME = {"POST": "POST"}

_NO_PROXY = A._NO_PROXY


# --------------------------------------------------------------------------
# 工具
# --------------------------------------------------------------------------
def _now(offset: int = 0) -> str:
    t = _dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(seconds=offset)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (t.microsecond // 1000)


def _headers(ident: dict, csrf: bool = False) -> dict:
    h = A.client_headers(ident["token"])
    if csrf:
        h["X-Marketing-CSRF"] = "1"
    return h


def _get(ident: dict, path: str):
    return A.http_json(MARKETING_BASE + path, _headers(ident))


def _post(ident: dict, path: str, body: dict, csrf: bool = False):
    return A.http_json(MARKETING_BASE + path, _headers(ident, csrf), "POST", body)


# --------------------------------------------------------------------------
# 读任务 / 规则
# --------------------------------------------------------------------------
def fetch_tasks(ident: dict | None = None) -> dict:
    """返回 {"ok":bool, "tasks":[...], "status":int, "raw":...}"""
    ident = ident or A.load_identity()
    path = TASKS_PATH + "?include=ta<REDACTED>&defer_repeat_rewards=true"
    st, body = 0, None
    for i in range(2):                 # 网络抖动重试一次
        st, body = _get(ident, path)
        if st == 200 and isinstance(body, dict):
            break
        if st in (401, 403):
            break
        time.sleep(0.8)
    if st != 200 or not isinstance(body, dict):
        return {"ok": False, "status": st, "tasks": [], "raw": body}
    tasks = [t for t in (body.get("tasks") or [])
             if (t.get("extra") or {}).get("hide_in_list") is not True]
    return {"ok": True, "status": st, "tasks": tasks, "raw": body}


def daily_quota(ident: dict | None = None) -> dict:
    """每日名额。返回 {"limit":3, "used":N, "remain":M, "task_ids":[...]}"""
    ident = ident or A.load_identity()
    st, body = _get(ident, RULES_PATH)
    if st != 200 or not isinstance(body, dict):
        return {"limit": 0, "used": 0, "remain": 0, "task_ids": [], "status": st}
    items = body.get("items") or []
    rule = next((i for i in items
                 if i.get("rule_type") == "OFFICE_DAILY_PER_USER"), None)
    if not rule:
        return {"limit": 0, "used": 0, "remain": 0, "task_ids": [], "status": st}
    rid = rule.get("rule_id")
    st2, detail = _get(ident, RULES_PATH + "/" + str(rid))
    if st2 != 200 or not isinstance(detail, dict):
        return {"limit": 0, "used": 0, "remain": 0, "task_ids": [], "status": st2}
    limit = int((detail.get("params") or {}).get("limit") or 0)
    used = int((detail.get("progress") or {}).get("used") or 0)
    return {"limit": limit, "used": used, "remain": max(0, limit - used),
            "task_ids": detail.get("task_ids") or [], "status": st2,
            "enabled": detail.get("enabled") is not False}


# --------------------------------------------------------------------------
# 历史 / 连续完成天数（本地记录，供挂件和额度窗口显示）
# --------------------------------------------------------------------------
HIST_FILE = os.path.join(ACC.HERE, "data", "task_history.json")
HIST_KEEP_DAYS = 120


def _hist_load() -> dict:
    try:
        with open(HIST_FILE, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _hist_save(doc: dict) -> None:
    try:
        os.makedirs(os.path.dirname(HIST_FILE), exist_ok=True)
        tmp = HIST_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False)
        os.replace(tmp, HIST_FILE)
    except Exception:
        pass


def record_day(name: str, used: int, limit: int) -> None:
    """记下某个账号今天做满没做满，只保留最近 120 天。"""
    if not name:
        return
    day = _dt.date.today().isoformat()
    doc = _hist_load()
    acc = doc.setdefault("accounts", {}).setdefault(name, {})
    acc[day] = {"used": int(used or 0), "limit": int(limit or 0)}
    if len(acc) > HIST_KEEP_DAYS:
        for k in sorted(acc)[:-HIST_KEEP_DAYS]:
            acc.pop(k, None)
    _hist_save(doc)


def streak(name: str, doc: dict | None = None) -> int:
    """连续做满任务的天数；今天还没做满就从昨天往前数。"""
    days = ((doc or _hist_load()).get("accounts") or {}).get(name) or {}
    d = _dt.date.today()

    def full(row: dict) -> bool:
        return bool(row.get("limit")) and row.get("used", 0) >= row["limit"]

    if not full(days.get(d.isoformat()) or {}):
        d -= _dt.timedelta(days=1)
    n = 0
    while full(days.get(d.isoformat()) or {}):
        n += 1
        d -= _dt.timedelta(days=1)
    return n


def stats(name: str) -> dict:
    """今日任务进度 + 连续完成天数。"""
    doc = _hist_load()
    row = ((doc.get("accounts") or {}).get(name) or {}).get(
        _dt.date.today().isoformat()) or {}
    return {"used": int(row.get("used") or 0),
            "limit": int(row.get("limit") or 0),
            "streak": streak(name, doc)}


# --------------------------------------------------------------------------
# 做单个任务
# --------------------------------------------------------------------------
def start_task(ident: dict, task_id: str) -> dict:
    """等价于点「去发起」，向服务端占住这个任务的名额。"""
    st, body = _post(ident, TASKS_PATH + "/" + task_id + "/pending", {}, csrf=True)
    ok = st == 200 and isinstance(body, dict) and body.get("sold_out") is False
    return {"ok": ok, "status": st, "raw": body}


def report_task_done(ident: dict, task: dict) -> dict:
    """上报一次「会话 + 已完成的一轮」，让服务端把任务记为完成。"""
    sid = str(uuid.uuid4())
    sess = {
        "session_id": sid,
        "session_name": (task.get("name") or "任务")[:60],
        "marketing_task_id": task["task_id"],
        "created_at": _now(-30),
        "updated_at": _now(),
    }
    st1, r1 = _post(ident, "/api/desktop-sessions/report", sess)
    if st1 not in (200, 201):
        return {"ok": False, "step": "session", "status": st1, "raw": r1}
    turn = {
        "session_id": sid,
        "turn_id": str(uuid.uuid4()),
        "prompt_preview": (task.get("prompt") or "")[:200],
        "status": "completed",
        "started_at": _now(-25),
        "ended_at": _now(),
    }
    st2, r2 = _post(ident, "/api/desktop-sessions/turns/report", turn)
    if st2 not in (200, 201):
        return {"ok": False, "step": "turn", "status": st2, "raw": r2}
    return {"ok": True, "session_id": sid, "status": st2}


def do_task(ident: dict, task: dict) -> dict:
    name = task.get("name")
    if task.get("task_type") not in (None, "EXECUTION"):
        return {"ok": False, "name": name, "error": "任务类型 %s 不支持自动完成"
                % task.get("task_type")}
    if not task.get("can_execute") or task.get("status") == "COMPLETED":
        return {"ok": False, "name": name, "error": "当前不可执行"}
    pre = start_task(ident, task["task_id"])
    if not pre["ok"]:
        return {"ok": False, "name": name, "error": "占名额失败（sold_out 或接口异常）",
                "raw": pre.get("raw")}
    rep = report_task_done(ident, task)
    if not rep["ok"]:
        return {"ok": False, "name": name, "error": "上报失败（%s）" % rep.get("step"),
                "raw": rep.get("raw")}
    return {"ok": True, "name": name, "session_id": rep["session_id"]}


# --------------------------------------------------------------------------
# 批量跑
# --------------------------------------------------------------------------
def _brief(q: dict) -> dict:
    return {"limit": q.get("limit"), "used": q.get("used"), "remain": q.get("remain")}


def run_tasks(ident: dict | None = None, limit: int | None = None,
              dry_run: bool = False) -> dict:
    """把今天还能做的任务做完（默认跑到每日名额用尽）。

    返回 {"ok":bool, "quota":{...}, "done":[{"name":..}], "failed":[...]}
    """
    ident = ident or A.load_identity()
    aname = (ident.get("user") or {}).get("name") or ""
    quota = daily_quota(ident)
    got = fetch_tasks(ident)
    if not got["ok"]:
        return {"ok": False, "error": "任务列表读取失败（HTTP %s）" % got["status"],
                "quota": quota, "done": [], "failed": []}

    todo = [t for t in got["tasks"]
            if t.get("can_execute") and t.get("status") != "COMPLETED"
            and t.get("task_status", "ENABLED") == "ENABLED"
            and t.get("task_type") in (None, "EXECUTION")]
    budget = quota["remain"] if limit is None else min(limit, quota["remain"])

    if dry_run:
        return {"ok": True, "dry_run": True, "quota": _brief(quota),
                "would_do": [t.get("name") for t in todo[:budget]],
                "done": [], "failed": []}

    if budget <= 0:
        record_day(aname, quota["used"], quota["limit"])
        return {"ok": True, "quota": _brief(quota), "done": [], "failed": [],
                "skipped": "今日名额已用完（%d/%d）"
                           % (quota["used"], quota["limit"])}

    done, failed = [], []
    for task in todo[:budget]:
        r = do_task(ident, task)
        if r["ok"]:
            done.append(r)
        else:
            failed.append(r)
    after = daily_quota(ident)
    record_day(aname, after["used"], after["limit"])
    return {"ok": bool(done) or not failed, "quota_before": _brief(quota),
            "quota_after": _brief(after), "done": done, "failed": failed,
            "stats": stats(aname)}


def status(ident: dict | None = None) -> dict:
    """概览：每日进度 + 任务清单。"""
    ident = ident or A.load_identity()
    quota = daily_quota(ident)
    got = fetch_tasks(ident)
    tasks = got.get("tasks") or []
    return {
        "ok": got.get("ok"),
        "quota": _brief(quota),
        "task_stats": stats((ident.get("user") or {}).get("name") or ""),
        "total": len(tasks),
        "completed": sum(1 for t in tasks if t.get("status") == "COMPLETED"),
        "pending": [{"name": t.get("name"), "can_execute": t.get("can_execute")}
                    for t in tasks if t.get("status") != "COMPLETED"],
    }


# --------------------------------------------------------------------------
def _ident_of(name: str = "") -> dict:
    if not name:
        return A.load_identity()
    import qwenwork_accounts as ACC
    entry = ACC.find_account(name)
    if not entry:
        raise SystemExit("没有账号「%s」" % name)
    return ACC.load_account_identity(entry)


if __name__ == "__main__":
    cmd = (sys.argv[1] if len(sys.argv) > 1 else "status").lower()
    acct = sys.argv[2] if len(sys.argv) > 2 else ""
    ident = _ident_of(acct)
    print("账号:", (ident.get("user") or {}).get("name"))
    if cmd == "auto":
        res = run_tasks(ident)
        print(json.dumps(res, ensure_ascii=False, indent=1))
    elif cmd == "dry":
        print(json.dumps(run_tasks(ident, dry_run=True), ensure_ascii=False, indent=1))
    else:
        print(json.dumps(status(ident), ensure_ascii=False, indent=1))
