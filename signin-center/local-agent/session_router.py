"""8488 派单侧会话路由 SR-20261223: 会话标识只由调度决定,主助手传的session一律丢弃
(显式parent_id/任务文本引用已知单号除外)。SQLite WAL持久化,重启不丢。
判断顺序: parent_id/单号引用 > 未结+文件重叠>=0.5 > 唯一未结且新单无文件 >
已结文件重叠>=0.5 > 无文件单话题30分钟内 > 新开。拿不准新开,不用文本相似度。
话题在途锁: 明确续接在途抛Busy(派单层排队),不相干并行另开新sid。
env哈希(model+system+tools)/历史链哈希变了换新sid复制历史全量发,之后恢复增量。
分叉时新system直接写进新话题历史seq0落DB(Claude 2026-12-23修复):只在调用方
内存里换不够,本单失败release后下一单会带回旧system;落DB后下一单恢复复用新system。
失败release原单重试沿用原sid不重复追加;成功commit整单msgs原样入库;验收通过close(done)。
工具多轮中间轮commit(...,final=False)保留锁并续租,最后一轮final=True放锁。
"""
import hashlib, json, re, sqlite3, threading, time, uuid

IDLE_TTL = 30 * 60
OVERLAP_MIN = 0.5
LEASE = 15 * 60
MAX_CHARS = 2_400_000  # 按最大1M ctx的80%*3字符/token估算,压缩由server按每模型80%先做
TASK_ID = re.compile(r"\bT-\d{6,}\b")
PATH = re.compile(r"[A-Za-z0-9_\-./\\]+\.(?:py|js|ts|tsx|json|md|ya?ml|go|java|sql|sh|txt|log|db|ps1|mjs|html|css)(?![A-Za-z0-9])")

SCHEMA = """
CREATE TABLE IF NOT EXISTS threads(
  sid TEXT PRIMARY KEY, agent TEXT, workspace TEXT, parent_sid TEXT,
  env_hash TEXT, sent_count INTEGER DEFAULT 0, sent_hash TEXT DEFAULT '',
  files TEXT DEFAULT '[]', state TEXT DEFAULT 'open',
  busy_by TEXT, busy_until REAL DEFAULT 0, updated REAL);
CREATE TABLE IF NOT EXISTS messages(sid TEXT, seq INTEGER, body TEXT, PRIMARY KEY(sid, seq));
CREATE TABLE IF NOT EXISTS dispatches(
  dispatch_id TEXT PRIMARY KEY, agent TEXT, sid TEXT, reason TEXT, created REAL);
"""

CONT = re.compile(r"^\s*(继续|接着|续上|还是|再(改|试|查|修)|上一单|刚才)")

# 本单没提平台(ws不带#win:)时,允许接回带窗口的原话题;提了平台则必须同窗口
WS_OK = "(t.workspace=? OR (instr(?, '#win:')=0 AND instr(t.workspace, ? || '#win:')=1))"

class Busy(Exception):
    """同一话题有请求在途,本单应排队。"""
    def __init__(self, sid):
        super().__init__("topic busy: " + str(sid))
        self.sid = sid

def canon(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

def chain(msgs):
    h = ""
    for m in msgs:
        h = hashlib.sha256((h + canon(m)).encode()).hexdigest()
    return h

def files_of(text):
    return {p.replace("\\", "/").removeprefix("./").lower() for p in PATH.findall(str(text or ""))}

def overlap(a, b):
    return len(a & b) / min(len(a), len(b)) if a and b else 0.0

class Router:
    def __init__(self, path="sessions.db"):
        self._lock = threading.RLock()
        self.db = sqlite3.connect(path, isolation_level=None, timeout=10, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def q(self, sql, *a):
        return self.db.execute(sql, a).fetchall()

    def history(self, sid):
        return [json.loads(r["body"]) for r in
                self.q("SELECT body FROM messages WHERE sid=? ORDER BY seq", sid)]

    def _explicit_ids(self, agent, text, parent_id):
        ids = ([str(parent_id)] if parent_id else []) + TASK_ID.findall(str(text or ""))
        # 任务文本引用已知单号(本号派过的dispatch_id出现在文本里)=明确续接
        t = str(text or "")
        if t:
            for r in self.q("SELECT dispatch_id FROM dispatches ORDER BY created DESC LIMIT 200"):  # HANDOFF:换号接力也认上单号
                did = r["dispatch_id"]
                if len(did) >= 6 and did not in ids and re.search(r"(?<![A-Za-z0-9_-])" + re.escape(did) + r"(?![A-Za-z0-9_-])", t):
                    ids.append(did)
        return ids

    def route(self, agent, ws, text, parent_id, now):
        for i in self._explicit_ids(agent, text, parent_id):   # 1. 续接关系(同号续/换号接力)
            r = self.q("SELECT t.* FROM dispatches d JOIN threads t ON t.sid=d.sid "
                       "WHERE d.dispatch_id=? AND t.agent=? AND " + WS_OK, i, agent, ws, ws, ws)
            if r:
                return r[0], "explicit_link"
            r = self.q("SELECT t.* FROM dispatches d JOIN threads t ON t.sid=d.sid "
                       "WHERE d.dispatch_id=? AND " + WS_OK, i, ws, ws, ws)  # HANDOFF:别号话题分叉复制全历史
            if r:
                return r[0], "handoff_link"
        files = files_of(text)
        if CONT.match(str(text or "")):                         # 开头就是"继续/接着"
            r = self.q("SELECT t.* FROM threads t WHERE t.agent=? AND t.state='open' "
                       "AND (t.sent_count>0 OR t.busy_until>?) AND " + WS_OK +
                       " ORDER BY t.updated DESC LIMIT 10", agent, now, ws, ws, ws)
            if r:   # 文件对得上的优先;都对不上或没提文件,取最近(max并列取第一个)
                return max(r, key=lambda t: overlap(files, set(json.loads(t["files"])))), "continue_marker"
        ts = self.q("SELECT * FROM threads WHERE agent=? AND workspace=? AND state!='dead' "
                    "AND (sent_count>0 OR busy_until>?) "
                    "ORDER BY updated DESC LIMIT 10", agent, ws, now)
        scored = [(overlap(files, set(json.loads(t["files"]))), t) for t in ts]
        opened = [(s, t) for s, t in scored if t["state"] == "open"]
        for s, t in opened:                                     # 2. 未结+对象相符
            if s >= OVERLAP_MIN:
                return t, "open_and_files"
        if len(opened) == 1 and not files:                      # 3. 唯一未结,新单没提对象
            return opened[0][1], "only_open"
        if scored:                                              # 4. 已结但对象重叠
            s, t = max(scored, key=lambda x: x[0])
            if s >= OVERLAP_MIN:
                return t, "files_overlap"
        if not files and len(ts) == 1 and now - ts[0]["updated"] < IDLE_TTL:
            return ts[0], "recent_no_signal"                    # 5. 时间兜底
        return None, "no_match"                                 # 宁可开新,不串话题

    def _new(self, agent, ws, env, now, src=None):
        sid = "s-" + uuid.uuid4().hex
        if src:
            ws = src["workspace"]                               # 分叉继承原话题的窗口
        self.q("INSERT INTO threads(sid,agent,workspace,parent_sid,env_hash,updated) "
               "VALUES(?,?,?,?,?,?)", sid, agent, ws, src["sid"] if src else None, env, now)
        if src:     # 分叉:复制历史换新标识,首轮全量之后恢复增量
            self.q("INSERT INTO messages SELECT ?,seq,body FROM messages WHERE sid=?", sid, src["sid"])
            self.q("UPDATE threads SET files=? WHERE sid=?", src["files"], sid)
        return sid

    def prepare(self, dispatch_id, agent, text, *, model, system, tools=(), ws="",
                parent_id=None, now=None):
        """返回 {sid,reason,history(已入库历史),sent_count(上游已确认条数),headers}。
        调用方拼 msgs=history+[本单user...];增量= len(msgs)-sent_count(env变/新sid时sent_count=0全量)。"""
        now = now or time.time()
        env = chain([model, system, sorted(str(x) for x in tools)])
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                old = self.q("SELECT * FROM dispatches WHERE dispatch_id=?", dispatch_id)
                if old:                                         # 同一单重试沿用原sid
                    t = self.q("SELECT * FROM threads WHERE sid=?", old[0]["sid"])[0]
                    reason = "retry"
                else:
                    t, reason = self.route(agent, ws, text, parent_id, now)
                if t and t["busy_until"] > now and t["busy_by"] != dispatch_id:
                    if reason in ("explicit_link", "retry", "handoff_link", "continue_marker"):
                        raise Busy(t["sid"])                    # 明确续接在途:排队
                    t, reason = None, "busy_parallel"           # 不相干并行另开
                forked = False
                fork_src = None
                if t is not None and reason == "handoff_link":
                    # HANDOFF:换号/换模型接力=新sid复制全历史+上次问答,sent_count=0无状态全量发,之后增量
                    sid, forked, fork_src = self._new(agent, ws, env, now, src=t), True, t
                elif t is None:
                    sid = self._new(agent, ws, env, now)
                else:
                    sid = t["sid"]
                    h = self.history(sid)
                    n = t["sent_count"]
                    bad = None
                    if t["env_hash"] != env:
                        bad = "env_changed"
                    elif len(h) < n or chain(h[:n]) != t["sent_hash"]:
                        bad = "history_changed"
                    elif len(canon(h)) > MAX_CHARS:
                        bad = "too_long"
                    if bad == "too_long":
                        sid, reason, forked = self._new(agent, ws, env, now), bad, True
                    elif bad:
                        sid, reason, forked, fork_src = self._new(agent, ws, env, now, src=t), bad, True, t
                if fork_src is not None:
                    # SYSTEM-FIX-20261223:分叉新话题换新system落DB,下一单恢复复用;
                    # seq0是system就替换,不是就前插(压缩后可能无system头),空历史等调用方加
                    _fh = self.history(sid)
                    if _fh and isinstance(_fh[0], dict) and _fh[0].get("role") == "system":
                        self.q("UPDATE messages SET body=? WHERE sid=? AND seq=0",
                               canon({"role": "system", "content": system}), sid)
                    elif _fh:
                        self.q("UPDATE messages SET seq=seq+1000000 WHERE sid=?", sid)
                        self.q("UPDATE messages SET seq=seq-999999 WHERE sid=?", sid)
                        self.q("INSERT INTO messages VALUES(?,?,?)", sid, 0,
                               canon({"role": "system", "content": system}))
                self.q("UPDATE threads SET busy_by=?, busy_until=?, state='open', updated=? WHERE sid=?",
                       dispatch_id, now + LEASE, now, sid)
                self.q("INSERT OR REPLACE INTO dispatches VALUES(?,?,?,?,?)",
                       dispatch_id, agent, sid, reason, now)
                hist = self.history(sid)
                row = self.q("SELECT sent_count FROM threads WHERE sid=?", sid)[0]
                sent_count = 0 if forked else int(row["sent_count"] or 0)
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return {"sid": sid, "reason": reason, "history": hist, "sent_count": sent_count,
                "forked": forked, "headers": {"x-opencode-session": sid}}

    def fork(self, dispatch_id, sid):
        """调用方要改写已发历史(压缩)时用:换新sid,锁和单号一起挪过去。"""
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                t = self.q("SELECT * FROM threads WHERE sid=? AND busy_by=?", sid, dispatch_id)[0]
                new = self._new(t["agent"], t["workspace"], t["env_hash"], time.time(), src=t)
                self.q("UPDATE threads SET busy_by=?, busy_until=? WHERE sid=?",
                       dispatch_id, time.time() + LEASE, new)
                self.q("UPDATE threads SET busy_by=NULL, busy_until=0, state='dead' WHERE sid=?", sid)
                self.q("UPDATE dispatches SET sid=? WHERE sid=?", new, sid)
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return new

    def explicit_link(self, agent, ws, text, parent_id):
        """明确续接指向的线程(不管忙闲):parent_id/文本引用已知单号。返回dict(sid,busy_by,busy_until,state)或None。"""
        with self._lock:
            for i in self._explicit_ids(agent, text, parent_id):
                r = self.q("SELECT t.sid,t.busy_by,t.busy_until,t.state,t.agent FROM dispatches d JOIN threads t ON t.sid=d.sid "
                           "WHERE d.dispatch_id=? AND " + WS_OK, i, ws, ws, ws)  # HANDOFF:别号在途也排队
                if r:
                    return dict(r[0])
            return None

    def touch(self, dispatch_id):   # 多轮工具循环整单结束才放锁;每轮续租防误接手
        with self._lock:
            self.q("UPDATE threads SET busy_until=? WHERE busy_by=?", time.time() + LEASE, dispatch_id)

    def commit(self, dispatch_id, sid, full_msgs, final=True):
        """整单成功终态调用:full_msgs(含最终assistant回复)原样入库,sent_count/链哈希更新,放锁。
        工具多轮中间轮传final=False:入库但保留锁并续租(防别人接手),最后一轮final=True放锁。"""
        files = set()
        for m in full_msgs:
            if isinstance(m, dict) and m.get("role") == "user" and isinstance(m.get("content"), str):
                files |= files_of(m["content"])
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                if not self.q("SELECT 1 FROM threads WHERE sid=? AND busy_by=?", sid, dispatch_id):
                    raise RuntimeError("锁已被他人接手,丢弃本次写入")
                have = len(self.history(sid))
                if len(full_msgs) < have:   # 历史压缩后变短:整表重写,以本次全量为准
                    self.q("DELETE FROM messages WHERE sid=?", sid)
                    have = 0
                for i, m in enumerate(full_msgs[have:], have):
                    self.q("INSERT INTO messages VALUES(?,?,?)", sid, i, canon(m))
                # 已入库前缀若被调用方改过(system替换),以本次全量为准重写
                for i, m in enumerate(full_msgs[:have]):
                    self.q("UPDATE messages SET body=? WHERE sid=? AND seq=?", canon(m), sid, i)
                _now = time.time()
                self.q("UPDATE threads SET sent_count=?, sent_hash=?, files=?, busy_by=?, "
                       "busy_until=?, updated=? WHERE sid=?",
                       len(full_msgs), chain(full_msgs), json.dumps(sorted(files)),
                       None if final else dispatch_id, 0 if final else _now + LEASE, _now, sid)
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return {"sid": sid, "sent_count": len(full_msgs), "files": sorted(files), "final": final}

    def release(self, dispatch_id):      # 失败终态:历史不动,放锁;原单重试沿用原sid不重复追加
        with self._lock:
            self.q("UPDATE threads SET busy_by=NULL, busy_until=0 WHERE busy_by=?", dispatch_id)

    def close(self, sid=None, dispatch_id=None):   # 验收通过:state=done
        with self._lock:
            if not sid and dispatch_id:
                r = self.q("SELECT sid FROM dispatches WHERE dispatch_id=?", dispatch_id)
                sid = r[0]["sid"] if r else None
            if not sid:
                return None
            self.q("UPDATE threads SET state='done', updated=? WHERE sid=?", time.time(), sid)
            return sid

    def status(self, agent=None, limit=20):
        with self._lock:
            if agent:
                rows = self.q("SELECT sid,agent,state,sent_count,files,busy_by,updated,parent_sid "
                              "FROM threads WHERE agent=? ORDER BY updated DESC LIMIT ?", agent, limit)
            else:
                rows = self.q("SELECT sid,agent,state,sent_count,files,busy_by,updated,parent_sid "
                              "FROM threads ORDER BY updated DESC LIMIT ?", limit)
            return [dict(r) for r in rows]

if __name__ == "__main__":
    import os, tempfile
    db = os.path.join(tempfile.mkdtemp(), "t.db")
    env = dict(model="m", system="sys", tools=["hub_cmd"])
    ok = {"role": "assistant", "content": "ok"}
    r = Router(db)
    def run(d, text, **kw):
        p = r.prepare(d, "a07", text, ws="local-default", **{**env, **kw})
        msgs = (p["history"] or [{"role": "system", "content": kw.get("system", "sys")}]) + [{"role": "user", "content": text}]
        r.commit(d, p["sid"], msgs + [ok])
        return p
    a = run("sr-a-0001", "修 app/a.py 的超时")
    r = Router(db)                                   # 模拟重启
    b = run("sr-b-0002", "继续改 app/a.py")
    assert b["sid"] == a["sid"] and b["reason"] == "open_and_files", b
    assert b["sent_count"] == 3, b                   # 增量只补新user+回复
    c = run("sr-c-0003", "给 web/b.ts 加分页")
    assert c["sid"] != a["sid"]
    d = run("sr-d-0004", "按 sr-a-0001 的结论再改")
    assert d["sid"] == a["sid"] and d["reason"] == "explicit_link", d
    # 失败release+原单重试不重复追加
    p = r.prepare("sr-e-0005", "a07", "再查 app/a.py", ws="local-default", **env)
    r.release("sr-e-0005")
    p2 = r.prepare("sr-e-0005", "a07", "再查 app/a.py", ws="local-default", **env)
    assert p2["sid"] == p["sid"] and p2["reason"] == "retry"
    assert len(p2["history"]) == len(p["history"]), (p, p2)
    # 在途:明确续接Busy,不相干并行另开
    x = r.prepare("sr-f-0006", "a07", "查 app/a.py 日志", ws="local-default", **env)
    assert x["sid"] != p["sid"] and x["reason"] == "busy_parallel", x
    try:
        r.prepare("sr-g-0007", "a07", "接 sr-e-0005", ws="local-default", **env)
        raise AssertionError("应当排队Busy")
    except Busy:
        pass
    r.release("sr-e-0005"); r.release("sr-f-0006")
    e = run("sr-h-0008", "接 sr-a-0001", system="sys2")
    assert e["reason"] == "env_changed" and e["sid"] != a["sid"] and e["sent_count"] == 0, e
    e2 = run("sr-i-0009", "接 sr-h-0008 改 app/a.py", system="sys2")
    assert e2["sid"] == e["sid"] and e2["sent_count"] > 0, e2   # 恢复增量
    # HANDOFF:换号接力带全背景;换模型(env变)全量
    hp = r.prepare("sr-j-0010", "a08", "接 sr-a-0001 继续", ws="local-default", **env)
    assert hp["reason"] == "handoff_link" and hp["sid"] != a["sid"] and hp["sent_count"] == 0, hp
    assert any("app/a.py" in str(m.get("content", "")) for m in hp["history"]), hp["history"]
    r.release("sr-j-0010")
    mp = r.prepare("sr-k-0011", "a07", "接 sr-a-0001", ws="local-default", model="m2", system="sys", tools=["hub_cmd"])
    assert mp["reason"] == "env_changed" and mp["sent_count"] == 0 and len(mp["history"]) >= 3, mp
    r.release("sr-k-0011")
    r.close(dispatch_id="sr-i-0009")
    st = {x["sid"]: x["state"] for x in r.status("a07")}
    assert st[e["sid"]] == "done", st
    # SYSTEM-FIX:env变分叉新system落DB;本单失败release,下一单同env仍是新system且复用同sid
    g = r.prepare("sr-l-0012", "a07", "接 sr-i-0009", ws="local-default", system="sys3", model="m", tools=["hub_cmd"])
    assert g["reason"] == "env_changed" and g["history"][0] == {"role": "system", "content": "sys3"}, g["history"][:1]
    r.release("sr-l-0012")
    h = run("sr-m-0013", "接 sr-l-0012 改 app/a.py", system="sys3")
    assert h["sid"] == g["sid"] and h["history"][0]["content"] == "sys3" and h["sent_count"] == 0, h
    h2 = run("sr-n-0014", "接 sr-m-0013 改 app/a.py", system="sys3")
    assert h2["sid"] == g["sid"] and h2["sent_count"] > 0, h2   # 分叉后恢复增量复用
    # HANDOFF分叉也换新system落DB
    hp2 = r.prepare("sr-o-0015", "a08", "接 sr-n-0014 继续", ws="local-default", system="sys-a08", model="m", tools=["hub_cmd"])
    assert hp2["reason"] == "handoff_link" and hp2["history"][0]["content"] == "sys-a08", hp2["history"][:1]
    r.release("sr-o-0015")
    # final=False中间轮保锁续租,别人明确续接Busy;final=True放锁后可续
    p3 = r.prepare("sr-p-0016", "a07", "接 sr-n-0014", ws="local-default", system="sys3", model="m", tools=["hub_cmd"])
    _m3 = p3["history"] + [{"role": "user", "content": "工具轮1"}]
    _c3 = r.commit("sr-p-0016", p3["sid"], _m3 + [ok], final=False)
    assert _c3["final"] is False
    _row = [x for x in r.status("a07") if x["sid"] == p3["sid"]][0]
    assert _row["busy_by"] == "sr-p-0016", _row
    try:
        r.prepare("sr-q-0017", "a07", "接 sr-p-0016", ws="local-default", system="sys3", model="m", tools=["hub_cmd"])
        raise AssertionError("中间轮应保持锁Busy")
    except Busy:
        pass
    _m4 = _m3 + [ok, {"role": "user", "content": "工具结果"}]
    r.commit("sr-p-0016", p3["sid"], _m4 + [ok])
    assert r.history(p3["sid"]) == _m4 + [ok]
    _row = [x for x in r.status("a07") if x["sid"] == p3["sid"]][0]
    assert not _row["busy_by"], _row
    print("session_router 全部通过")
