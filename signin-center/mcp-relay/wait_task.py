#!/usr/bin/env python3
# 真等待 (Ha定 2026-12-22): 没任务就无限挂住静默等, 除非这边发任务.
# 不用 MCP wait_task 短超时回 PENDING/waiting 刷话; 本脚本在 Python 接口里
# 无限时阻塞, 只在真任务/停单到达时输出一行 JSON 并退出. 断线自动重连续挂.
# 用法: python wait_task.py a01
import socket, json, sys, threading, time

AID = sys.argv[1] if len(sys.argv) > 1 else "a01"
HOST, PORT = "127.0.0.1", 17878

def hang_once():
    """挂一次连接; 收到任务返回 dict, 被踢返回 kicked dict, 断线返回 None."""
    s = socket.create_connection((HOST, PORT))  # 连接本身不设超时
    s.settimeout(None)  # 无限等待, 永不超时返回
    f = s.makefile("r", encoding="utf-8", newline="\n")
    stop_hb = threading.Event()
    def heartbeat():
        while not stop_hb.wait(10):
            try:
                s.sendall((json.dumps({"op": "heartbeat", "aid": AID, "src": "hang"}) + "\n").encode())
            except OSError:
                return
    threading.Thread(target=heartbeat, daemon=True).start()
    try:
        s.sendall((json.dumps({"op": "register", "aid": AID, "src": "hang"}) + "\n").encode())
        for line in f:  # 阻塞读, 没任务就一直挂着, 不输出任何东西
            line = line.strip()
            if not line:
                continue
            try:
                m = json.loads(line)
            except ValueError:
                continue
            op = m.get("op")
            if op in ("registered", "heartbeat_ack", "waiting"):
                continue  # 已挂住, 静默继续等, 不回模型
            if op == "kicked":
                return {"ok": False, "code": "STOPPED", "kicked": True, "assistant_id": AID,
                        "error": m.get("error", "STOPPED: 编号已被新连接认领, 立刻停手"),
                        "next": "立刻停手: 不许再挂抢编号, 不许再调手脚工具, 等Ha新指令"}
            if op == "task" and m.get("task"):
                task = m["task"]
                if task.get("type") == "stop_instruction":
                    nxt = ("STOP指令: 先ack_task(id=%s, assistant_id=%s); 立刻停手不许再调手脚工具; "
                           "旧任务complete_task(ok=false, evidence={stopped:true})回报; 然后立刻再跑 "
                           "python wait_task.py %s 无限挂住等新指令. 不许自己clear_stop"
                           % (task.get("id"), AID, AID))
                    return {"ok": True, "task": task, "ack_required": True, "stopped": True, "next": nxt}
                return {"ok": True, "task": task, "ack_required": True,
                        "next": ("先立刻ack_task(id=任务id, assistant_id=%s)确认收到, 再执行; "
                                 "做完complete_task带证据回报, 然后立刻再跑 python wait_task.py %s "
                                 "无限挂住等下一单, 禁止输出完成闲话" % (AID, AID))}
        return None  # 连接被关 -> 外层重连续挂
    finally:
        stop_hb.set()
        try:
            s.close()
        except OSError:
            pass

def main():
    backoff = 1
    while True:  # 无限续挂: broker重启/断线都不回模型, 重连后继续等
        try:
            r = hang_once()
        except OSError:
            r = None
        if r is not None:
            print(json.dumps(r, ensure_ascii=False), flush=True)
            return 3 if r.get("kicked") else 0
        time.sleep(backoff)
        backoff = min(backoff * 2, 5)

if __name__ == "__main__":
    sys.exit(main())
