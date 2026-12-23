# 后台编号智能体本地闭环 v5 (2026-12-22 Ha更正:编号可增删1-100号Ha自己决定,一号一模型单选,挂多个会乱)
# 模型来源=TRAE/WorkBuddy/千问「配置模型」里Ha勾选的(已启用),未勾选不出现、后台只能选勾过的。
# 规矩: 编号模型只能用本机,去哪台中转代码定,模型不用知道不用选。
#       模型配置读签到中心现有「配置模型」(Cherry provider),不另起数据源;
#       模仿客户端会话标识让上游分清新/旧窗口,不碰上游机制;
#       停闸/恰好一次/整单自主/出错才报/回执带证据。
# 配置页 http://127.0.0.1:8488 ; 模型经本机中转8460/8470等; 工具按executor路由。
import re, base64, hashlib, json, os, re, shutil, sqlite3, subprocess, threading, time, urllib.error, urllib.parse, urllib.request, uuid, traceback, faulthandler
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# === a05 patch v3: tool registry / E1003 allowed+hint ===
TOOL_REGISTRY = {
    "sys": ["sysinfo", "process", "clipboard", "notify", "auto_allow_clipboard"],
    "file": ["read", "write", "edit", "list", "search"],
    "browser": ["goto", "tabs", "snapshot", "press", "click", "type", "scroll", "select", "upload", "wait", "inspect", "closeTab", "debug", "evaluate"],
    "exec": ["cmd", "powershell", "python"],
    "desktop": ["windows", "snapshot", "click", "type", "press", "focus", "close", "launch", "screenshot"],
    "web": ["fetch", "search", "web_search"],
    "kb": ["list", "read", "search"],
    "batch": ["batch"],
}

ENTRY_HINT = {
    "web": "搜索用 web_search 工具或 hub_cmd kind=web tool=web_search; 网页操作用 hub_cmd kind=browser",
    "web/evaluate": "禁 web/evaluate; 请用 hub_cmd kind=browser tool=evaluate",
    "web/list": "禁 web/list; 看标签请用 hub_cmd kind=browser tool=tabs",
    "evaluate": "正确入口 hub_cmd kind=browser tool=evaluate",
    "list": "正确入口 hub_cmd kind=browser tool=tabs",
    "run": "禁tool=run;跑代码 hub_cmd kind=exec tool=python args={code:非空代码},跑命令 kind=exec tool=cmd args={command:非空命令}",
    "sh": "禁tool=sh;跑命令 hub_cmd kind=exec tool=cmd args={command:非空命令}",
    "shell": "禁kind=shell配run;跑命令 hub_cmd kind=exec tool=cmd args={command:非空命令}",
}

DEFAULT_HINT = "按 allowed 清单选 kind+tool; 网页统一走 hub_cmd kind=browser tool=evaluate"


def hint_for(kind=None, tool=None):
    k1 = ("%s/%s" % (kind, tool)).lower() if (kind and tool) else ""
    k2 = str(kind or "").lower()
    k3 = str(tool or "").lower()
    return ENTRY_HINT.get(k1) or ENTRY_HINT.get(k2) or ENTRY_HINT.get(k3) or DEFAULT_HINT


def _a05_e1003(payload, ctx=None):
    # 编错工具名拒单统一回包: 原字段全保留, 只补 allowed 清单 + hint 正确入口
    d = dict(payload) if isinstance(payload, dict) else {"payload": payload}
    kind = tool = None
    if isinstance(ctx, dict):
        kind = ctx.get("kind")
        if kind is None:
            a = ctx.get("args")
            if isinstance(a, dict):
                kind = a.get("kind")
        tool = ctx.get("tool") or ctx.get("name")
    d.setdefault("allowed", TOOL_REGISTRY)
    d.setdefault("hint", hint_for(kind, tool))
    return d
# === a05 patch v3 end ===

# ===== HARDGATES-20261222 (a08) START: 三道硬门 1调用前拦 / 2回值过滤 / 3完成门 =====
HG_MAX_FIELD_CHARS = 1500
BASE = os.path.dirname(os.path.abspath(__file__))
HG_TRUNC_DIR = os.path.join(BASE, 'truncated_outputs')
HG_EXAMPLES = {
    'exec/python': 'hub_cmd{kind="exec",tool="python",args={"code":"print(1+1)"}}',
    'exec/cmd': 'hub_cmd{kind="exec",tool="cmd",args={"command":"dir D:/模型"}}',
    'exec/powershell': 'hub_cmd{kind="exec",tool="powershell",args={"command":"Get-Date"}}',
    'python/python': 'hub_cmd{kind="exec",tool="python",args={"code":"print(1+1)"}}',
    'shell/cmd': 'hub_cmd{kind="exec",tool="cmd",args={"command":"dir D:/模型"}}',
    'file/read': 'hub_cmd{kind="file",tool="read",args={"path":"D:/完整路径.txt"}}',
    'file/write': 'hub_cmd{kind="file",tool="write",args={"path":"D:/完整路径.txt","content":"全文"}}',
    'file/edit': 'hub_cmd{kind="file",tool="edit",args={"path":"D:/完整路径.txt","old":"原文","new":"新文"}}',
    'file/list': 'hub_cmd{kind="file",tool="list",args={"path":"D:/模型"}}',
    'file/search': 'hub_cmd{kind="file",tool="search",args={"path":"D:/模型/技能库","pattern":"关键词"}}',
    'web/search': 'web_search{query="关键词"}',
    'web/fetch': 'hub_cmd{kind="web",tool="fetch",args={"url":"https://example.com"}}',
    'kb/list': 'hub_cmd{kind="kb",tool="list",args={}}',
    'kb/read': 'hub_cmd{kind="kb",tool="read",args={"path":"文件名片段"}}',
    'kb/search': 'hub_cmd{kind="kb",tool="search",args={"query":"关键词"}}',
    'sys/sysinfo': 'sysinfo{} 或 hub_cmd{kind="sys",tool="sysinfo",args={}}',
    'browser/goto': 'browser_goto{url:"https://..."} 或 hub_cmd{kind="browser",tool="goto",args={"url":"https://..."}}',
    'browser/click': 'browser_click{ref:12}',
    'browser/type': 'browser_type{ref:12,text:"内容"}',
    'browser/press': 'browser_press{key:"Enter"}',
    'browser/snapshot': 'browser_snapshot{text:true}',
    'desktop/screenshot': 'hub_cmd{kind="desktop",tool="screenshot",args={}}',
    'browser_goto': 'browser_goto{url:"https://..."}',
    'browser_click': 'browser_click{ref:12}',
    'browser_type': 'browser_type{ref:12,text:"内容"}',
    'browser_press': 'browser_press{key:"Enter"}',
    'web_search': 'web_search{query:"关键词"}',
    'pull_file': 'pull_file{src_path:"D:/完整路径"}',
}
# 必填参数: (kind/tool 或 直接工具名) -> 必填键
HG_REQUIRED = {
    'exec/python': ['code'], 'exec/cmd': ['command'], 'exec/powershell': ['command'],
    'python/python': ['code'], 'shell/cmd': ['command'], 'shell/powershell': ['command'],
    'file/read': ['path'], 'file/write': ['path', 'content'], 'file/edit': ['path', 'old', 'new'],
    'file/list': ['path'], 'file/search': ['path', 'pattern'],
    'web/fetch': ['url'], 'web/search': ['query'],
    'kb/read': ['path'], 'kb/search': ['query'],
    'desktop/focus': ['titleContains'], 'desktop/click': ['ref'], 'desktop/type': ['ref', 'text'], 'desktop/press': ['key'], 'desktop/snapshot': ['titleContains'],
    'browser/goto': ['url'], 'browser/click': ['ref'], 'browser/type': ['ref', 'text'], 'browser/press': ['key'], 'browser/select': ['ref'],
    'browser_goto': ['url'], 'browser_click': ['ref'], 'browser_type': ['ref', 'text'], 'browser_press': ['key'],
    'web_search': ['query'], 'pull_file': ['src_path'], 'ask_web_ai': ['url'],
    'file_read': ['path'], 'file_write': ['path', 'content'], 'exec_python': ['code'], 'exec_cmd': ['command'],
    'kb_search': ['query'], 'kb_read': ['path'],
}
HG_CODE_PAIRS = ('exec/python', 'python/python', 'exec/cmd', 'exec/powershell', 'shell/cmd', 'shell/powershell')


def _hg_copyfmt(pair):
    ex = HG_EXAMPLES.get(pair or '')
    if not ex:
        k = str(pair or '')
        ex = 'hub_cmd{kind="%s",tool="%s",args={...}}' % (k.split('/', 1)[0], k.split('/', 1)[1]) if '/' in k else '照 allowed 清单抄'
    return ex


def _hg_precheck(name, args, aid=''):
    # 门1(调用前拦): 错工具名 / 空code空command / 缺必填参数 / args非对象 -> 回allowed清单+照抄格式, 不执行
    _reg = TOOL_REGISTRY  # DOPT-20261223 a: allowed按本单kinds收窄
    try:
        _tt = (globals().get('TASK_TOOLS') or {}).get(aid) or {}
        if _tt.get('kinds'):
            _reg = {k: TOOL_REGISTRY[k] for k in _tt['kinds'] if k in TOOL_REGISTRY}
    except Exception:
        _reg = TOOL_REGISTRY
    if not isinstance(args, dict):
        return {'ok': False, 'code': 'E1005', 'error_class': 'E_MISSING_ARG', 'gate': 'gate1_precheck',
                'error': 'args必须是对象{...},不许写成字符串/' + type(args).__name__, 'allowed': _reg,
                'copy_format': _hg_copyfmt('hub_cmd')}
    if name == 'hub_cmd':
        kind = str(args.get('kind') or '').strip()
        tool = str(args.get('tool') or '').strip()
        if not kind or not tool:
            return {'ok': False, 'code': 'E1003', 'error_class': 'E_TOOL_NOT_FOUND', 'gate': 'gate1_precheck',
                    'error': 'hub_cmd缺kind或tool,未执行; ' + hint_for(kind, tool), 'allowed': _reg,
                    'copy_format': _hg_copyfmt('exec/python')}
        if kind in TOOL_REGISTRY and tool not in TOOL_REGISTRY[kind]:
            return {'ok': False, 'code': 'E1003', 'error_class': 'E_TOOL_NOT_FOUND', 'gate': 'gate1_precheck',
                    'error': '错工具名 %s/%s 不在allowed清单,未执行; %s' % (kind, tool, hint_for(kind, tool)),
                    'allowed': _reg, 'kind_allowed': TOOL_REGISTRY[kind], 'copy_format': _hg_copyfmt(kind + '/' + tool)}
        pair = kind + '/' + tool
        sub = args.get('args')
        if sub is not None and not isinstance(sub, dict):
            return {'ok': False, 'code': 'E1005', 'error_class': 'E_MISSING_ARG', 'gate': 'gate1_precheck',
                    'error': 'hub_cmd.args必须是对象{...},你的写成' + type(sub).__name__ + ',未执行',
                    'allowed': _reg, 'copy_format': _hg_copyfmt(pair)}
        sub = sub if isinstance(sub, dict) else {}
    else:
        pair = name
        sub = args
    for k in (HG_REQUIRED.get(pair) or []):
        v = sub.get(k)
        if v is None or str(v).strip() == '':
            _code = 'E1004' if (pair in HG_CODE_PAIRS and k in ('code', 'command')) else 'E1005'
            _msg = ('空%s: %s/%s 缺%s,未执行(空code/command不算干活); ' % (k, pair.split('/')[0], pair.split('/')[1], k)) if _code == 'E1004' else ('缺必填参数%s: %s 未执行; ' % (k, pair))
            return {'ok': False, 'code': _code, 'error_class': 'E_EMPTY_CODE' if _code == 'E1004' else 'E_MISSING_ARG',
                    'gate': 'gate1_precheck', 'error': _msg + hint_for(*pair.split('/', 1) if '/' in pair else (pair, None)),
                    'allowed': _reg, 'required': list(HG_REQUIRED.get(pair) or []),
                    'got_keys': sorted(list(sub.keys())), 'copy_format': _hg_copyfmt(pair)}
    return None


def _hg_filter_result(r, name='', aid=''):
    # 门2(调用后回值过滤): 长stdout/stderr/搜索/文件只回错误行+尾部+截断标记, 全文落本地文件给路径; 过滤失败回原文
    try:
        if not isinstance(r, dict):
            return r
        import copy as _copy
        rr = _copy.deepcopy(r)
        hg_saved = []

        def _sink(txt, fld):
            try:
                os.makedirs(HG_TRUNC_DIR, exist_ok=True)
                fn = os.path.join(HG_TRUNC_DIR, 'trunc_%s_%s_%s.txt' % (time.strftime('%Y%m%d-%H%M%S'), aid or 'x', re.sub(r'[^A-Za-z0-9_]+', '_', str(fld))[:40]))
                with open(fn, 'a', encoding='utf-8') as f:
                    f.write(txt)
                hg_saved.append(fn)
                return fn
            except Exception:
                return ''

        def _squeeze(txt, fld):
            n = len(txt)
            lines = txt.splitlines()
            errs = [l for l in lines if re.search(r'error|Error|ERROR|Traceback|Exception|FATAL|失败|报错|异常|denied|not found|line \d+|E\d{4}', l)][:20]
            tail = txt[-1200:]
            fp = _sink(txt, fld)
            marker = '\n...[截断:原文%d字符/%d行,只回错误行(%d条)+尾部1200字符,全文见本地文件:%s]...' % (n, len(lines), len(errs), fp or '落盘失败')
            head = ('[错误行]\n' + '\n'.join([e[:400] for e in errs]) + marker + '\n[尾部]\n') if errs else ('[尾部]\n')
            return head + tail

        def _walk(o, path=''):
            if isinstance(o, dict):
                for k in list(o.keys()):
                    v = o[k]
                    p = (path + '.' + k) if path else k
                    _kl = k.lower()
                    if isinstance(v, str) and _kl in ('stdout', 'stderr', 'output', 'results', 'items', 'matches', 'lines', 'raw', 'body') and len(v) > HG_MAX_FIELD_CHARS:
                        o[k] = _squeeze(v, p)
                    elif isinstance(v, str) and _kl == 'content' and len(v) > HG_MAX_FIELD_CHARS:
                        _fp = _sink(v, p)
                        o[k] = ('[读文件截断]原文%d字符/%d行,只回头1600+尾1200字符,全文见本地文件:%s\n' % (len(v), len(v.splitlines()), _fp)) + v[:1600] + '\n...[截断:中间%d字符省略]...\n' % max(0, len(v) - 2800) + v[-1200:]
                    elif isinstance(v, (dict, list)):
                        _walk(v, p)
            elif isinstance(o, list):
                for i, v in enumerate(o):
                    if isinstance(v, (dict, list)):
                        _walk(v, '%s[%d]' % (path, i))
                try:
                    s_all = json.dumps(o, ensure_ascii=False)
                except Exception:
                    s_all = ''
                if len(s_all) > HG_MAX_FIELD_CHARS * 2 and len(o) > 8:
                    fp = _sink(s_all, path)
                    keep = len(o) - 6
                    o[:] = o[:3] + [{'__truncated__': '[截断]中间%d条省略,原文%d字符,全文见本地文件:%s' % (keep, len(s_all), fp)}] + o[-3:]

        _walk(rr)
        if hg_saved:
            rr['filtered'] = True
            rr['truncated_files'] = hg_saved
            rr['truncated_marker'] = '[截断]长输出已过滤(错误行+尾部),原文落本地文件:' + ';'.join(hg_saved)
        return rr
    except Exception:
        return r


HG_CLAIM_RE = re.compile(r'DONE|完成|修好|已落地|已改|已修|搞定|交付|通过验收')


def _completion_gate(content, steps=None):
    # 门3(完成门): 宣称完成必须带 成品路径 + 字节数 + 验收数字, 缺任一不许终态OK退回模型补; BLOCKED报错回执放行
    txt = str(content or '')
    res = {'ok': True, 'claimed': False, 'missing': [], 'has': {}}
    if not re.search(HG_CLAIM_RE, txt):
        res['reason'] = '未宣称完成'
        return res
    res['claimed'] = True
    if re.search(r'BLOCKED|阻塞|卡住报中转', txt):
        res['reason'] = 'BLOCKED报错回执,不要求成品证据'
        res['blocked'] = True
        return res
    has_path = bool(re.search(r'[A-Za-z]:[\\/][^\s，,;；:"\'()<>|]+', txt))
    # A02ROOT-20261223: 打开浏览器/置前类任务没有成品文件,认 标题+网址+foreground/活动标签 为完成证据,不再误拦要字节数
    _browser_evd = bool(re.search(r'https?://', txt)) and bool(re.search(r'foreground|置前|活动标签|tabId|窗口标题|当前标签', txt, re.I))
    if _browser_evd:
        res['has'] = {'browser_evidence': True}
        res['reason'] = '浏览器证据齐(网址+置前/标签),不要求成品路径/字节数'
        return res
    has_bytes = bool(re.search(r'\d[\d,\.]*\s*(字节|bytes|Bytes|BYTES)|bytes\s*[=:]\s*\d+|大小[=:：]?\s*\d+|\d+\s*B\b', txt))
    _t2 = re.sub(r'\d[\d,\.]*\s*(字节|bytes|Bytes|BYTES)', ' ', txt)
    has_num = bool(re.search(r'[=:：]\s*\d+|\d+\s*(行|ms|毫秒|步|条|项|次|个|%|帧|张|秒|MB|KB|处)|exitCode|MD5|md5|改动行数|行数', _t2))
    res['has'] = {'path': has_path, 'bytes': has_bytes, 'accept_num': has_num}
    missing = [k for k, v in (('成品路径', has_path), ('字节数', has_bytes), ('验收数字', has_num)) if not v]
    res['missing'] = missing
    if missing:
        res['ok'] = False
        res['reason'] = '完成门拦下:宣称完成但缺' + '/'.join(missing) + ',不许终态OK,退回模型补证据'
    return res
# ===== HARDGATES-20261222 END =====



BASE = os.path.dirname(os.path.abspath(__file__))
CFG = os.path.join(BASE, 'config.json')
STATE = os.path.join(BASE, 'state.json')
MANIFEST = os.path.join(BASE, 'inbox_manifest.json')  # 成品收件箱索引(本地,不经云端)
CHERRY_DB = r"C:\Users\Administrator\AppData\Roaming\CherryStudio\Data\cherrystudio.sqlite"
HUB = 'http://127.0.0.1:17701/cmd'          # 本地默认执行器(签到中心)入口
LOCK = threading.RLock()

# === RATE-LIMIT-BREAKER-20261222 Ha标记设计 ===
# 中转见429/请求频繁:先打持久标记落盘(号+模型账号),再push转主助手报Ha(先禁再报);
# 主助手再调用该号/同账号一律拦(E_AGENT_PAUSED),含/api/run直派与重启自动续派,重启不绕过;
# 去掉标记必须Ha同意:POST /api/rate-limit/release {agent或account, ha_approved:true}。
# 换到别的模型账号的号不受旧账号标记影响;旧账号本身仍禁,谁配谁拦。
PAUSED_PATH = os.path.join(BASE, 'agent_paused.json')
PAUSED_LOCK = threading.RLock()
_RATE_PATTERNS = ('4011','401','429', 'too many requests', 'rate limit', 'ratelimit', 'rate_limit',
                  '限流', '请求频繁', '操作频繁', '请求过于频繁', '小频繁', 'too frequent',
                  'frequency limit', '请求太频繁')

def _is_rate_limit_error(e):
    t = str(e or '').lower()
    return any(p in t for p in _RATE_PATTERNS)

def _model_account(model):
    return str(model or '').partition('::')[0].strip()

def _load_paused():
    d = load(PAUSED_PATH, {})
    return d if isinstance(d, dict) else {}

def _paused_entry(aid, model=None):
    """该号当前模型是否被429标记拦:查账号标记+号标记(号标记只拦当时那个模型)。"""
    if model is None:
        try: model = (load_cfg()['agents'].get(aid) or {}).get('model', '')
        except Exception: model = ''
    acct = _model_account(model)
    with PAUSED_LOCK:
        paused = _load_paused()
    accounts = paused.get('_accounts') or {}
    if acct and isinstance(accounts.get(acct), dict):
        return dict(accounts[acct], scope='account', account=acct)
    ent = paused.get(aid)
    if isinstance(ent, dict) and (not ent.get('model') or ent.get('model') == model
                                  or _model_account(ent.get('model')) == acct):
        return dict(ent, scope='agent', account=acct)
    return None

def _pause_rate_limited(aid, name, model, err, rid=''):
    """先打标记落盘再返回;调用方随后才push报主助手/Ha。"""
    acct = _model_account(model)
    ent = {'name': name, 'agent': aid, 'model': model, 'account': acct,
           'reason': str(err)[:300], 'task_id': str(rid or ''),
           'marked_at': time.strftime('%Y-%m-%d %H:%M:%S'),
           'until': 'Ha同意去掉标记再用', 'paused_by': 'rate-limit-429',
           'release': 'POST /api/rate-limit/release {agent,ha_approved:true} 须Ha同意'}
    with PAUSED_LOCK:
        paused = _load_paused()
        paused[aid] = ent
        if acct:
            paused.setdefault('_accounts', {})[acct] = ent
        save(PAUSED_PATH, paused)
    return ent

def _release_paused(aid=None, account=None):
    removed = []
    with PAUSED_LOCK:
        paused = _load_paused()
        accounts = paused.get('_accounts') or {}
        if aid and isinstance(paused.get(aid), dict):
            account = account or _model_account(paused[aid].get('model'))
            removed.append(aid); paused.pop(aid, None)
        if account and isinstance(accounts.get(account), dict):
            removed.append('_accounts/' + account); accounts.pop(account, None)
            paused['_accounts'] = accounts
            for k in [k for k, v in paused.items()
                      if k != '_accounts' and isinstance(v, dict)
                      and _model_account(v.get('model')) == account]:
                removed.append(k); paused.pop(k, None)
        if removed:
            save(PAUSED_PATH, paused)
    return removed
def _clear_live_rate_rows(aids=None):
    # 黑名单删/清空后报错表旧last_code一并清,不然行挂着像删不掉(Ha 2026-12-23)
    try:
        ids=list(aids) if aids else list(load_cfg()['agents'].keys())
    except Exception:
        ids=list(aids or [])
    for _aid in ids:
        if not _aid or '/' in str(_aid): continue
        _d=LIVE.get(_aid) or {}
        if _d.get('last_code') in ('E_RATE_LIMIT','E_AGENT_PAUSED') and _d.get('state')!='忙':
            live_set(_aid,state='闲',last_code='',receipt='',task='')
KNOWN_CODES = {'OK','E1001','E1002','E1003','E1004','E1005','E2001','E2002','E2003','E2004',
 'E2005','E2006','E2007','E2008','E2009','E2010','E3001','E3002','E9999','E_STUCK','E_BUSY',
 'E_DUP_ID','E_SKILL_UNREAD','E_NO_EVIDENCE','E_NO_TASK','E_EXEC_SWITCH','E_AGENT_PAUSED','E_RATE_LIMIT','E_TO_MAIN',
 '403','11128'}
SEEN_CODES_PATH = os.path.join(BASE, 'seen_error_codes.json')
def _seen_codes():
    d = load(SEEN_CODES_PATH, [])
    return set(d) if isinstance(d, list) else set()
def _mark_code_seen(code):
    if not code: return
    with PAUSED_LOCK:
        seen = _seen_codes(); seen.add(str(code)); save(SEEN_CODES_PATH, sorted(seen))
def _is_unknown_code(code):
    c = str(code or '').strip()
    return bool(c) and c not in KNOWN_CODES and c not in _seen_codes()
def _pause_unknown_code(aid, name, model, code, err, rid=''):
    if not _is_unknown_code(code): return None
    ent = _pause_rate_limited(aid, name, model, err, rid)
    ent.update({'paused_by': 'unknown-error-code', 'unknown_code': str(code),
                'until': 'Ha通知可用,主助手主动告知后才去标记'})
    with PAUSED_LOCK:
        paused = _load_paused(); paused[aid] = ent
        acct = _model_account(model)
        if acct: paused.setdefault('_accounts', {})[acct] = ent
        save(PAUSED_PATH, paused)
    return ent
# === RATE-LIMIT-BREAKER-20261222 END ===

# === EVENT_BUS_V1 回执叫醒+状态推送 (Ha 2026-12-22) ===
# 纯内存: threading.Condition + 事件环形200; 不落盘不云端。
EVENT_COND = threading.Condition()
EVENT_RING = []           # 最新事件在尾部, 最多200条
EVENT_SEQ = [0]
# ===== patch-empty-receipt-20261222: 空回执判定(step=0 不许 OK) =====
E_NO_EVIDENCE = 'E_NO_EVIDENCE'
_MIN_EVIDENCE_STEPS = 1


def _evidence_check(steps, content, min_steps=None):
    """空回执守卫: 零工具调用(step=0) 或 既无正文又无成功工具 => 不认定完成。"""
    steps = steps or []
    min_steps = _MIN_EVIDENCE_STEPS if min_steps is None else int(min_steps)
    txt = str(content or '').strip()
    ok_steps = sum(1 for s in steps if isinstance(s, dict) and s.get('ok'))
    ev = {'steps': len(steps), 'min_steps': min_steps, 'content_chars': len(txt),
          'ok_steps': ok_steps,
          'tools': [str((s or {}).get('tool')) for s in steps if isinstance(s, dict)]}
    if len(steps) < min_steps:
        ev.update({'ok': False, 'reason': 'step=0 空完成, 本轮零工具调用',
                   'error': '空回执:本次没有任何工具调用(step=0),不认定完成'})
        return ev
    if not txt and ok_steps == 0:
        ev.update({'ok': False, 'reason': '无正文且无成功工具结果',
                   'error': '空回执:没有正文也没有成功的工具结果,不认定完成'})
        return ev
    ev.update({'ok': True, 'reason': '有证据'})
    return ev
# ===== patch-empty-receipt-20261222: 判定函数 end =====


def event_type(state, code='', landmark=''):
    # a08 20261222: 事件分类(卡住/完成/中断/报错/闲置)-SSE客户端直接按类处理
    lm = str(landmark or ''); st = str(state or ''); cd = str(code or '')
    if cd == 'E_STUCK' or lm.startswith('receipt_E_STUCK') or lm == 'stuck_breaker': return '卡住'
    if lm.startswith('receipt_OK') or st == 'OK': return '完成'
    if st == '中断' or cd == 'E2010' or lm in ('stopped', 'restart_interrupted'): return '中断'
    if st == '报错' or lm.startswith('receipt_E_NO_EVIDENCE') or cd[:1] == 'E': return '报错'
    if st == '闲': return '闲置'
    return '状态'


def _receipt_short(s, n=400):
    # RECEIPT-TAIL-20261223:回执截断保留头+尾,完善判断在尾部不许截丢
    s=str(s or '')
    return s if len(s)<=n else s[:250]+'\n…(中段截)\n'+s[-(n-260):]

def push_event(agent, name, state, code='', eid='', step=0, receipt='', landmark='', **kw):
    """状态变更与回执完成都推; 派单方挂 /api/events 等推送, 不轮询。"""
    ev = {'seq': 0, 'ts': int(time.time()*1000), 'agent': agent, 'name': name,
          'state': state, 'code': code, 'id': eid, 'step': step,
          'receipt': _receipt_short(receipt), 'landmark': landmark, 'boot_id': BOOT_ID}
    ev.update(kw)
    ev['ts_ms'] = ev['ts']  # a08: 事件时间戳(毫秒)
    # DOPT-20261223 c: agent/name/step/状态与全员表同源同一快照取值; state保留事件语义(完成/报错分类靠它),
    # live_state/live_step/live_id/live_task/stage是生成瞬间LIVE原值, 与status_table同一快照必对得上
    try:
        _snap = _live_snapshot(); _d = _snap.get(agent) or {}
        ev['name'] = ev.get('name') or _agent_name(agent)
        ev['live_state'] = _d.get('state','') or '闲'
        ev['live_step'] = int(_d.get('step') or 0)
        ev['live_id'] = str(_d.get('id') or '')
        ev['live_task'] = str(_d.get('task') or '')[:300]
        ev['stage'] = str(_d.get('last_cmd') or _d.get('step_note') or '')
        if _d and (not eid or str(_d.get('id') or '') == str(eid)):
            ev['step'] = ev['live_step']  # 同单事件步数=表里步数, 不再len(steps)与live步数差1
        elif _d and str(_d.get('state') or '') == '忙':
            ev['busy_id'] = ev['live_id']; ev['busy_step'] = ev['live_step']
            ev['busy_task'] = ev['live_task']; ev['busy_state'] = '忙'
        ev['status_table'] = status_table(_snap)
    except Exception:
        ev.setdefault('status_table', status_table())
    ev['etype'] = event_type(state, code, landmark)  # a08: 卡住/完成/中断/报错/闲置
    ev['table_order'] = '问题>闲置>忙'  # a08: 全员六字段表问题先闲后
    try: outbox_append(ev)  # a08 P0-1: 每条事件落outbox(未ACK不丢), 云端按seq补发
    except Exception: traceback.print_exc()
    try: ev['mid_push'] = push_main(ev)  # a08 20261222: 完成/报错/闲置 立刻推主助手
    except Exception: pass
    with EVENT_COND:
        if ev.get('seq'): EVENT_SEQ[0] = max(EVENT_SEQ[0], int(ev['seq']))  # pushfix: outbox已给seq不重写
        else: EVENT_SEQ[0] += 1; ev['seq'] = EVENT_SEQ[0]
        EVENT_RING.append(ev)
        if len(EVENT_RING) > 200: del EVENT_RING[:len(EVENT_RING)-200]
        EVENT_COND.notify_all()
    return ev
# ---------- a08 20261222 P0-1 云端最后一公里: outbox持久化(未ACK不丢)/断线补发/ACK/去重/序列重建 ----------
OUTBOX_PATH = os.path.join(BASE, 'event_outbox.json')
OUTBOX = {'next_seq': 1, 'items': [], 'acked_upto': 0}
OUTBOX_LOCK = threading.RLock()

def _outbox_wake_cloud():
    # 有新事件时写标记文件, 实时推送守护(local-agent/cloud_push.py, 出站WSS)监听它, 不轮询
    try:
        with open(os.path.join(BASE, 'outbox.notify'), 'w') as _f: _f.write(str(int(time.time() * 1000)))
    except Exception:
        pass

def outbox_load():
    try:
        d = json.load(open(OUTBOX_PATH, encoding='utf-8')) if os.path.exists(OUTBOX_PATH) else None  # pushfix: load()此时未定义,旧版NameError被吞致seq每次重启清零
        if isinstance(d, dict) and isinstance(d.get('items'), list):
            OUTBOX['next_seq'] = int(d.get('next_seq') or (max([int(x.get('seq') or 0) for x in d['items']] or [0]) + 1))
            OUTBOX['items'] = d['items']; OUTBOX['acked_upto'] = int(d.get('acked_upto') or 0)
    except Exception:
        pass
    try: EVENT_SEQ[0] = max(EVENT_SEQ[0], OUTBOX['next_seq'] - 1, OUTBOX['acked_upto'])
    except Exception: pass

def _outbox_save():
    try: save(OUTBOX_PATH, OUTBOX)
    except Exception: pass

def outbox_append(ev):
    # 统一消息信封: v/mid/seq/type/task_id/agent_id/ts_ms/payload(含六字段表)
    with OUTBOX_LOCK:
        seq = OUTBOX['next_seq']; OUTBOX['next_seq'] = seq + 1
        ev['seq'] = seq
        item = {'seq': seq, 'mid': 'ev-' + str(BOOT_ID) + '-' + str(seq), 'v': 1,
                'type': ev.get('etype') or '状态', 'task_id': str(ev.get('id') or ''),
                'agent_id': str(ev.get('agent') or ''), 'ts_ms': int(ev.get('ts_ms') or ev.get('ts') or 0),
                'etype': ev.get('etype') or '', 'payload': dict(ev)}
        OUTBOX['items'].append(item)
        if len(OUTBOX['items']) > 5000: del OUTBOX['items'][:len(OUTBOX['items']) - 5000]
        try: EVENT_SEQ[0] = max(EVENT_SEQ[0], seq)
        except Exception: pass
        _outbox_save()
    _outbox_wake_cloud()
    return item

def outbox_ack(seqs):
    _ss = set(int(q) for q in (seqs or []) if str(q).strip().lstrip('-').isdigit())
    with OUTBOX_LOCK:
        before = len(OUTBOX['items'])
        OUTBOX['items'] = [x for x in OUTBOX['items'] if int(x.get('seq') or 0) not in _ss]
        OUTBOX['acked_upto'] = max(int(OUTBOX['acked_upto'] or 0), max(_ss or [0]))
        _outbox_save()
    return {'ok': True, 'acked': before - len(OUTBOX['items']), 'pending': len(OUTBOX['items']), 'acked_upto': OUTBOX['acked_upto']}

def outbox_pending(since_seq=0):
    with OUTBOX_LOCK:
        return [x for x in OUTBOX['items'] if int(x.get('seq') or 0) > int(since_seq or 0)]
outbox_load()


def _live_snapshot():
    # DOPT-20261223 c: 全员表/事件主体/忙碌回执共用同一份LIVE快照, 不各读各的对不上
    with LOCK:
        _snap = {k: _pending_merge(k, dict(v)) for k, v in LIVE.items() if isinstance(v, dict)}
        for _pk in list(PENDING.keys()):  # SR:排队号没进LIVE也要在全员表显示排队+原因
            if _pk not in _snap: _snap[_pk] = _pending_merge(_pk, _live_default())
        return _snap

def _agent_name(aid):
    a = str(aid or '')
    return (str(int(a[1:])) + '号') if len(a) > 1 and a[0] == 'a' and a[1:].isdigit() else a

def status_table(snapshot=None):
    # a08 20261222: 每行 号|主任务几字|当前阶段几字|状态码|步数|上次任务几字 (空闲主任务写无、阶段写空); 问题先/后闲置
    snap = snapshot if isinstance(snapshot, dict) else _live_snapshot()
    def _s(v,n):
        v=str(v or '').replace(chr(10),' ').replace('|','/').replace(chr(92),'').strip()
        return v[:n]
    prob=[];idle=[];busy=[];queued=[]  # PENDING-IDLE-FIX
    _aids = sorted(set(['a%02d'%i for i in range(1,10)]) | set(snap.keys()),
                   key=lambda x: (0, int(x[1:])) if len(x) > 1 and x[0] == 'a' and x[1:].isdigit() else (1, x))
    for aid in _aids:
        d=snap.get(aid) or {};n=_agent_name(aid)
        st=d.get('state','') or '闲'; code=(d.get('last_code','') or '') or ('OK' if st=='OK' else '无')
        is_idle=(st=='闲')
        tk='无' if is_idle else (_s(d.get('task'),8) or '无')
        ph='' if is_idle else (_s(d.get('queue_reason') or d.get('last_cmd') or d.get('step_note'),16 if st=='排队' else 10) or '开工')
        pv=_s(d.get('prev_task') or ('' if is_idle else d.get('task')),8) or '无'
        line=n+'|'+tk+'|'+ph+'|'+code+'|步'+str(d.get('step',0) or 0)+'|上次'+pv
        if st=='排队': queued.append(line)  # PENDING-IDLE-FIX:排队单独列,不进闲置
        elif st=='中断' or code not in ('OK','无'): prob.append(line)  # pushfix: 闲置但报错/卡住也算问题,问题先
        elif is_idle: idle.append(line)
        else: busy.append(line)
    return '问题['+','.join(prob)+'] 排队['+','.join(queued)+'] 闲置['+','.join(idle)+'] 忙['+','.join(busy)+']'

def _busy_info(aid, snapshot=None):
    # DOPT-20261223 b: 忙/重复拒单带主任务原文+阶段+步数+状态, 与全员表同快照
    snap = snapshot if isinstance(snapshot, dict) else _live_snapshot()
    d = snap.get(aid) or {}
    return {'agent': aid, 'name': _agent_name(aid), 'state': d.get('state','') or '闲',
            'step': int(d.get('step') or 0),
            'stage': str(d.get('last_cmd') or d.get('step_note') or ''),
            'busy_id': str(d.get('id') or ''), 'busy_task': str(d.get('task') or ''),
            'prev_task': str(d.get('prev_task') or ''),
            'last_code': str(d.get('last_code') or ''), 'status_table': status_table(snap)}


def iter_events(since_seq=0, timeout=30):
    """生成器: 先补历史(>since_seq), 再挂住等新事件; 每15秒yield心跳注释。"""
    if since_seq > EVENT_SEQ[0]: since_seq = 0  # pushfix: 重启seq回退时旧since>当前seq,从头补发不漏推
    deadline = time.time() + timeout
    while True:
        with EVENT_COND:
            fresh = [e for e in EVENT_RING if e['seq'] > since_seq]
        for e in fresh:
            since_seq = e['seq']
            yield ('event', e)
        if time.time() >= deadline:
            yield ('heartbeat', None)
            deadline = time.time() + timeout
        with EVENT_COND:
            EVENT_COND.wait(timeout=min(4.0, max(0.1, deadline - time.time())))  # sse-opt-20261222: 15s->4s

RUNNING=set()
RUN_AGENT={}  # a08 20261222: rid->aid 运行中任务归属,同号忙拒新单用
MID_PUSH={'url':os.environ.get('A08_MAIN_PUSH_URL','http://127.0.0.1:8488/api/main/push'),  # a08 中转推送主助手目标(本地hub窗); 冒烟可用环境变量换测试接收端
          'timeout':0.8, 'since_ok':{}, 'last':{}}  # last: aid->上次已推事件(完成/报错/闲置才对主助手推一次)

def push_main(ev):
    # a08 20261222: 中转->主助手 立刻推(不轮询): 任一号 完成/报错/闲置 各推一条, 带全员六字段表+事件时戳
    try:
        et=str((ev or {}).get('etype') or '')
        if et not in ('完成','报错','闲置','卡住','中断'): return None  # pushfix: 步数用完=卡住必须推,旧版漏推
        aid=str(ev.get('agent') or '')
        if not aid: return None
        if '127.0.0.1:8488/api/main/push' in str(MID_PUSH.get('url') or ''):
            return 'sse-cloud-push'  # pushfix: 该自推端点不存在(404假推);真推送走8488 SSE->中转->云端守护event-wait
        last=MID_PUSH['last'].get(aid) or {}
        if last.get('seq')==ev.get('seq') and last.get('etype')==et: return None  # 同一事件不重推(忙->闲时live_set与run_agent双推去重)
        MID_PUSH['last'][aid]={'seq':ev.get('seq'),'etype':et}
        mid='mid-%s-%s-%s'%(BOOT_ID, ev.get('seq'), et)
        body={'v':1,'mid':mid,'seq':ev.get('seq'),'type':'中转推送','etype':et,'agent':aid,
              'task':str(ev.get('task') or '')[:120],'code':str(ev.get('code') or ''),
              'name':str(ev.get('name') or ''),'model':str(ev.get('model') or ''),'tool':str(ev.get('tool') or ''),
              'err_to_main':bool(ev.get('err_to_main')),'main_action':str(ev.get('main_action') or ''),
              'step':int(ev.get('step') or 0),'receipt':str(ev.get('receipt') or '')[:400],
              'ts_ms':int(ev.get('ts_ms') or ev.get('ts') or 0),'srv_received_ms':int(time.time()*1000),
              'event':ev, 'status_table':ev.get('status_table') or status_table()}
        def _do():
            t0=time.time()*1000
            try:
                rq=urllib.request.Request(MID_PUSH['url'], data=json.dumps(body, ensure_ascii=False).encode('utf-8'),
                                          headers={'Content-Type':'application/json','X-A08-Event-Type':et})
                with urllib.request.urlopen(rq, timeout=MID_PUSH['timeout']) as resp:
                    ack=json.loads(resp.read().decode('utf-8') or '{}')
                MID_PUSH['since_ok'][aid]=ev.get('seq')
                print('MIDPUSH aid=%s etype=%s seq=%s ms=%d ack_ms=%s mid=%s'%(aid,et,ev.get('seq'),int(time.time()*1000)-int(body['ts_ms']), ack.get('ms'), mid), flush=True)
            except Exception as e:
                print('MIDPUSH fail aid=%s etype=%s %s'%(aid,et,str(e)[:160]), flush=True)
        threading.Thread(target=_do, daemon=True).start()
        return mid
    except Exception:
        traceback.print_exc(); return None

DUP_DONE_TTL_S=3600  # a08: 同id刚完成多少秒内再派算重复(秒)
# ABH-PARALLEL-20261223 Ha定好帮手并行:不再全局一把锁。不同号/不同标签并行,同标签写操作串行防打架;
# 每号记自己的标签,后续snapshot/click/type自动落本号标签不抢当前页;别人正用浏览器时goto后台加载不抢前台。
BROWSER_LOCK=threading.RLock()  # 兼容旧名,不再作全局门
BROWSER_LOCKS={}; _BROWSER_LOCKS_GUARD=threading.Lock()
BROWSER_OWNER={}  # (executor,tabId/host) -> {aid,tool,ts}
BROWSER_TAB_OWNER={}  # (executor,tabId) -> aid
BROWSER_AGENT_TAB={}  # (executor,aid,host) -> tabId
BROWSER_AGENT_LAST={}  # (executor,aid) -> tabId
BROWSER_ACTIVE={}  # aid -> 正在跑的浏览器命令数
def _browser_lock(key):
    with _BROWSER_LOCKS_GUARD:
        return BROWSER_LOCKS.setdefault(key, threading.RLock())
def _browser_tool(name,args):
    if name=='hub_cmd': return str((args or {}).get('tool') or '')
    return name[8:] if name.startswith('browser_') else name
def _browser_record(executor,aid,tab_id,url=''):
    try:
        tid=int(tab_id)
    except Exception:
        return
    BROWSER_TAB_OWNER[(str(executor),tid)]=aid
    BROWSER_AGENT_LAST[(str(executor),aid)]=tid
    host=''
    try:
        from urllib.parse import urlparse as _up9
        host=(_up9(url or '').hostname or '').removeprefix('www.')
    except Exception: pass
    if host: BROWSER_AGENT_TAB[(str(executor),aid,host)]=tid
def _browser_key(executor,args,name):
    a=args if isinstance(args,dict) else {}
    inner=a.get('args') if isinstance(a.get('args'),dict) else {}
    tid=a.get('tabId') or a.get('tab_id') or inner.get('tabId') or inner.get('tab_id')
    url=a.get('url') or inner.get('url') or ''
    host=''
    try:
        from urllib.parse import urlparse as _up2
        host=(_up2(url).hostname or '').removeprefix('www.')
    except Exception: pass
    return (str(executor), str(tid or host or 'current'))
try: faulthandler.enable(open(os.path.join(BASE,'crash.log'),'a'))
except Exception: pass
# 实时状态+日志(Ha定2026-12-22:配置页能看每号在干嘛,执行的命令都能看到)
LIVE={}   # aid -> {state,task,executor,thinking,started,step,last_cmd,last_code,receipt}
PENDING={}  # PENDING-IDLE-FIX-20261223 aid->{id,task,ts} 已下单待派/排队:界面显示排队不许显示空闲
def _pending_prune(now=None):
    now=now or time.time()
    for _k in [k for k,v in list(PENDING.items()) if now-float(v.get('ts') or 0)>900]:
        PENDING.pop(_k,None)
def _pending_merge(aid,d):
    # 忙时以LIVE为准;闲但有待派单->排队(Ha:排队不许显示空闲)
    try:
        _pending_prune()
        _pd=PENDING.get(aid)
        if _pd and d.get('state')!='忙':
            d=dict(d); d['state']='排队'; d['task']=_pd.get('task',''); d['pending_id']=_pd.get('id','')
            d['pending_since']=_pd.get('ts',0); d['queue_reason']=_pd.get('reason','待派/排队中'); d['last_cmd']=d['queue_reason']
        return d
    except Exception:
        return d
LOGS={}   # aid -> 环形缓冲500条,纯内存不走硬盘(Ha定2026-12-22:实时日志走内存,长期写硬盘伤硬盘)
LAST_ERRORS={}  # aid -> 最近10条错误固定槽,不被普通日志挤掉
SLOW_STEP_MS = int(os.environ.get('LOCAL_AGENT_SLOW_MS') or 60000)
def _auto_slow():
    # a08-SLOW-AUTOTUNE-20261222: 阀值可热改,不用重启8488
    global SLOW_STEP_MS
    try:
        _p=os.path.join(BASE,'slow_step_ms.txt')
        if os.path.exists(_p):
            _v=int(open(_p).read().strip())
            if 1000<=_v<=600000: SLOW_STEP_MS=_v
    except Exception: pass
  # a08: 每步超阀记录阀值(ms), 只记不杀
# === RESTART_LIVE_V1 (Ha 2026-12-22 P0: 8488重启丢单/live清零) ===
BOOT_ID = time.strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6]
LIVE_KEYS = ('state','task','prev_task','executor','thinking','started','step','last_cmd','last_code','receipt','id','boot_id')  # a08:加prev_task=上次任务,重启不清
def _live_default():
    return {'state':'闲','task':'','prev_task':'','executor':'','thinking':'','started':0,'step':0,
            'last_cmd':'','last_code':'','receipt':'','id':'','boot_id':BOOT_ID}
def _persist_live(aid, d):
    # 只落每号最后状态快照几条字段,不落实时日志正文;重启后live不清零
    try:
        st = load(STATE, {})
        snap = {k: d.get(k, _live_default().get(k)) for k in LIVE_KEYS}
        _old = (st.get('live') or {}).get(aid) or {}
        if not str(snap.get('prev_task') or '').strip() and str(_old.get('prev_task') or '').strip():
            snap['prev_task'] = _old['prev_task']  # a08:空快照不许把上次任务洗掉
        snap['updated'] = ts_ms()
        st.setdefault('live', {})[aid] = snap
        st['boot_id'] = BOOT_ID
        save(STATE, st)
    except Exception:
        pass
# P03-RECOVERY-20261222: 终态必落task_state+已落地步记账,重启只续未落地不重放终态
def _finish_task_state_by_id(rid,status,step):
    try:
        st=load(STATE,{}); hit=False
        for _sv in (st.get('sessions') or {}).values():
            _ts=(_sv or {}).get('task_state') or {}
            if str(_ts.get('task_id') or '')==str(rid):
                _ts.update({'status':str(status or 'TERMINAL'),'current_step':int(step or 0),'next_action':'none','finished_at':ts_ms()}); hit=True
        if hit: save(STATE,st)
    except Exception: pass
def _landed_step(skey,rid,n,tool,code,ok,summary):
    try:
        st=load(STATE,{}); _ts=((st.get('sessions') or {}).get(skey) or {}).get('task_state') or {}
        if str(_ts.get('task_id') or '')==str(rid):
            _ts['current_step']=int(n); _ts.setdefault('landed',[]).append({'n':int(n),'tool':str(tool),'code':str(code or ''),'ok':bool(ok),'summary':str(summary)[:160]}); save(STATE,st)
    except Exception: pass
def recover_from_restart():
    st = load(STATE, {}); sess = st.get('sessions') or {}; n = 0; rec = []
    # a08 20261222: 重启后从state.json的live快照灌回各号,闲的也保留步数+上次任务(不再步0/上次无)
    for _aid,_sn in ((st.get('live') or {}).items()):
        if _aid not in LIVE and isinstance(_sn,dict):
            LIVE[_aid]=dict(_live_default(),state='闲',task='',prev_task=str(_sn.get('prev_task') or _sn.get('task') or '')[:300],
                            step=int(_sn.get('step') or 0),executor=_sn.get('executor') or '',last_cmd=_sn.get('last_cmd') or '',boot_id=BOOT_ID)
    for skey, _sess in sess.items():
        _ts = _sess.get('task_state') or {}
        if _ts.get('status') not in ('RUNNING', 'VERIFYING'):
            continue
        aid = _ts.get('agent_id') or skey.split(':')[0]
        if str(_ts.get('task_id') or '') in (st.get('done') or {}):
            _dr=(st.get('done') or {}).get(str(_ts.get('task_id') or '')) or {}
            _ts.update({'status':str(_dr.get('code') or 'TERMINAL'),'next_action':'none'}); continue
        new = 'INTERRUPTED_BY_RESTART' if _ts['status'] == 'RUNNING' else 'NEEDS_RECONCILIATION'
        _ts['status'] = new; _ts['next_action'] = 'resume_by_supervisor'
        _ts['interrupted_at_boot'] = BOOT_ID
        _ts['interrupted_at'] = ts_ms()
        snap = (st.get('live') or {}).get(aid) or {}
        item = {'agent': aid, 'task_id': _ts.get('task_id') or '', 'status': new,
                'task': str(snap.get('task') or _ts.get('goal') or '')[:300],
                'executor': _ts.get('executor_id') or snap.get('executor') or '', 'landed': _ts.get('landed') or [],
                'window_id': _ts.get('window_id') or '', 'step': _ts.get('current_step', 0) or 0,
                'last_cmd': snap.get('last_cmd') or '', 'session_key': skey}
        rec.append(item); n += 1
        LIVE[aid] = dict(_live_default(), state='中断', task=item['task'], executor=item['executor'],
                         step=item['step'], last_code=new, id=item['task_id'],
                         last_cmd=item['last_cmd'],
                         receipt='重启前RUNNING已标中断;同id+resume可续派,不自动重放')
        log_event(aid, '重启', f"boot={BOOT_ID} 残留RUNNING-> {new} id={item['task_id']} step={item['step']} 可续派(同id+resume,不自动重放)")
        try: push_event(aid, '', '中断', code=new, eid=item['task_id'], step=item['step'], receipt='重启前RUNNING已标中断', landmark='restart_interrupted')
        except Exception: pass
    st['boot_id'] = BOOT_ID
    st['boot_seq'] = int(st.get('boot_seq', 0)) + 1
    st['interrupted'] = rec
    st['boots'] = (st.get('boots') or [])[-9:] + [{'boot_id': BOOT_ID, 'ts': ts_ms('%m-%d '), 'interrupted': n}]
    save(STATE, st)
    for it in rec: _persist_live(it['agent'], LIVE.get(it['agent']) or {})
    return n, rec
# ==== AUTO_RESUME_V1 a08 2026-12-22: 重启后未做完任务自动同id续派(resume=1,不重放已完成步骤) ====
def _resume_task_text(skey):
    try:
        st = load(STATE, {}); sv = (st.get('sessions') or {}).get(skey) or {}
        _ts0 = sv.get('task_state') or {}
        _full = str(_ts0.get('task_full') or _ts0.get('goal') or '').split('[重启续派]')[0].strip()
        if _full: return _full[:4000]
        for m in reversed(sv.get('history') or []):
            if m.get('role') == 'user':
                t = str(m.get('content') or '')
                if t.startswith(('[步数','[重启续派]','[技能')): continue
                if t.startswith('[工作文件夹]') and chr(10) in t: t = t.split(chr(10), 1)[1]
                i = t.find('【技能包】')
                if i >= 0: t = t[:i]
                return t.strip()[:4000]
    except Exception: pass
    return ''
def _resume_body(it, task):
    rid = str(it.get('task_id') or ''); step = int(it.get('step') or 0); skey = str(it.get('session_key') or '')
    sess = skey.split(':', 2)[2] if skey.count(':') >= 2 else ''
    _landed = it.get('landed') or []
    _ls = ';'.join(str(x.get('n'))+':'+str(x.get('tool'))+':'+str(x.get('code'))+' '+str(x.get('summary') or '')[:60] for x in _landed[-15:])
    note = (chr(10) + '[重启续派] 同id=' + rid + ' resume=1;重启前已落地' + str(len(_landed)) + '步[' + _ls + '];只续未落地部分,禁止重放已落地步/已生效副作用,先核对落点再干剩下的。')
    return {'agent': it.get('agent'), 'task': task + note, 'executor': it.get('executor') or '默认', 'id': rid, 'resume': 1, 'session': sess}
def _resume_targets():
    st = load(STATE, {}); sess = st.get('sessions') or {}; out = []; skip = []
    for it in (st.get('interrupted') or []):
        skey = str(it.get('session_key') or ''); rid = str(it.get('task_id') or '')
        ts = ((sess.get(skey) or {}).get('task_state') or {})
        if not it.get('agent') or not rid: continue
        if rid in (st.get('done') or {}) or str(ts.get('task_id') or '') != rid or ts.get('status') not in ('INTERRUPTED_BY_RESTART', 'NEEDS_RECONCILIATION'):
            skip.append(rid); continue  # 陈旧中断项(该会话已跑新任务)不续派
        out.append(it)
    return out, skip
def auto_resume_interrupted(delay=0.5):
    time.sleep(delay)
    for _ in range(20):
        try:
            urllib.request.urlopen('http://127.0.0.1:8488/api/live', timeout=3).read(32); break
        except Exception: time.sleep(0.5)
    try:
        items, skip = _resume_targets()
    except Exception as e:
        print('auto_resume read fail', e, flush=True); return {'ok': False, 'err': str(e)[:120]}
    log_event('a01', '续派', 'auto_resume boot=' + BOOT_ID + ' 待续=' + str(len(items)) + ' 跳过陈旧=' + str(len(skip)) + ' ' + str(skip)[:120])
    done = []
    for it in items:
        _pe = _paused_entry(it.get('agent') or '')  # RATE-LIMIT-BREAKER:重启续派不绕过429标记
        if _pe:
            log_event(it['agent'], '续派', '重启自动续派被429标记拦住 id=' + str(it.get('task_id')) + ' 未调模型,等Ha同意去掉标记')
            try: push_event(it['agent'], _pe.get('name','') or '', '报错', code='E_AGENT_PAUSED',
                            eid=str(it.get('task_id') or ''), step=int(it.get('step') or 0),
                            receipt=('429标记拦截:重启自动续派未执行,%s(%s)模型%s已被禁,等Ha同意去掉标记再用,活转闲号'
                                     % (_pe.get('name',''), it['agent'], _pe.get('model','')))[:400],
                            landmark='rate_limit_resume_blocked', model=_pe.get('model',''),
                            err_to_main=True, paused=_pe,
                            main_action='已先禁,报Ha;等Ha同意去掉标记,不要重试该号,活转闲号')
            except Exception: pass
            continue
        task = _resume_task_text(it.get('session_key') or '') or str(it.get('task') or '')
        if not task: continue
        body = _resume_body(it, task)
        try:
            req = urllib.request.Request('http://127.0.0.1:8488/api/run', data=json.dumps(body).encode('utf-8'), headers={'Content-Type': 'application/json'})
            r = urllib.request.urlopen(req, timeout=900).read().decode('utf-8', 'replace')
            log_event(it['agent'], '续派', '重启自动同id续派 boot=' + BOOT_ID + ' id=' + str(it['task_id']) + ' resume=1 已做' + str(it.get('step', 0)) + '步不重放 -> ' + r[:160])
            done.append(str(it['task_id']))
        except Exception as e:
            log_event(it['agent'], '续派', '重启自动续派失败 id=' + str(it.get('task_id')) + ' ' + str(e)[:160])
    return {'ok': True, 'resumed': done, 'skipped': skip}# ==== AUTO_RESUME_V1 END ====
def ts_ms(fmt='%H:%M:%S'):
    """strftime 结果再拼三位毫秒，产出 HH:MM:SS.mmm（传入前缀 fmt 一并保留）。"""
    _n = time.time()
    return time.strftime(fmt, time.localtime(_n)) + ('.%03d' % int((_n % 1) * 1000))


def now_unix():
    """亚秒纪元时间戳；消费端 time.time()-ts_unix 即得端到端毫秒。"""
    return time.time()


def log_event(aid, kind, text, dirs=None):
    _auto_slow() if kind=='派单' else None  # a08-SLOW-AUTOTUNE 进单前重读阀值,下次派单即生效
    ts=ts_ms()
    t=str(text)
    if len(t)>800: t=t[:800]+'...[truncated]'
    with LOCK:
        LOGS.setdefault(aid,[]).append({'ts':ts,'kind':kind,'text':t})
        LOGS[aid]=LOGS[aid][-500:]
        if kind in ('回执','结果') and ('E2' in t or 'E1' in t or 'E3' in t or 'E_STUCK' in t or 'ok=False' in t):
            LAST_ERRORS.setdefault(aid,[]).append({'ts':ts,'kind':kind,'text':t})
            LAST_ERRORS[aid]=LAST_ERRORS[aid][-10:]
def live_set(aid, **kw):
    with LOCK:
        d=LIVE.setdefault(aid,_live_default())
        if aid not in LIVE:  # a08:内存里没有此号时先从state快照灌回,不允许拿空默认把上次任务/步数洗掉
            _sx=((load(STATE,{}) or {}).get('live') or {}).get(aid) or {}
            LIVE[aid]=dict(_live_default(), prev_task=str(_sx.get('prev_task') or _sx.get('task') or '')[:300], step=int(_sx.get('step') or 0), last_cmd=_sx.get('last_cmd') or '', executor=_sx.get('executor') or '')
        # IDLE-RACE-FIX-20261223:旧单终态置闲不许清新单的忙(id对不上直接忽略)
        if kw.get('state') in ('闲','中断') and kw.get('id') and d.get('id') and str(kw.get('id'))!=str(d.get('id')) and d.get('state')=='忙':
            return d
        if 'state' not in kw and kw.get('id') and str(kw.get('id'))==str(d.get('id') or '') and d.get('state')=='闲' and not d.get('receipt'):
            kw=dict(kw); kw['state']='忙'  # 步更新自愈:被误清成闲的在跑单恢复忙
        _prev=d.get('state')
        if kw.get('task') and str(kw.get('task')).strip()!=(str(d.get('task','') or d.get('prev_task',''))).strip():
            d['prev_task']=str(d.get('task','') or d.get('prev_task','') or '')[:300]  # a08:换新任务前先把上单存进上次任务
        d.update(kw)
        if d.get('state')=='忙': PENDING.pop(aid,None)  # PENDING-IDLE-FIX:真开工清排队
        _now=time.time(); _snap=(d.get('state')!=_prev) or (d.get('state') in ('闲','中断')) or (_now-d.get('_snap_ts',0)>=2.0)  # PATCH_LIVE_TERM
        if _snap: d['_snap_ts']=_now
    if _snap: _persist_live(aid,d)
    # EVENT_BUS_V1: 每次状态变更即推(闲/忙/报错/中断都走这里)
    try:
        _d = LIVE.get(aid) or {}
        push_event(aid, _d.get('name','') or '', _d.get('state',''), code=_d.get('last_code','') or '',
                   eid=_d.get('id','') or '', step=_d.get('step',0) or 0,
                   receipt=_d.get('receipt','') or '', landmark='live_set', status_table=status_table())
    except Exception:
        pass
    return d

def _normalize_args(a):
    import json as _j
    changed=False
    if isinstance(a,dict): return a,False,True
    if a is None: return {},True,True
    if isinstance(a,str):
        s=a
        for _ in range(3):
            try: o=_j.loads(s)
            except Exception: break
            if isinstance(o,dict): return o,True,True
            if isinstance(o,str): s=o; changed=True; continue
            break
        return {},changed,False
    return {},True,False

def cmd_summary(fn,args):
    args,_ch,_ok=_normalize_args(args)
    if fn=='pull_file':
        return (f"pull_file {args.get('src_executor') or '派单'}:{args.get('src_path','')} -> "
                f"{args.get('dst_path') or args.get('dst_name') or '本号成品'}")
    if fn=='hub_cmd':
        a=args.get('args') or {}
        if isinstance(a,str): a=_normalize_args(a)[0]
        core=a.get('command') or a.get('code') or a.get('path') or a.get('url') or ''
        return f"hub_cmd {args.get('kind','')}/{args.get('tool','')} executor={args.get('executor') or '派单'} {str(core)[:220]}"
    return fn+' '+json.dumps(args,ensure_ascii=False)[:260]


# 技能+MCP说明: 只在开新窗口首单发给模型,续旧窗口不重复发(照客户端)。
# 置前/卡住咨询写死在这里和工具说明里,派单不再每次提醒。
SKILL = ("你是Ha本地后台执行代理。整单自主跑完,出错才报,不一步一回。"
        "工具直接调,去哪台由中转代码定,你不用选不用问;"
        "窗口复用(Ha定2026-12-22):有旧窗口用旧,不一直开新;同号默认续老窗口,关联续做更续老,只有派单明写新窗口才开新;浏览器同站已有标签复用旧标签置前,禁一直开新标签;网页只用browser工具(好帮手内置鼠标按snapshot ref,ref是数字),禁桌面点网页;"
        "hub_cmd的args必须是对象不是字符串;desktop screenshot回执自带path/bytes/width/height,拿到直接回报,不要再用别的工具查大小;"
        "拉文件/截图回本地只调pull_file一次(src_path,不填dst默认落本号成品),后端自己分块并行拉+MD5验;禁自己拼python分块、禁自己调relay_client、"
        "浏览器独占排队(SR-20261223):AI好帮手同时只放一个号控浏览器,其余浏览器单中转自动排队续跑,你不用抢不用等;轮到你goto置前给Ha看,回执带tabId+title+url;"
        "读页面正文用browser_snapshot text=true;发送消息先type填字再browser_press Enter或点发送键ref;但问Gemini/ChatGPT/Grok禁自己type/evaluate填字发送,只调ask_web_ai(工具层拦E_ASK_WEB_AI_ONLY)。"
        "没回执不报完成。回执标准(Ha定2026-12-22,必须明明白白):必含做好没(ok)/哪里有问题(无写无,有写卡在哪+错误码)/数字证据(大小字节/MD5/ms/title+url/foreground/exitCode实测数,禁只回OK)/落点(Ha本地完整路径)。成品/截图直接拉Ha本地(如桌面模1)不经云端转发,落本号成品后不自动打开、不弹窗(Ha定2026-12-22自动打开不科学),只在回执里报落点完整路径+收件箱8488/#inbox;成品统一命名时间_号别_任务_原名,后端自动改名登记收件箱,Ha在收件箱看缩略图点击才打开;检帧检图本地检测只回小数字(帧数/清晰度/色差/合格否)不传图。"
        "问网页AI(Gemini/ChatGPT/Grok读回复或发问):只调ask_web_ai一次(后端复合完成开原会话/发送/等静默/DOM直读/写文件),禁自己goto/snapshot/click/type/wait分步探查,禁连环snapshot/sleep;回执带output_path+bytes+reply_chars直接报。""snapshot单步<=1次,同页连2次无变化就停。单任务<=20步,问网页AI单步数下限16轮,ask_web_ai一调用算一步(填字+点发送+验输入清空/生成中/正文增长+等回复+DOM读回后端一次完成,不被步数截断);没验到发送回E_SEND_NOT_VERIFIED、正文没增长回E_NO_REPLY_GROWTH,都不许假完成,E_STUCK落盘不算问到。一轮可发多个工具调用,后端并行执行一次回全部,独立动作同轮发别串行等。"
        "遇到问题/状态不对不许停下发呆:同工具同错误码连错2次、或状态与预期不符,立刻停下报中转转主助手:卡在哪+证据(错误码/回执/页面标题)+可选选项,不许自己乱试烧步数。"
        "技能同客户端:常用技能目录常驻system(name|何时用|文件|hash),description是触发键,语义命中自己file_read读全文,简单临时活不用技能直接干,目录哈希变调度通知重读。"
        "思考模式跟客户端对齐:派单thinking字段选,小任务off不思考,长/大/紧任务high思考。"
        "工作文件夹(Ha定):总文件夹在后台配置页由Ha选(如D:\\模型),下面按号分1号/2号/3号/4号子文件夹;你的所有数据都落本号文件夹:成品/截图落本号\\成品,临时数据(中间文件/抽帧/缓存/日志)分类落本号\\临时,不许散落桌面/TEMP/别号文件夹;回执落点写本号文件夹完整路径。"
        "STOPPED立刻停。验证码/密码/UAC/付费开机充值批量归Ha,先停回报。密钥不输出。中文大白话先结果带数字。")
CORE = SKILL  # 兼容旧引用;实际发送见 run_agent 新/旧窗口逻辑

# ---------- 三端发送/压缩对齐(查中转代码+客户端配置,2026-12-22) ----------
# TRAE(8480): 任务存云端会话,中转游标只补发新消息增量上游(history_id_list上限1000),
#   客户端每轮发全量messages作事实来源;中转tok到40000后台预摘要(TRAE_SUMMARY_TOK)。
# WorkBuddy(8460): 全量messages发,中转带X-Conversation-ID走上游前缀缓存,不压缩。
# 千问(8470): 无状态全量透传,ctx flash/pro/qwen4-max=1M,部分模型200k,中转不压缩。
# Cherry客户端压缩: compress.enabled=true, threshold_percent=80, truncate_threshold=50000。
PROFILES = {
    'trae':      {'send': 'cloud-incremental', 'compact_tok': 40000,  'ctx': 200000},
    'workbuddy': {'send': 'full',              'compact_tok': 40000,  'ctx': 200000},
    'qwen':      {'send': 'full-stateless',    'compact_tok': 100000, 'ctx': 1000000},
}
QWEN_CTX_200K = ('qwen3.7', 'deepseek-flash', 'deepseek-v4-pro', 'deepseek-v4-flash',
                 'step-', 'ling-', 'kimi-')
def provider_kind(pid, prov):
    name, base = prov.get('name',''), prov.get('base','')
    if name.startswith('TRAE') or ':8480' in base: return 'trae'
    if name.startswith('WorkBuddy') or ':8460' in base: return 'workbuddy'
    return 'qwen'
def profile_for(pid, prov, mid):
    kind = provider_kind(pid, prov)
    prof = dict(PROFILES[kind]); prof['kind'] = kind
    ctx = int((prov.get('ctx') or {}).get(mid) or 0)
    if ctx > 0:
        prof['ctx'] = ctx
        prof['compact_tok'] = int(ctx * 0.8)  # Cherry按每模型context_window的80%提前压缩,不等满
    elif kind == 'qwen' and mid.startswith(QWEN_CTX_200K):
        prof['ctx'] = 200000; prof['compact_tok'] = int(200000 * 0.8)
    return prof
def est_tokens(msgs):
    return sum(len(json.dumps(m, ensure_ascii=False)) for m in msgs) // 3
