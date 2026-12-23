# -*- coding: utf-8 -*-
"""网页 AI 专门窗口核心逻辑（无 Qt，可单测）。"""
import json
import os
import re
import time
import uuid

HUB = r"D:\签到中心"
INBOX = os.path.join(HUB, "mcp-relay", "inbox")
OUTBOX = os.path.join(HUB, "mcp-relay", "outbox")
HEARTBEAT = os.path.join(HUB, "mcp-relay", "heartbeat.json")
MANUAL = os.path.join(HUB, "网页AI说明书_签到中心任务单.md")
LOG_FILE = os.path.join(HUB, "data", "webai_chat.jsonl")
MAX_LOOPS = 10
FENCE = chr(96) * 3

DANGER_WORDS = (
    "delete", "remove", "rmdir", "format", "shutdown", "restart", "taskkill",
    "删", "清空", "关机", "重启", "付款", "充值", "转账", "密码", "密钥",
    "rm -rf", "del ", "erase", "drop table",
)


def extract_task(text):
    if not text:
        return None
    pattern = FENCE + r"(?:json)?\s*(\{.*?\})\s*" + FENCE
    for block in re.findall(pattern, text, re.S):
        try:
            obj = json.loads(block)
        except Exception:
            continue
        if isinstance(obj, dict) and obj.get("type"):
            return obj
    t = text.strip()
    if t.startswith("{") and t.endswith("}"):
        try:
            obj = json.loads(t)
            if isinstance(obj, dict) and obj.get("type"):
                return obj
        except Exception:
            pass
    return None


def is_dangerous(task):
    if not isinstance(task, dict):
        return True
    if task.get("type") == "file" and str(task.get("op", "")).lower() in ("delete", "remove"):
        return True
    blob = json.dumps(task, ensure_ascii=False).lower()
    return any(w in blob for w in DANGER_WORDS)


def submit_task(task, timeout_s=180, poll_s=0.5, inbox=INBOX, outbox=OUTBOX):
    task = dict(task)
    if not task.get("id"):
        task["id"] = "webai-" + uuid.uuid4().hex[:8]
    name = re.sub(r"[^A-Za-z0-9_.-]", "_", str(task["id"])) + ".json"
    os.makedirs(inbox, exist_ok=True)
    with open(os.path.join(inbox, name), "w", encoding="utf-8") as f:
        json.dump(task, f, ensure_ascii=False)
    receipt_path = os.path.join(outbox, name[:-5] + ".result.json")
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if os.path.exists(receipt_path):
            try:
                with open(receipt_path, encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        time.sleep(poll_s)
    return {"ok": False, "error": "等回执超时 %ss" % timeout_s, "task": task}


def hub_green():
    try:
        with open(HEARTBEAT, encoding="utf-8") as f:
            return bool(json.load(f).get("green"))
    except Exception:
        return False


def bridge_ports_open():
    import socket
    open_ports = []
    for p in range(17601, 17611):
        s = socket.socket()
        s.settimeout(0.2)
        if s.connect_ex(("127.0.0.1", p)) == 0:
            open_ports.append(p)
        s.close()
    return open_ports


def log_event(kind, text, log_file=LOG_FILE):
    try:
        os.makedirs(os.path.dirname(log_file), exist_ok=True)
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(
                {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind, "text": text},
                ensure_ascii=False) + "\n")
    except Exception:
        pass


def load_history(limit=100, log_file=LOG_FILE):
    rows = []
    try:
        with open(log_file, encoding="utf-8") as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except Exception:
                    pass
    except Exception:
        pass
    return rows[-limit:]


def run_loop(first_message, send_to_ai, on_event, confirm_dangerous,
             max_loops=MAX_LOOPS, submit=submit_task, should_stop=lambda: False):
    message = first_message
    reply = ""
    for _i in range(max_loops):
        if should_stop():
            on_event("system", "已停止。")
            break
        reply = send_to_ai(message) or ""
        on_event("ai", reply)
        task = extract_task(reply)
        if not task:
            break
        on_event("task", json.dumps(task, ensure_ascii=False, indent=2))
        if is_dangerous(task) and not confirm_dangerous(task):
            on_event("system", "危险任务单，Ha 没确认，已跳过不执行。")
            message = "【回执】这张任务单涉及危险动作，Ha 没有确认，未执行。请换个安全做法或先向 Ha 说明。"
            continue
        receipt = submit(task)
        on_event("receipt", json.dumps(receipt, ensure_ascii=False, indent=2)[:4000])
        if should_stop():
            on_event("system", "已停止（回执已拿到，未再发回）。")
            break
        message = ("【签到中心回执】\n" + FENCE + "json\n"
                   + json.dumps(receipt, ensure_ascii=False)[:6000]
                   + "\n" + FENCE + "\n看回执决定下一步：还要干活就出下一张任务单（换新 id），"
                     "干完了就直接用人话汇报，不要再出任务单。")
    else:
        on_event("system", "已达循环上限 %d 轮，停下等 Ha。" % max_loops)
    return reply
