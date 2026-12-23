# -*- coding: utf-8 -*-
"""编号智能体名册: 每个号 在等(闲)/忙(领了什么多久)/没连 + 最后活动。
用法(PC): python D:\\签到中心\\mcp-relay\\agents_status.py [--json]
云端: node ~/workspace/signin-hub/cloud-cmd.mjs '{"kind":"python","code":"import subprocess;print(subprocess.check_output([\"python\",r\"D:\\签到中心\\mcp-relay\\agents_status.py\"],text=True,errors=\"ignore\"))"}'
"""
import sqlite3, json, socket, os, re, sys, datetime

DB = r"C:\Users\Administrator\AppData\Roaming\CherryStudio\Data\cherrystudio.sqlite"
AJ = r"D:\签到中心\mcp-relay\assistants.json"
CN = {"一":1,"二":2,"三":3,"四":4,"五":5,"六":6,"七":7,"八":8,"九":9,"十":10}
PAT = re.compile(r"^([一二三四五六七八九十]|\d{1,2})\s*号$")

def broker():
    s = socket.create_connection(("127.0.0.1", 17878), timeout=5)
    s.sendall(b'{"op":"status"}\n'); d = b""
    while b"\n" not in d:
        c = s.recv(65536)
        if not c: break
        d += c
    s.close(); return json.loads(d)

def ts(ms):
    if not ms: return "-"
    return datetime.datetime.fromtimestamp(ms/1000).strftime("%m-%d %H:%M:%S")

def main():
    st = broker()
    waiters, queues, claimed = st.get("waiters", {}), st.get("queues", {}), st.get("claimed", [])
    conns = st.get("connections", {})
    stopped, suspended = st.get("stopped", {}), st.get("suspended", {})
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    agents = {}
    for aid, name in con.execute("select id,name from agent where deleted_at is null"):
        m = PAT.match((name or "").strip())
        if m:
            n = CN[m.group(1)] if m.group(1) in CN else int(m.group(1))
            agents["a%02d" % n] = (aid, name.strip())
    try:
        assists = {a.get("id"): a for a in json.load(open(AJ, encoding="utf-8")).get("assistants", [])}
    except Exception:
        assists = {}
    codes = sorted(set(list(agents) + [c for c in assists if re.match(r"^a\d\d$", c or "")] + list(waiters) + list(queues)))
    rows = []
    for code in codes:
        aid, label = agents.get(code, (None, (assists.get(code) or {}).get("cherry_agent") or code))
        last = None
        if aid:
            r = con.execute("select max(updated_at) from agent_session where agent_id=? and deleted_at is null", (aid,)).fetchone()
            last = r[0] if r else None
        my_claimed = [c for c in claimed if c.get("aid") == code]
        w = waiters.get(code, 0)
        conn = conns.get(code)
        connected = bool(conn) or w > 0
        if code in stopped: state = "已停(stop)"
        elif code in suspended: state = "已挂起(suspend)"
        elif connected and my_claimed: state = "长连接在等(闲)+有未complete旧单" if conn else "在等(闲)+有未complete旧单"
        elif connected: state = "长连接在等(闲)" if conn else "在等(闲)"
        elif my_claimed: state = "忙"
        else: state = "没连"
        rows.append({"code": code, "name": label, "agent_id": aid, "state": state,
                     "waiters": w, "queue": queues.get(code, 0),
                     "connection_age_s": round(conn["ageMs"]/1000) if conn else None,
                     "heartbeat_age_s": round(conn["heartbeatAgeMs"]/1000, 1) if conn else None,
                     "claimed": [{"id": c.get("id"), "acked": c.get("acked"), "age_s": round(c.get("ageMs", 0)/1000)} for c in my_claimed],
                     "last_activity": ts(last),
                     "registered": (assists.get(code) or {}).get("cherry_agent")})
    if "--json" in sys.argv:
        print(json.dumps(rows, ensure_ascii=False, indent=2)); return
    print("编号名册 %s broker pid=%s" % (time_now(), st.get("pid")))
    for r in rows:
        extra = ""
        if r["claimed"]:
            extra = " 领单:" + ",".join("%s(%s,%ss)" % (c["id"], "acked" if c["acked"] else "未ack", c["age_s"]) for c in r["claimed"])
        conn_txt = ""
        if r["connection_age_s"] is not None:
            conn_txt = " 连接已%ds 心跳%ds前" % (r["connection_age_s"], r["heartbeat_age_s"])
        print("%s %s %s waiters=%d queue=%d%s 最后活动=%s 登记=%s%s" % (
            r["code"], r["name"], r["state"], r["waiters"], r["queue"], conn_txt, r["last_activity"], r["registered"], extra))

def time_now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

if __name__ == "__main__":
    main()
