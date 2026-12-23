# -*- coding: utf-8 -*-
"""编号智能体自动识别 watcher (2026-12-22 Ha定, 整套重写对齐)
Ha 在 Cherry 新建叫「X号」的智能体后不用写配置: 本进程盯 agent 库,
发现编号智能体(一号~十号=a01~a10)自动套模板: 以一号 instructions 为模板复制,
替换默认编号(默认「1 号」=a01 / 没喊号就用默认 a01 两处), 同步技能/双MCP/assistants登记。
口径: 一号一长连接(broker常驻连接/10秒心跳/任务缓冲/wait_task单次40秒waiting不是错误),
实时控制分离(stop/更正/查状态立刻到达, STOP缓冲最前, STOPPED立刻停手不许自己clear),
浏览器链 智能体->ai-browser-helper MCP(只做客户端,永不监听17601-17610)->常驻桥17698->扩展->浏览器。
a05=机械臂 a06=剪辑 专用号登记冲突时不覆盖登记,只记日志。
"""
import sqlite3, json, time, os, re, shutil, socket, sys

DB = r"C:\Users\Administrator\AppData\Roaming\CherryStudio\Data\cherrystudio.sqlite"
AJ = r"D:\签到中心\mcp-relay\assistants.json"
LOG = r"D:\签到中心\mcp-relay\agent-watcher.log"
ONE = "0c0a3e89-4bfe-4cf7-95bf-9a66f44a79cb"
CN = {"一":1,"二":2,"三":3,"四":4,"五":5,"六":6,"七":7,"八":8,"九":9,"十":10}
PAT = re.compile(r"^([一二三四五六七八九十]|\d{1,2})\s*号$")
EXTRA = ('\n\n【接单工具·防搞错】触发后第一步先 tool_search 搜 wait_task 加载工具，只许调用工具列表里真实存在的 wait_task（名字形如 m'
         'cp__<服务器id>__wait_task），不许自己拼工具名；timeout_ms 必须是数字 86400000 不是字符串。一号一长连接：签到中继 MCP'
         ' 进程内每号一条常驻连接注册 broker，10秒心跳、任务缓冲、自动重连；wait_task 从缓冲取单，单次40秒干净返回 status=waiting 不'
         '是错误，立刻原样再调 wait_task 继续挂住，不许停、不许汇报、不许轮询、不许改用 bash 跑 wait.py。忙时 stop/更正/查状态经实时控制分'
         '离立刻到达，STOP 缓冲最前；好帮手工具每步查停回 STOPPED 立刻停手回 wait_task，不许自己 clear。拿到任务先 ack_task，做完 '
         'complete_task 后立刻再 wait_task。')

def log(*a):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + " ".join(str(x) for x in a)
    try:
        with open(LOG, "a", encoding="utf-8") as f: f.write(line + "\n")
    except Exception: pass
    print(line, flush=True)

def num_of(name):
    m = PAT.match((name or "").strip())
    if not m: return None
    s = m.group(1)
    return CN[s] if s in CN else int(s)

def apply_once():
    con = sqlite3.connect(DB, timeout=15)
    con.execute("PRAGMA busy_timeout=15000")
    tpl_row = con.execute("select instructions,model,configuration from agent where id=?", (ONE,)).fetchone()
    if not tpl_row: con.close(); return
    tpl, one_model, one_conf = tpl_row
    one_skills = [r[0] for r in con.execute("select skill_id from agent_skill where agent_id=? and is_enabled=1", (ONE,))]
    one_mcps = [r[0] for r in con.execute("select mcp_server_id from agent_mcp_server where agent_id=?", (ONE,))]
    agents = con.execute("select id,name,instructions,model,configuration,description from agent where deleted_at is null").fetchall()
    changed = []
    now = int(time.time() * 1000)
    for aid, name, ins, model, conf, desc in agents:
        n = num_of(name)
        if not n or n < 1 or n > 99: continue
        code = "a%02d" % n
        label = name.strip()
        want = tpl.replace("默认「1 号」=a01", "默认「%s」=%s" % (label, code))
        want = want.replace("没喊号就用默认 a01", "没喊号就用默认 %s" % code)
        if "防搞错" not in want: want += EXTRA
        cur_skills = {r[0]: r[1] for r in con.execute("select skill_id,is_enabled from agent_skill where agent_id=?", (aid,))}
        cur_mcps = {r[0] for r in con.execute("select mcp_server_id from agent_mcp_server where agent_id=?", (aid,))}
        need = (ins != want) or any(cur_skills.get(s) != 1 for s in one_skills) or any(m not in cur_mcps for m in one_mcps) or not model
        if not need: continue
        # backup rows once per batch
        if not changed:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            bak = {a[0]: a for a in agents}
            open(DB + ".bak-watcher-" + stamp + ".json", "w", encoding="utf-8").write(json.dumps(bak, ensure_ascii=False, default=str))
            if os.path.exists(AJ): shutil.copy2(AJ, AJ + ".bak-watcher-" + stamp)
            log("backup", stamp)
        new_desc = "本地%s执行代理（%s）：接签到中继任务，用AI好帮手控网页，证据回执。" % (label, code)
        con.execute("update agent set instructions=?,description=?,model=?,updated_at=? where id=?",
                    (want, new_desc, model or one_model, now, aid))
        for sid in one_skills:
            con.execute("insert into agent_skill(agent_id,skill_id,is_enabled,created_at,updated_at) values(?,?,1,?,?) "
                        "on conflict(agent_id,skill_id) do update set is_enabled=1,updated_at=excluded.updated_at", (aid, sid, now, now))
        for mid in one_mcps:
            con.execute("insert into agent_mcp_server(agent_id,mcp_server_id,created_at,updated_at) values(?,?,?,?) "
                        "on conflict(agent_id,mcp_server_id) do nothing", (aid, mid, now, now))
        changed.append((code, label, aid, model or one_model))
        log("templated", code, label, aid)
    con.commit(); con.close()
    # assistants.json 登记
    try:
        d = json.load(open(AJ, encoding="utf-8"))
    except Exception:
        d = {"assistants": []}
    lst = d.setdefault("assistants", [])
    dirty = False
    for code, label, aid, model in changed:
        cur = next((a for a in lst if a.get("id") == code), None)
        if cur and cur.get("agent_id") not in (None, aid) and not PAT.match((cur.get("cherry_agent") or "").strip()):
            log("CONFLICT", code, "登记指向专用号", cur.get("cherry_agent"), "不覆盖; 新编号智能体", label, aid)
            continue
        if cur is None:
            cur = {"id": code}; lst.append(cur)
        cur.update({"name": label, "cherry_agent": label, "agent_id": aid, "enabled": True})
        if model and "::" in model:
            cur["provider"] = model.split("::", 1)[0]; cur["model"] = model
        caps = cur.get("capabilities") or []
        for c in ["code", "shell", "file", "debug", "research", "browser"]:
            if c not in caps: caps.append(c)
        cur["capabilities"] = caps
        tools = cur.get("tools") or []
        for t in ["signin-hub-mcp-relay", "ai-browser-helper"]:
            if t not in tools: tools.append(t)
        cur["tools"] = tools
        dirty = True
        log("registered", code, label)
    if dirty:
        json.dump(d, open(AJ, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return changed

def main():
    # single instance
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind(("127.0.0.1", 17879))
    except OSError:
        log("already running, exit"); return
    log("watcher start pid", os.getpid())
    while True:
        try: apply_once()
        except Exception as e: log("ERR", repr(e))
        time.sleep(3)

if __name__ == "__main__":
    if "--once" in sys.argv:
        print(apply_once())
    else:
        main()
