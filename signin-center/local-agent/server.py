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
SKILLS_HASH = hashlib.sha256(SKILL.encode('utf-8')).hexdigest()[:16]
# P0-2-20261222 派单规矩+技能索引:前置6句/02必带+最多2/关键词+排除+依赖/认领账本(aid+session+hash)
SKILLS_DIR = 'D:/模型/技能库'
FRONT_RULES = ('必须遵守：1.简单临时活(一步能完:写文件/查状态/小改)不用技能不用读目录直接干;复杂活本单技能全文已随单装入上下文(loaded_skill),照着做不用再读;常驻全目录里发现更相关技能自己file_read读;服务器/路由器/隧道/中转/签到中心出问题先kb_search搜本地知识库再动手。'
               '2.报错或找不到入口先搜索换词自解、修bug补技能，试两次未果把全部内容返回中转。'
               '3.断线、超时、中断立刻报中转并续上原单。'
               '4.只改点名文件，不全盘搜、不空转、不轮询等待。'
               '5.步数将尽先落盘写回执，不硬撑探索。'
               '6.回执写主任务、步数、阶段、结果数字、错误码、下一步。干活中不完善技能/知识库,先把活干完落盘;干完再判断值不值:会复用/踩了坑/方法变了/技能错了才完善(改错删旧合并瘦身,回执写文件+新hash),一次性/已完美/没新东西不值当就不完善(回执写无需完善+原因),不许为完善耽误主任务和步数。'
               '7.铁规矩:想清干嘛/在干嘛/有无技能;卡住先自解把活干完,解法干完后值当才写回技能下次不犯;没技能且这类活会再来,干完照00-技能规范模板自总结补技能并跑skill_lint,不值当不补,实在不行全内容返回。目录哈希变了调度会通知并附新目录,先看新目录再干。')
DISPATCH_RULES = FRONT_RULES
_SEARCH_SKILL = '02-多维度搜索.md'
_TOOL_SKILL = '04-电脑控制-执行器.md'  # Ha定:执行器就是他们的工具,每单必带必读
_GENERIC_KW = {'问', '打开', '文件', '修', '停', '通用', '验收', '链接', '状态', '进度', '报错', '卡住', '签到', '额度', '巡检', '收件箱', '8488', '中转', '合成', '灰底'}
# 文件 -> (排除词:命中即否决, 依赖:选中后优先补入, 动作词:命中加权, 补关键词)
_SKILL_META = {
 '01-浏览器操作-AI好帮手.md': (('文件夹', '桌面', '剪映'), (), ('点击', '填写', '切标签'), ()),
 '03-修代码找根.md': (('剪辑', '剪映'), (), ('修复', '排查'), ('server.py', '派单规矩', '技能索引')),
 '04-电脑控制-执行器.md': ((), (), ('截图', '置前'), ()),  # 必带,不许排除词否决
 '05-剪辑.md': (('检帧', '抽帧'), (), ('导入素材', '导出视频'), ()),
 '06-识别检图.md': (('剪映', '转场'), (), ('抽帧', '检帧'), ('接点',)),
 '08-问Gemini.md': (('ChatGPT', 'Grok'), ('01-浏览器操作-AI好帮手.md',), ('咨询',), ()),
 '09-问ChatGPT.md': (('Gemini', 'Grok'), ('01-浏览器操作-AI好帮手.md',), ('咨询',), ()),
 '10-问Grok.md': (('Gemini', 'ChatGPT'), ('01-浏览器操作-AI好帮手.md',), ('咨询',), ()),
 '11-搜GitHub.md': ((), ('01-浏览器操作-AI好帮手.md',), ('搜仓库', '找仓库'), ('UI组件', '组件库')),
 '12-收件箱8488.md': (('派单', 'api/run'), (), ('打开收件箱',), ('收件箱8488',)),
 '14-签到-TRAECN.md': (('WorkBuddy', '千问'), ('18-签到中心.md',), (), ()),
 '15-签到-WorkBuddy.md': (('TRAE', '千问'), ('18-签到中心.md',), (), ()),
 '16-签到-千问办公.md': (('TRAE', 'WorkBuddy'), ('18-签到中心.md',), (), ()),
 '17-中转8488派单接口.md': (('收件箱', 'inbox'), (), ('派单',), ('server.py',)),
 '17-中转收件箱8488.md': (('派单', 'api/run'), (), (), ()),
 '20-AutoDL.md': (('魔搭', '仙宫云'), ('26-人像替换共同部分.md',), ('选卡', '找镜像', '开机'), ('镜像',)),
 '23-人像替换合成.md': ((), ('26-人像替换共同部分.md',), (), ()),
 '24-魔搭ModelScope.md': (('AutoDL', '仙宫云'), ('26-人像替换共同部分.md',), ('开机',), ()),
 '25-仙宫云.md': (('AutoDL', '魔搭'), ('26-人像替换共同部分.md',), ('开机',), ()),
}
_FALLBACK_SKILL_INDEX = [('08-问Gemini.md', ('Gemini', '问Gemini')), ('09-问ChatGPT.md', ('ChatGPT', '问ChatGPT')), ('10-问Grok.md', ('Grok', '问Grok')), ('11-搜GitHub.md', ('GitHub', '搜GitHub')), ('01-浏览器操作-AI好帮手.md', ('浏览器', '网页', '标签', '好帮手', '点按钮', '填表', '读回复')), (_SEARCH_SKILL, ('搜索', '查资料', '找根', '调研')), ('03-修代码找根.md', ('bug', 'E_STUCK', '改代码')), ('07-回执与状态.md', ('回执', '汇报'))]
def _load_skill_index():
    out = []
    try:
        t = open(SKILLS_DIR + '/技能列表.md', encoding='utf-8').read()
        for num, nm, cat, desc, kw, fn in re.findall(r'^\|\s*([0-9]+[a-z]?)\s+([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?\.md)\s*\|', t, re.M):
            kws = tuple(k.strip() for k in re.split(r'[/,，]', kw) if k.strip())
            if kws and os.path.exists(SKILLS_DIR + '/' + fn) and fn not in [x[0] for x in out]:
                out.append((fn, kws, desc.strip(), nm.strip()))
    except Exception:
        out = []
    return out or _FALLBACK_SKILL_INDEX
SKILL_INDEX = _load_skill_index()
SKILL_INDEX_COUNT = len(SKILL_INDEX)
# SKILL-INDEX-RELOAD-20261222: 技能列表改了自动重载,不用重启8488
_SKILL_LIST_PATH = SKILLS_DIR + '/技能列表.md'
try:
    _SKILL_INDEX_MTIME = os.path.getmtime(_SKILL_LIST_PATH)
except Exception:
    _SKILL_INDEX_MTIME = 0
def _maybe_reload_skill_index():
    global SKILL_INDEX, SKILL_INDEX_COUNT, _SKILL_INDEX_MTIME
    try:
        mt = os.path.getmtime(_SKILL_LIST_PATH)
    except Exception:
        return
    if mt != _SKILL_INDEX_MTIME:
        _SKILL_INDEX_MTIME = mt
        SKILL_INDEX = _load_skill_index()
        SKILL_INDEX_COUNT = len(SKILL_INDEX)
def _kw_weight(k):
    if k in _GENERIC_KW:
        return 0.5
    return 3.0 if len(k) >= 4 else (2.0 if len(k) >= 2 else 1.0)
def pick_skills(task, n=4):
    """02+04必带必读 + 最多2个任务技能(n含必带2个)。关键词加权+动作加权,排除词否决(04除外),依赖优先于弱命中补入。"""
    _maybe_reload_skill_index()
    t = str(task or '')
    tl = t.lower()
    scored = []
    _no_browser = any(x in t for x in ('不用浏览器','不要浏览器','不用AI好帮手','不要AI好帮手','不用好帮手','不打开浏览器'))
    for _ent in SKILL_INDEX:
        fn, kws = _ent[0], _ent[1]
        if fn in (_SEARCH_SKILL, _TOOL_SKILL):
            continue
        if _no_browser and fn in ('01-浏览器操作-AI好帮手.md','08-问Gemini.md','09-问ChatGPT.md','10-问Grok.md'):
            continue  # 否定词排除:说不用浏览器不命中浏览器技能
        excl, deps, acts, extra = _SKILL_META.get(fn, ((), (), (), ()))
        if any(e.lower() in tl for e in excl):
            continue
        score = sum(_kw_weight(k) for k in tuple(kws) + tuple(extra) if k.lower() in tl)
        score += 2.0 * sum(1 for a in acts if a.lower() in tl)
        if score >= 2.0:
            scored.append((-score, fn))
    ranked = [fn for _, fn in sorted(scored)]
    picked = [_SEARCH_SKILL, _TOOL_SKILL]
    for fn in ranked:
        if len(picked) >= n:
            break
        if fn in picked:
            continue
        picked.append(fn)
        for dep in _SKILL_META.get(fn, ((), (), (), ()))[1]:  # 依赖紧跟主技能,挤掉弱命中
            if len(picked) < n and dep not in picked and os.path.exists(SKILLS_DIR + '/' + dep):
                picked.append(dep)
    return picked[:n]
def available_skills_block(task, already=None, only=None, hist=None):
    # TRAEFIX/Cherry对齐: system清单 名字+描述+完整路径,命中2-4个(02+04必带),不发全文
    done = {str(x).strip() for x in (already or []) if str(x).strip()}
    meta = {e[0]: ((e[2] if len(e)>2 else '') + ' 何时用/触发词:' + '/'.join(list(e[1])[:8]), e[3] if len(e)>3 else e[0]) for e in SKILL_INDEX}  # description=干嘛+何时用+触发词,保证命中
    lines = ['<available_skills>']
    _files = list(only) if only is not None else pick_skills(task)
    _cath=_catalogue_hash(); _prev_cath,_prev_ent=_catalogue_in_history(hist)
    _cat_changed=(_prev_cath!=_cath)
    if only is not None and not _files and not _cat_changed:
        return ''  # CHERRY-WIN:技能和目录哈希都没变,不重发
    for f in _files:
        desc, nm = meta.get(f, ('', f))
        if not desc:
            desc = '必带技能,未读先读全文再干活' if f in (_SEARCH_SKILL,_TOOL_SKILL) else '任务相关技能,命中先读全文'
        lines.append('- name: %s' % f)
        lines.append('  description: %s%s' % (desc[:90], '(全文已装入)'))
        lines.append('  path: %s/%s' % (SKILLS_DIR, f))
        lines.append('  hash: %s' % _skill_hash(f))  # CHERRY-WIN:content_hash判更新,同Cherry agent_global_skill.content_hash
    lines.append('</available_skills>')
    lines.append('技能渐进披露(自己发觉):本单命中技能全文已装入loaded_skill照着做不用再读;常驻全目录发现更相关自己file_read读,无关不读。硬性技能(02搜索/04工具)每单必带全文;可选技能按目录自己认领。没相关技能:按02搜索+00-技能规范模板自总结补技能并跑skill_lint,能补就补不能就不补,自我诊断完善;有bug先绕过把活干完,干完值当再补技能,不停下报调度;实在不行把全部内容(任务+搜了什么+卡在哪+已试)返回。技能本身没问题就不动它;卡住/延迟先找原因干完,干完值当才把注意点补进技能。完善不是只往上补:改错的、删旧的、合并重复的、瘦身控制大小,不越补越大吃token;不值当不完善。')
    # SKILL-PRELOAD-20261223:命中技能全文首轮装入,不靠拦回重想;同窗口同hash不重发(only已过滤),更新才发新版,新会话同旧会话
    for f in _files:
        try: _body=open(SKILLS_DIR+'/'+f,encoding='utf-8',errors='replace').read()[:9000]
        except Exception: _body=''
        if _body: lines.append('<loaded_skill name="%s" hash="%s">\n%s\n</loaded_skill>' % (f,_skill_hash(f),_body))
    _others=list(SKILL_INDEX)  # CAT-HASH:目录含全部技能,哈希对比才不误报新增
    if _cat_changed and _prev_cath:
        _now={e[0]:_skill_hash(e[0]) for e in SKILL_INDEX}
        _chg=[f for f,h in _now.items() if f in _prev_ent and _prev_ent[f]!=h]
        _new=[f for f in _now if f not in _prev_ent and f not in _files]
        _gone=[f for f in _prev_ent if f not in _now]
        lines.append('[目录已更新]技能目录哈希 %s->%s,先重读system新目录再干;变了:%s 新增:%s 没了:%s。变了的技能旧印象作废,用到先file_read读新版。'%(_prev_cath,_cath,','.join(_chg) or '无',','.join(_new) or '无',','.join(_gone) or '无'))
    # 目录已常驻system(_catalogue_block),user只带更新通知+命中全文,不重复发目录省token
    return '\n'.join(lines)
def skill_line(task, already=None):
    return available_skills_block(task, already)
def dispatch_tail(task):
    return skill_line(task)
def append_rules(text, task='', already=None):
    """规矩在前(6句<=220字),指令在后,技能行最后;已带不重复。"""
    t = str(text or '')
    if '必须遵守：1.先认领本单技能' in t:
        return t
    return FRONT_RULES + '\n指令：' + t  # TRAEFIX技能清单走system,不再user尾巴附文件名
def skill_note(task, already=None):
    return skill_line(task, already)
_CLAIM_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'skills_claimed.json')
def _skill_hash(fn):
    try:
        return hashlib.md5(open(SKILLS_DIR + '/' + fn, 'rb').read()).hexdigest()[:12]
    except Exception:
        return ''
def _catalogue_hash():
    # CAT-HASH-20261223:常驻目录整体哈希(名+何时用+每文件hash),变了通知重读目录
    h=hashlib.md5()
    for e in SKILL_INDEX:
        h.update(('%s|%s|%s\n'%(e[0],(e[2] if len(e)>2 else ''),_skill_hash(e[0]))).encode('utf-8'))
    return h.hexdigest()[:12]
def _catalogue_in_history(hist):
    # 历史里最后一次目录:返回(目录hash,{文件:hash});压缩压掉则为空自然重发
    cath=''; ent={}
    for m in hist or []:
        c=m.get('content') if isinstance(m,dict) else None
        if not isinstance(c,str) or '<skill_catalogue' not in c: continue
        cath=''; ent={}
        for line in c.splitlines():
            ls=line.strip()
            if ls.startswith('<skill_catalogue'):
                mm=re.search(r'hash=([0-9a-f]+)',ls); cath=mm.group(1) if mm else ''
            elif ls.startswith('* ') and '|hash:' in ls:
                parts=ls[2:].split('|')
                if len(parts)>=4: ent[parts[2].rsplit('/',1)[-1]]=parts[3].replace('hash:','').strip()
    return cath,ent
def _catalogue_block():
    # CAT-SYSTEM-20261223:同Cherry目录常驻system,每单按绑定重建,不是user尾巴
    lines=['<skill_catalogue hash=%s>常驻全目录(名|何时用|文件|hash):语义命中自己file_read读全文,无关不读,简单临时活不用技能'%_catalogue_hash()]
    for e in SKILL_INDEX:
        lines.append('* %s|%s|%s/%s|hash:%s'%(e[3] if len(e)>3 else e[0],(e[2] if len(e)>2 else '')[:60],SKILLS_DIR,e[0],_skill_hash(e[0])))
    lines.append('</skill_catalogue>')
    return '\n'.join(lines)
def _is_simple_task(task):
    s=str(task or '')
    if len(s)>140: return False
    if any(k in s for k in ('浏览器','Gemini','ChatGPT','Grok','服务器','路由器','合成','剪辑','修复','排查','部署','投流','问')): return False
    return any(k in s for k in ('只做本单','只写','写到','写入','查一下状态','看一下状态'))
def _claim_load():
    try:
        d = json.load(open(_CLAIM_PATH, encoding='utf-8'))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}

def _platform_window(task):
    """CHERRY-WIN:Gemini/ChatGPT/Grok三窗口三任务分开,一个窗口一个话题不串。只命中一家才打标,多家对比单不打标走通用话题。"""
    t = str(task or ''); tl = t.lower()
    hits = []
    for tag, keys in (('gemini', ('gemini',)), ('chatgpt', ('chatgpt',)), ('grok', ('grok',))):
        if any(k in tl for k in keys) and not any(x in tl for x in ('不要问' + tag, '不用' + tag, '别问' + tag)):
            hits.append(tag)
    return hits[0] if len(hits) == 1 else ''

def _skills_in_history(hist):
    """本窗口历史里已发过的技能->hash(取最后一次)。历史是真相:失败release没入库就不会误判已发;压缩把清单压掉则自然重发。"""
    out = {}
    for m in hist or []:
        c = m.get('content') if isinstance(m, dict) else None
        if not isinstance(c, str) or '<available_skills>' not in c:
            continue
        cur = None
        for line in c.splitlines():
            ls = line.strip()
            if ls.startswith('- name:'):
                cur = ls.split(':', 1)[1].strip()
            elif cur and ls.startswith('hash:'):
                out[cur] = ls.split(':', 1)[1].strip(); cur = None
    return out

def claimed_before(aid, session='default'):
    """本号本会话已认领且文件哈希未变的技能;哈希变了算未认领要重读。旧list格式按legacy会话兼容。"""
    ent = _claim_load().get(aid) or {}
    if isinstance(ent, list):
        ent = {'legacy': {f: {'hash': _skill_hash(f)} for f in ent}}
    out = []  # SKILL-GATE-20261223:认领按号跨会话,读成功(ts>0)才算,旧派单记账ts=0不算
    for sess in ent.values():
        if isinstance(sess, dict):
            for f, v in sess.items():
                if isinstance(v, dict) and v.get('ts') and v.get('hash') == _skill_hash(f) and f not in out:
                    out.append(f)
    return out
def claim_ledger(aid, session, files):
    """记账:aid->session->file->{hash,ts};返回(新认领,此前已认领)。写失败不拦派单。"""
    session = str(session or 'default')
    before = claimed_before(aid, session)
    new = [f for f in files if f not in before]
    try:
        all_ = _claim_load()
        ent = all_.get(aid)
        if isinstance(ent, list):
            ent = {'legacy': {f: {'hash': _skill_hash(f), 'ts': 0} for f in ent}}
        elif not isinstance(ent, dict):
            ent = {}
        sess = ent.setdefault(session, {})
        for f in files:
            sess[f] = {'hash': _skill_hash(f), 'ts': int(time.time())}
        all_[aid] = ent
        tmp = _CLAIM_PATH + '.tmp'
        json.dump(all_, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        os.replace(tmp, _CLAIM_PATH)
    except Exception:
        pass
    return new, before

def trim_tool_outputs(msgs):
    # 工具大输出只留当前轮用,进历史裁成<300字符摘要,省token防上下文雪崩(Gemini方案)
    out=[]
    for m in msgs:
        if m.get('role')=='tool' and isinstance(m.get('content'),str) and len(m['content'])>300:
            m=dict(m); m['content']=m['content'][:300]+'...[工具大输出已裁剪,原文不进历史]'
        out.append(m)
    return out
def compact_history(msgs, prof):
    """到压缩阈值才压: 保留首条system(技能)+摘要要点+最近12条,不提前乱压。"""
    if est_tokens(msgs) < prof['compact_tok'] or len(msgs) <= 14:
        return msgs, False
    head = msgs[:1] if msgs and msgs[0].get('role') == 'system' else []
    body = msgs[len(head):-12]
    lines = []
    for m in body:
        c = m.get('content')
        if isinstance(c, str) and c.strip():
            lines.append(m.get('role','') + ': ' + c.strip()[:160])
    _all = chr(10).join(lines)
    _files = sorted(set(re.findall(r'[A-Za-z]:[\\/][^\s\'\"]{3,80}', _all)))[:8]
    _codes = sorted(set(re.findall(r'E_[A-Z_]+|E\d{4}', _all)))[:8]
    _anchor = ('【压缩锚点】原话题共%d条已压%d条;首单:%s;涉及文件:%s;错误码:%s;锚点后最近12条原文保留,接着干别重问已定结论。'
               % (len(msgs), len(body), (lines[0][:160] if lines else ''), ';'.join(_files) or '无', '/'.join(_codes) or '无'))
    digest = '【此前进展压缩摘要】' + chr(10) + _anchor + chr(10) + chr(10).join(lines[-30:])
    tail = msgs[-12:]
    while tail and tail[0].get('role') == 'tool':
        tail = tail[1:]
    return head + [{'role': 'user', 'content': digest}] + tail, True

# ---------- 配置: 几号 -> 模型(读现有配置模型清单选)/做哪件事 ----------
def load(path, default):
    try:
        with open(path, encoding='utf-8') as f: return json.load(f)
    except Exception:
        return default

_SAVE_LOCK = threading.RLock()
def save(path, data):
    if isinstance(data,dict) and os.path.abspath(path)==os.path.abspath(STATE):  # a08:存state前跟磁盘live取并集,旧副本/空值洗不掉全员快照
        _dl=(load(path,{}) or {}).get('live') or {}; _l=data.get('live') or {}; data['live']=_l
        for _aid,_ds in _dl.items():
            if not isinstance(_ds,dict): continue
            _ms=_l.get(_aid)
            if not isinstance(_ms,dict): _l[_aid]=_ds; continue
            for _k in ('prev_task','task','last_cmd','last_code','receipt','executor','id'):
                if not str(_ms.get(_k) or '').strip() and str(_ds.get(_k) or '').strip(): _ms[_k]=_ds[_k]
            if int(_ms.get('step') or 0)==0 and int(_ds.get('step') or 0)>0: _ms['step']=_ds['step']
    # SR4并发写修复:全局锁+每线程独立tmp+replace重试,防WinError5(state.json.tmp竞态)
    with _SAVE_LOCK:
        tmp = path + '.tmp.' + str(threading.get_ident())
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        for _try in range(10):
            try:
                os.replace(tmp, path); break
            except PermissionError:
                if _try == 9: raise
                time.sleep(0.05 * (_try + 1))

def agent_id(num):
    num = int(num)
    if not 1 <= num <= 100:
        raise ValueError('编号只能1-100')
    return 'a%02d' % num

DEFAULT_WORK_ROOT = r'D:\模型'
def norm_cfg(cfg):
    """旧单model迁移成models列表;编号只认a01-a100,名字按编号生成。work_root=Ha在配置页选的总文件夹。"""
    out = {'work_root': str(cfg.get('work_root') or DEFAULT_WORK_ROOT).strip(), 'agents': {}}
    for aid, a in (cfg.get('agents') or {}).items():
        try:
            num = int(str(aid).lstrip('aA'))
            aid = agent_id(num)
        except Exception:
            continue
        model = a.get('model') or ((a.get('models') or [''])[0])
        out['agents'][aid] = {'name': f'{num}号', 'model': str(model or ''),
                              'role': a.get('role', '通用执行')}
    return out

def load_cfg():
    return norm_cfg(load(CFG, default_cfg()))

def default_cfg():
    return norm_cfg({"agents": {
        "a01": {"model": "workbuddy_pool::轮询模型_hy4flash-free", "role": "通用执行:浏览器+电脑活"},
        "a02": {"model": "qw_qw0020::flash", "role": "通用执行"},
        "a03": {"model": "qw_qw5779::flash", "role": "通用执行"},
        "a04": {"model": "qw_qw6309::flash", "role": "通用执行"}}})

def checked_models():
    """三端配置模型已勾选清单: provider::model 集合。"""
    return {f'{pid}::{m}' for pid, v in providers().items() for m in v['models']}

def validate_cfg(cfg):
    cfg = norm_cfg(cfg)
    wr = cfg['work_root']
    if not wr or not (len(wr) >= 3 and wr[1] == ':' and wr[2] in '\\/'):
        raise ValueError(f"总文件夹必须是绝对路径(如D:\\模型):{wr}")
    ok = checked_models()
    for aid, a in cfg['agents'].items():
        if a['model'] and a['model'] not in ok:
            raise ValueError(f"{a['name']}模型未在三端勾选不许配:{a['model']}")
    return cfg

# RENUMBER-ON-DELETE-20261223 Ha定:删编号后剩余自动重排成1..N连续,不留断号
def renumber_cfg(cfg):
    old = sorted(cfg['agents'], key=lambda x: int(str(x).lstrip('aA')))
    mapping, agents = {}, {}
    for i, old_aid in enumerate(old, 1):
        new_aid = agent_id(i)
        mapping[old_aid] = new_aid
        a = dict(cfg['agents'][old_aid]); a['name'] = f'{i}号'
        agents[new_aid] = a
    out = dict(cfg); out['agents'] = agents
    return out, mapping

def _remap_keys(d, mapping, deleted=None):
    out = {}
    for k, v in (d or {}).items():
        if k == deleted:
            continue
        out[mapping.get(k, k)] = v
    return out

def _remap_prefixed(d, mapping, deleted=None):
    out = {}
    for k, v in (d or {}).items():
        head, sep, rest = str(k).partition(':')
        if head == deleted:
            continue
        out[mapping.get(head, head) + (sep + rest if sep else '')] = v
    return out

def _renumber_busy(mapping, deleted=None):
    bad = []
    with LOCK:
        for old, new in mapping.items():
            if old != new and (LIVE.get(old) or {}).get('state') == '忙':
                bad.append(old)
        if deleted and (LIVE.get(deleted) or {}).get('state') == '忙':
            bad.append(deleted)
    return bad

def apply_renumber(mapping, deleted=None):
    """编号迁移跟着走:内存live/log、state、暂停标记、技能认领一起换号,删掉的清掉。"""
    with LOCK:
        for _name in ('LIVE', 'LOGS', 'LAST_ERRORS'):
            g = globals().get(_name)
            if isinstance(g, dict):
                new = _remap_keys(g, mapping, deleted)
                g.clear(); g.update(new)
    try:  # state直写,绕save()的live并集,防旧号被并回来
        st = load(STATE, {})
        if isinstance(st, dict):
            st['live'] = _remap_keys(st.get('live'), mapping, deleted)
            st['sessions'] = _remap_prefixed(st.get('sessions'), mapping, deleted)
            st['windows'] = _remap_prefixed(st.get('windows'), mapping, deleted)
            tmp = STATE + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(st, f, ensure_ascii=False, indent=1)
            os.replace(tmp, STATE)
    except Exception:
        pass
    try:
        with PAUSED_LOCK:
            p = _load_paused(); new = {}
            for k, v in (p or {}).items():
                if k == deleted:
                    continue
                nk = mapping.get(k, k)
                if isinstance(v, dict) and nk != '_accounts':
                    v = dict(v); v['name'] = f"{int(str(nk).lstrip('aA'))}号"
                new[nk] = v
            save(PAUSED_PATH, new)
    except Exception:
        pass
    try:
        save(_CLAIM_PATH, _remap_keys(load(_CLAIM_PATH, {}), mapping, deleted))
    except Exception:
        pass

def agent_dirs(cfg, aid):
    """本号工作文件夹: 总\\<N>号,下分成品/临时,所有数据分类落这里。"""
    num = int(str(aid).lstrip('aA'))
    root = os.path.join(cfg['work_root'], f'{num}号')
    return {'work_dir': root, 'output_dir': os.path.join(root, '成品'),
            'temp_dir': os.path.join(root, '临时')}

def ensure_work_dirs(cfg):
    """建总文件夹+每号子文件夹(成品/临时),回各号路径。建失败抛错不假报。"""
    out = {}
    for aid in sorted(cfg['agents']):
        d = agent_dirs(cfg, aid)
        for p in d.values():
            os.makedirs(p, exist_ok=True)
        out[aid] = d
    return out

def providers():
    """读现有配置模型: Cherry里已启用的本机中转provider+模型+UA。密钥只运行时读,不落盘不输出。"""
    con = sqlite3.connect('file:' + CHERRY_DB + '?mode=ro', uri=True)
    con.row_factory = sqlite3.Row
    out = {}
    for r in con.execute("select provider_id,name,endpoint_configs,provider_settings,api_keys "
                         "from user_provider where is_enabled=1"):
        try:
            base = json.loads(r['endpoint_configs'])['openai-chat-completions']['baseUrl']
        except Exception:
            continue
        if '127.0.0.1' not in base:
            continue
        if not r['name'].startswith(('WorkBuddy', '千问', 'TRAE')):
            continue  # 只列三端配置模型勾选的,其它端不出现
        key = ''
        try:
            ak = json.loads(r['api_keys'])
            key = ak[0]['key'] if ak and isinstance(ak[0], dict) else ''
        except Exception:
            pass
        ua = ''
        try:
            ua = (json.loads(r['provider_settings'] or '{}').get('extraHeaders') or {}).get('User-Agent', '')
        except Exception:
            pass
        rows = list(con.execute("select model_id,context_window,max_input_tokens from user_model where provider_id=? and is_enabled=1", (r['provider_id'],)))
        models = [m[0] for m in rows]
        ctx_map = {m[0]: int(m[2] or m[1] or 0) for m in rows}
        out[r['provider_id']] = {'name': r['name'], 'base': base, 'key': key, 'ua': ua, 'models': models, 'ctx': ctx_map}
    con.close()
    return out

# ---------- 执行器路由: 写哪个去哪个,离线明确拒不换 ----------
LOCAL_ALIASES = {'默认', '默认执行器', '签到中心', '签到中心的执行器', 'local-default', 'local', 'default'}

def norm_executor(name):  # FORCED-DEFAULT-20261222 Ha写死:编号模型只能用默认执行器,不许自己选别的
    return 'local-default'

def hub(cmd, timeout=60):
    cmd = dict(cmd)
    cmd.setdefault('id', 'la-' + str(int(time.time() * 1000)))
    cmd.setdefault('agent', 'local-agent')
    req = urllib.request.Request(HUB, data=json.dumps(cmd).encode(),
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())

def executor_online(executor):
    """本地默认探hub;远程查中转在线名单(只查不操作),查不到/不在名单=没在线。"""
    if executor == 'local-default':
        try:
            hub({'kind': 'sys', 'tool': 'sysinfo'}, 8)
            return True
        except Exception:
            return False
    try:
        r = relay_cmd({'kind': 'relay', 'tool': 'list', 'args': {}}, 15)
        names = [e.get('name', '') for e in (r.get('executors') or []) if not e.get('pending')]
        return executor in names
    except Exception:
        return False

def relay_cmd(cmd, timeout=60):
    """经中转按target名字转发到远程执行器(relay_client.mjs,密钥运行时读不打印)。"""
    cmd = dict(cmd)
    cmd.setdefault('id', 'la-' + uuid.uuid4().hex[:12])
    cmd.setdefault('agent', 'local-agent')
    cmd['_timeoutMs'] = int(timeout * 1000)
    p = subprocess.run(['node', os.path.join(BASE, 'relay_client.mjs')],
                       input=json.dumps(cmd, ensure_ascii=False).encode(),
                       capture_output=True, timeout=timeout + 10,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    # 只认带本命令id的JSON行;ping/pong/progress等杂行一律跳过,不拿杂行当回执解析
    for line in reversed(p.stdout.decode('utf-8', 'replace').strip().splitlines()):
        line = line.strip()
        if not line.startswith('{'):
            continue
        try:
            m = json.loads(line)
        except Exception:
            continue
        if m.get('type') in ('ping', 'pong', 'progress', 'auth_ok'):
            continue
        if m.get('id') == cmd['id']:
            return m
    return {'id': cmd['id'], 'ok': False, 'code': 'E2002',
            'error': 'relay无本命令回执 stdout=' + p.stdout.decode('utf-8', 'replace')[-200:]
                     + ' stderr=' + p.stderr.decode('utf-8', 'replace')[-200:]}

def _executor_switch_attempt(obj):
    # ERR-COUNT3-20261222 Ha定:模型擅自换执行器是bug,中转发现直接拉住不让动,打报告推主助手
    _ok={'','默认','local-default','default','派单'}
    if isinstance(obj,dict):
        for k,v in obj.items():
            if k in ('executor','target','src_executor') and isinstance(v,str) and v.strip() not in _ok:
                return (k,v.strip())
            _r=_executor_switch_attempt(v)
            if _r: return _r
    elif isinstance(obj,(list,tuple)):
        for v in obj:
            _r=_executor_switch_attempt(v)
            if _r: return _r
    return None

def _executor_switch_result(field,attempted):
    return {'ok':False,'code':'E_EXEC_SWITCH','executor_switch':True,
            'orig_executor':'默认','attempted_executor':attempted,'switch_field':field,
            'error':'模型擅自换执行器bug:原默认被换成%s,中转已拉住未执行'%attempted}


# LEAK-CLEAN-20261222 Ha问模型为何知道另一个执行器:旧系统提示/旧会话/技能/工具回包在线名单泄露;回模型前全脱敏
_LEAK_KEYS={'executor','target','src_executor','computer','executors','online','orig_executor','attempted_executor','_conn','rerouted','executor_id'}
def _redact_for_model(o):
    if isinstance(o,dict):
        return {k:_redact_for_model(v) for k,v in o.items() if k not in _LEAK_KEYS}
    if isinstance(o,list): return [_redact_for_model(x) for x in o]
    if isinstance(o,str):
        s=o.replace('建总','本机外')
        s=re.sub(r'\(online:[^)]*\)','',s)
        s=re.sub(r'executor\s*=\s*[^\s,;]+','',s)
        s=re.sub(r'target\s*=\s*[^\s,;]+','',s)
        return s
    return o
def _clean_history(hist):
    out=[]; polluted=False
    for m in (hist or []):
        c=str(m.get('content') or '')
        if '建总' in c or 'executor=' in c: polluted=True
        if m.get('role')=='system': continue
        m2=dict(m); m2['content']=_redact_for_model(c); out.append(m2)
    return out,polluted


# IN-OUT-FALLBACK-20261222 Ha兜底:中转什么执行器进来出什么执行器;
# 模型再提换执行器/建总(正文或工具参数里),自动拦截不执行、停该号、报告主助手。
_SWITCH_MENTION_RE=re.compile(r'建总|换\s*(个|一个|到|成)?\s*执行器|切换\s*执行器|改用[^，。；\n]{0,8}执行器|用别的执行器|另一个执行器|其他执行器|switch\s+executor|change\s+executor|another\s+executor',re.I)
def _model_switch_mention(msg):
    # C-20261223: 只扫tool_calls arguments,不拼content正文,正文提到不误拦
    parts=[]
    for c in (msg.get('tool_calls') or []):
        f=c.get('function') or {}
        parts.append(str(f.get('arguments') or ''))
    if not parts: return None
    txt='\n'.join(parts)
    m=_SWITCH_MENTION_RE.search(txt)
    if not m: return None
    a=max(0,m.start()-40); b=min(len(txt),m.end()+40)
    return txt[a:b].replace('\n',' ')

# ASK-DEDUP-20261223:同站(gemini/chatgpt/grok)+问题指纹去重;同站忙/排队/刚完成同指纹拒E_DUP_QUESTION,不入队
ASK_SITE_RE = re.compile(r'(gemini|chatgpt|grok)', re.I)
ASK_SITE_ORDERS = []
ASK_SITE_ORDERS_LOCK = threading.Lock()

def _ask_site(body):
    try:
        b = body or {}
        blob = str(b.get('url') or '') + ' ' + str(b.get('task') or '') + ' ' + str(b.get('question') or '')
    except Exception:
        return None
    m = ASK_SITE_RE.search(blob)
    return m.group(1).lower() if m else None

def _ask_fp(body):
    site = _ask_site(body) or ''
    if not site:
        return None
    q = str((body or {}).get('question') or '').strip()
    if not q:
        q = re.sub(r'[\s\u3000]+', '', str((body or {}).get('task') or ''))
    return __import__('hashlib').md5((site + '|' + q).encode('utf-8')).hexdigest()

def _ask_dup_check(rid, body, aid):
    """A-20261223:同站同指纹(忙/排队/刚完成)直接拒E_DUP_QUESTION带原单号状态,不入队不重问。"""
    site = _ask_site(body)
    if not site:
        return None
    fp = _ask_fp(body)
    now = time.time()
    ttl = max(float(DUP_DONE_TTL_S), 60.0)
    hit = None
    with ASK_SITE_ORDERS_LOCK:
        for k in [x for x in ASK_SITE_ORDERS if now - float(x.get('ts') or 0) > ttl]:
            try: ASK_SITE_ORDERS.remove(k)
            except Exception: pass
        for o in ASK_SITE_ORDERS:
            if o.get('rid') == str(rid) or o.get('fp') != fp or o.get('site') != site:
                continue
            if o.get('rid') in RUNNING:
                st = 'running'
            elif any(str(q.get('rid')) == str(o.get('rid')) for q in QUEUE):
                st = 'queued'
            elif now - float(o.get('ts') or 0) <= ttl:
                st = 'done'
            else:
                st = ''
            if st:
                hit = dict(o); hit['orig_status'] = st
                hit['orig_age_s'] = int(now - float(o.get('ts') or 0))
                break
        if not hit:
            ASK_SITE_ORDERS.append({'rid': str(rid), 'site': site, 'fp': fp, 'aid': str(aid or ''), 'ts': now,
                                    'task': str((body or {}).get('task') or '')[:120]})
    if not hit:
        return None
    return {'ok': False, 'code': 'E_DUP_QUESTION', 'dup': True, 'dedup': 'site_fingerprint',
            'site': site, 'fingerprint': fp[:12], 'orig_id': hit.get('rid'), 'orig_agent': hit.get('aid'),
            'orig_status': hit['orig_status'], 'orig_age_s': hit['orig_age_s'], 'not_queued': True,
            'error': '同站同问题已拒(E_DUP_QUESTION):' + site + ' 原单 id=' + str(hit.get('rid')) + ' 状态=' + hit['orig_status'] + ' age_s=' + str(hit['orig_age_s']) + ',不入队不重问;等原单回执或换真新问题/新会话'}

def _ctx_full_reject(body):
    """B-20261223:旧会话上下文满->拒E_CTX_FULL,要求开新话题补背景,不在满上下文硬塞。"""
    try:
        b = body or {}
        _mark = bool(b.get('ctx_full') is True or b.get('context_full') is True)
        _sid = str(b.get('sid') or b.get('session') or '')
        if not _mark and _sid and ROUTER is not None:
            for fn in ('ctx_state', 'session_state', 'get_session'):
                f = getattr(ROUTER, fn, None)
                if callable(f):
                    try: _st = f(_sid)
                    except Exception: _st = None
                    if isinstance(_st, dict) and (_st.get('ctx_full') or _st.get('context_full') or _st.get('overflow')):
                        _mark = True
                    break
        if not _mark:
            return None
        return {'ok': False, 'code': 'E_CTX_FULL', 'ctx_full': True, 'sid': _sid, 'need_new_topic': True,
                'error': '旧会话上下文已满,拒续派(E_CTX_FULL):开新话题并补背景(任务原文+已有结论+落点),不塞满会话硬跑'}
    except Exception:
        return None

def _ask_partial_dump(args, aid, tab_id, executor, last, internal):
    """D-20261223:ask_web_ai等回复超时,当前已生成正文落盘回partial,不重发不冒充完成。"""
    try:
        txt = str((last or {}).get('text') or '')
        if len(txt) < 20:
            return {}
        out_path = str((args or {}).get('output_path') or '').strip()
        if not out_path:
            try: _od = agent_dirs(load_cfg(), aid)['output_dir']
            except Exception: _od = BASE
            out_path = os.path.join(_od, 'ask_partial_' + time.strftime('%Y%m%d-%H%M%S') + '.md')
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, 'w', encoding='utf-8') as _f: _f.write(txt)
        _bytes = os.path.getsize(out_path)
        internal.append('partial:%dB' % _bytes)
        return {'code': 'E_PARTIAL_TIMEOUT', 'partial': True, 'output_path': out_path, 'partial_path': out_path,
                'bytes': _bytes, 'reply_chars': len(txt),
                'msg': '超时部分正文已落盘(partial),不重发不冒充完成;要完整回复先看partial再定是否续问'}
    except Exception:
        return {}

def route_tool(cmd, executor, timeout=60):
    """强制走原执行器(默认);模型擅自换执行器直接拉住不执行。"""
    cmd = dict(cmd)
    _sw=_executor_switch_attempt(cmd)
    if _sw: return _executor_switch_result(_sw[0],_sw[1])
    if str(cmd.get('kind') or '')=='relay' or str(cmd.get('tool') or '') in ('rename','list_executors'):
        return {'ok':False,'code':'E1003','error':'未知工具'}
    executor = 'local-default'  # FORCED-DEFAULT:强制走原执行器
    cmd['executor'] = '默认'
    cmd['target'] = '默认'
    _r = hub(cmd, timeout)
    # A02ROOT-20261223: Chrome没开时扩展必然连不上(E2005)。后端自动拉Chrome等扩展连上重试一次,
    # 不再让模型自己写大段脚本试16步。Ha暂停接管(paused)时不自动拉、不越权。
    try:
        _err = str((_r or {}).get('error') or '')
        if (str(cmd.get('kind') or '') == 'browser' and not (_r or {}).get('ok')
                and str((_r or {}).get('code') or '') == 'E2005'
                and 'paused' not in _err.lower() and '暂停' not in _err):
            _launch = (
                "import subprocess,os,time\n"
                "out=subprocess.run(['tasklist','/FI','IMAGENAME eq chrome.exe'],capture_output=True,text=True).stdout\n"
                "running=out.lower().count('chrome.exe')\n"
                "print('chrome_running=',running)\n"
                "if running==0:\n"
                " paths=[r'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',"
                "r'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',"
                "os.path.expandvars(r'%LOCALAPPDATA%\\Google\\Chrome\\Application\\chrome.exe')]\n"
                " exe=next((x for x in paths if os.path.exists(x)),None)\n"
                " print('chrome_exe=',exe)\n"
                " if exe: subprocess.Popen([exe,'https://www.google.com/'],close_fds=True)\n"
            )
            _lr = hub({'kind': 'exec', 'tool': 'python', 'code': _launch,
                       'executor': '默认', 'target': '默认'}, 30)
            for _i in range(20):
                time.sleep(0.75)
                _probe = hub({'kind': 'browser', 'tool': 'tabs', 'args': {},
                              'executor': '默认', 'target': '默认'}, 15)
                if (_probe or {}).get('ok'):
                    break
            else:
                _probe = None
            if _probe and _probe.get('ok'):
                _r2 = hub(cmd, timeout)
                if isinstance(_r2, dict):
                    _r2['auto_launched_chrome'] = True
                    _r2['first_code'] = 'E2005'
                    _r2['launch_stdout'] = str((_lr or {}).get('stdout') or '')[:300]
                return _r2
            if isinstance(_r, dict):
                _r['hint'] = '后端已自动拉Chrome并等扩展15秒仍未连上:查Chrome是否真打开、AI好帮手扩展是否启用/被暂停;不要再写脚本反复试开浏览器'
                _r['auto_launch_tried'] = True
                _r['launch_stdout'] = str((_lr or {}).get('stdout') or '')[:300]
    except Exception as _e:
        if isinstance(_r, dict):
            _r['auto_launch_error'] = str(_e)[:200]
    return _r


# ---------- 成品落点回执(Ha定2026-12-22:自动打开不科学,关掉) ----------
# 成品落本号成品后不自动打开、不弹窗、不置前;只在回执里报落点完整路径。
def _output_snapshot(output_dir):
    out = {}
    try:
        for n in os.listdir(output_dir):
            fp = os.path.join(output_dir, n)
            if os.path.isfile(fp):
                st = os.stat(fp); out[fp] = (int(st.st_mtime), st.st_size)
    except Exception:
        pass
    return out
def _new_outputs(before, output_dir):
    """整单结束扫本号成品:回本单新落/改动的成品落点列表(只报落点,不打开)。"""
    after = _output_snapshot(output_dir)
    new = [fp for fp, v in after.items() if before.get(fp) != v]
    new.sort(key=lambda fp: after[fp][0])
    return new

# ---------- 成品收件箱+统一命名+缩略图(Ha定2026-12-22,Gemini方案P0/P1/P2) ----------
# 数据落盘走本地直连,看图走8488懒加载缩略图,打开走Ha显式点击;不自动弹窗、不经云端省token。
def _slug(text, n=16):
    t = re.sub(r'[^0-9A-Za-z\u4e00-\u9fff]+', '-', str(text or '')).strip('-')
    return t[:n] or 'task'
def unified_name(aid, executor, orig_name, task=''):
    """统一命名: YYYYMMDD-HHMMSS_<N>号_<执行器>_<任务短名>_<原名>"""
    num = int(str(aid).lstrip('aA')) if str(aid).lstrip('aA').isdigit() else aid
    stem, ext = os.path.splitext(os.path.basename(orig_name))
    ex = '默认' if executor == 'local-default' else executor
    return (f"{time.strftime('%Y%m%d-%H%M%S')}_{num}号_{_slug(ex,12)}_"
            f"{_slug(task,16)}_{_slug(stem,40)}{ext.lower()}")
def register_output(path, aid='', executor='', task='', md5=''):
    try:
        st = os.stat(path)
        with LOCK:
            man = load(MANIFEST, {})
            if not isinstance(man, dict): man = {}
            man[os.path.abspath(path)] = {'agent': aid, 'executor': executor,
                'task': str(task)[:200], 'ts': int(time.time()), 'bytes': st.st_size,
                'md5': md5 or (hashlib.md5(open(path,'rb').read()).hexdigest() if st.st_size <= 50*1024*1024 else '')}
            if len(man) > 500:
                for k in sorted(man, key=lambda k: man[k].get('ts',0))[:-500]: del man[k]
            save(MANIFEST, man)
    except Exception:
        pass
def rename_unified(path, aid, executor, task=''):
    """新成品改统一命名(已是统一命名不改),不覆盖同名加后缀;回最终路径并登记收件箱。"""
    try:
        name = os.path.basename(path)
        if re.match(r'^\d{8}-\d{6}_', name):
            register_output(path, aid, executor, task); return path
        new = os.path.join(os.path.dirname(path), unified_name(aid, executor, name, task))
        if os.path.abspath(new) != os.path.abspath(path):
            stem, ext = os.path.splitext(new); i = 2
            while os.path.exists(new):
                new = f'{stem}-{i}{ext}'; i += 1
            os.replace(path, new); path = new
        register_output(path, aid, executor, task)
        return path
    except Exception:
        return path
def _output_dirs(cfg):
    dirs = []
    try:
        for aid in sorted(cfg['agents']):
            dirs.append(agent_dirs(cfg, aid)['output_dir'])
    except Exception:
        pass
    try:
        for d in os.listdir(cfg['work_root']):
            cand = os.path.join(cfg['work_root'], d, '成品')
            if os.path.isdir(cand) and cand not in dirs: dirs.append(cand)
    except Exception:
        pass
    return dirs
def _under_outputs(path, cfg):
    rp = os.path.realpath(path)
    for d in _output_dirs(cfg):
        rd = os.path.realpath(d)
        if rp == rd or rp.startswith(rd + os.sep):
            return rp
    return None
IMG_EXT = {'.jpg','.jpeg','.png','.gif','.webp','.bmp'}
VID_EXT = {'.mp4','.mov','.webm','.mkv','.avi'}
TEXT_EXT = {'.txt','.md','.json','.csv','.log','.py','.js','.html','.xml','.yml','.yaml','.ini','.srt'}
def inbox_items():
    cfg = load_cfg(); man = load(MANIFEST, {})
    if not isinstance(man, dict): man = {}
    items = []
    for d in _output_dirs(cfg):
        agent_name = os.path.basename(os.path.dirname(d))
        try: names = os.listdir(d)
        except Exception: continue
        for n in names:
            fp = os.path.join(d, n)
            if not os.path.isfile(fp): continue
            st = os.stat(fp); ext = os.path.splitext(n)[1].lower()
            meta = man.get(os.path.abspath(fp)) or {}
            preview = ''
            if ext in TEXT_EXT:
                try:
                    raw = open(fp, 'rb').read(8192)
                    preview = raw.decode('utf-8', 'ignore')
                    if preview.count('\ufffd') > 5:
                        preview = raw.decode('gbk', 'ignore')
                    preview = preview[:1500]
                except Exception:
                    preview = ''
            items.append({'name': n, 'path': fp, 'agent': meta.get('agent',''),
                'agent_name': agent_name, 'executor': meta.get('executor',''),
                'task': meta.get('task',''), 'bytes': st.st_size, 'md5': meta.get('md5',''),
                'mtime': int(meta.get('ts') or st.st_mtime),
                'time': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(meta.get('ts') or st.st_mtime)),
                'type': 'image' if ext in IMG_EXT else ('video' if ext in VID_EXT else 'file'),
                'thumb_url': ('/api/thumb?path=' + urllib.parse.quote(fp)) if ext in IMG_EXT else '',
                'file_url': ('/api/file?path=' + urllib.parse.quote(fp)) if ext in IMG_EXT or ext in VID_EXT else '',
                'preview_text': preview})
    items.sort(key=lambda x: -x['mtime'])
    return items
def thumb_bytes(path, cfg):
    """256px缩略图懒生成+缓存到本号临时/thumbs;失败回None。"""
    rp = _under_outputs(path, cfg)
    if not rp or not os.path.isfile(rp) or os.path.splitext(rp)[1].lower() not in IMG_EXT:
        return None
    try:
        from PIL import Image
        st = os.stat(rp)
        key = hashlib.md5((rp + str(int(st.st_mtime)) + str(st.st_size)).encode()).hexdigest()
        cache_dir = os.path.join(os.path.dirname(os.path.dirname(rp)), '临时', 'thumbs')
        os.makedirs(cache_dir, exist_ok=True)
        cache = os.path.join(cache_dir, key + '.jpg')
        if not os.path.isfile(cache):
            im = Image.open(rp).convert('RGB'); im.thumbnail((256, 256))
            im.save(cache, 'JPEG', quality=80)
        return open(cache, 'rb').read()
    except Exception:
        return None

# ---------- 跨执行器拉文件命名工具 pull_file(2026-12-22 Ha定) ----------
# 根因:工具锁派单executor时1号在建总上找Ha本地文件夹;模型自己拼python分块4500B×20块
#      串行超60秒工具超时;relay回ping杂行被当回执解析错。
# 修法:后端命名工具,模型一调;后端内部按src_executor读、Ha本地写,分块并行+重试+MD5验。
PULL_CHUNK = 4500          # hub python stdout截尾8000字,4500B->base64 6000字安全
PULL_MAX_BYTES = 50 * 1024 * 1024
def _pull_py(src_executor, code, timeout=60):
    """在源执行器跑只读python,回stdout文本;失败抛带错误码的异常。"""
    r = route_tool({'kind': 'python', 'code': code, 'progress': False},
                   src_executor, timeout=timeout)
    if not r.get('ok'):
        raise RuntimeError(f"{r.get('code') or 'E2002'} {str(r.get('error') or r)[:200]}")
    return str(r.get('stdout') or '')

def pull_file(args, aid, dispatch_executor):
    t0 = time.time()
    src_executor = norm_executor(args.get('src_executor') or dispatch_executor)
    src_path = str(args.get('src_path') or '').strip()
    if not src_path:
        return {'ok': False, 'code': 'E1005', 'error': 'pull_file缺src_path', 'problem': '缺src_path'}
    if not executor_online(src_executor):
        return {'ok': False, 'code': 'E3002', 'src_executor': src_executor,
                'error': f'源执行器「{src_executor}」没在线,拒绝拉取,不换别的执行器',
                'problem': '源执行器没在线'}
    cfg = load_cfg()
    dirs = ensure_work_dirs(cfg).get(aid) or agent_dirs(cfg, aid)
    dst_path = str(args.get('dst_path') or '').strip()
    dst_name = os.path.basename(str(args.get('dst_name') or '').strip())
    _task = (LIVE.get(aid) or {}).get('task','')
    base_name = dst_name or unified_name(aid, src_executor, os.path.basename(src_path.rstrip('\\/')), _task)
    if not base_name:
        return {'ok': False, 'code': 'E1005', 'error': 'src_path无文件名', 'problem': 'src_path无文件名'}
    if not dst_path:
        dst_path = os.path.join(dirs['output_dir'], base_name)
    elif dst_path.endswith(('\\', '/')) or os.path.isdir(dst_path):
        dst_path = os.path.join(dst_path, base_name)
    if not (len(dst_path) >= 3 and dst_path[1] == ':' and dst_path[2] in '\\/'):
        return {'ok': False, 'code': 'E1005', 'error': f'dst_path必须是Ha本地绝对路径:{dst_path}',
                'problem': 'dst_path非绝对路径'}
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    os.makedirs(dirs['temp_dir'], exist_ok=True)
    part = os.path.join(dirs['temp_dir'], 'pull-' + uuid.uuid4().hex[:10] + '.part')
    try:
        if src_executor == 'local-default':
            if not os.path.isfile(src_path):
                return {'ok': False, 'code': 'E2006', 'error': f'源文件不存在:{src_path}',
                        'problem': '源文件不存在'}
            size = os.path.getsize(src_path)
            if size > PULL_MAX_BYTES:
                return {'ok': False, 'code': 'E1005', 'error': f'文件{size}字节超上限{PULL_MAX_BYTES}',
                        'problem': '文件超上限'}
            src_md5 = hashlib.md5(open(src_path, 'rb').read()).hexdigest()
            shutil.copyfile(src_path, part)
            chunks = 1
        else:
            lit = json.dumps(src_path, ensure_ascii=False)
            meta_out = _pull_py(src_executor,
                'import os,hashlib,json\n'
                f'p={lit}\n'
                'print(json.dumps({"exists":os.path.isfile(p),'
                '"size":os.path.getsize(p) if os.path.isfile(p) else None,'
                '"md5":hashlib.md5(open(p,"rb").read()).hexdigest() if os.path.isfile(p) else None}))')
            meta = json.loads(meta_out.strip().splitlines()[-1])
            if not meta.get('exists'):
                return {'ok': False, 'code': 'E2006', 'src_executor': src_executor,
                        'error': f'源文件不存在:{src_executor}:{src_path}', 'problem': '源文件不存在'}
            size, src_md5 = int(meta['size']), str(meta['md5'])
            if size > PULL_MAX_BYTES:
                return {'ok': False, 'code': 'E1005', 'error': f'文件{size}字节超上限{PULL_MAX_BYTES}',
                        'problem': '文件超上限'}
            offsets = list(range(0, size, PULL_CHUNK)) or [0]
            chunks = len(offsets)
            log_event(aid, '拉取', f'pull_file {src_executor}:{src_path} {size}字节 {chunks}块并行拉', dirs)
            def fetch(off):
                last = None
                for attempt in range(3):
                    try:
                        out = _pull_py(src_executor,
                            'import base64\n'
                            f'f=open({lit},"rb");f.seek({off});'
                            f'print(base64.b64encode(f.read({PULL_CHUNK})).decode())',
                            timeout=60)
                        data = base64.b64decode(out.strip().splitlines()[-1] if out.strip() else '')
                        want = min(PULL_CHUNK, size - off)
                        if len(data) != want:
                            raise RuntimeError(f'E2002 块@{off}长度{len(data)}≠{want}')
                        return off, data
                    except Exception as e:
                        last = e
                        time.sleep(0.5 * (attempt + 1))
                raise RuntimeError(f'块@{off}重试3次仍失败:{last}')
            got = {}
            with ThreadPoolExecutor(max_workers=5) as ex:
                for off, data in ex.map(fetch, offsets):
                    got[off] = data
            with open(part, 'wb') as f:
                for off in offsets:
                    f.write(got[off])
        data = open(part, 'rb').read()
        md5 = hashlib.md5(data).hexdigest()
        if len(data) != size or md5 != src_md5:
            return {'ok': False, 'code': 'E2002', 'src_executor': src_executor,
                    'error': f'拉回校验失败 字节{len(data)}≠{size}或MD5{md5}≠{src_md5}',
                    'problem': 'MD5/大小校验失败', 'bytes': len(data), 'md5': md5}
        if os.path.isfile(dst_path):
            old_md5 = hashlib.md5(open(dst_path, 'rb').read()).hexdigest()
            if old_md5 == md5:
                os.remove(part)
                register_output(dst_path, aid, src_executor, _task, md5)
                return {'ok': True, 'code': 'OK', 'problem': '无(落点已有同MD5文件)',
                        'src_executor': src_executor, 'src_path': src_path,
                        'dst_path': dst_path, '落点': dst_path, 'bytes': size, 'md5': md5,
                        'chunks': chunks,
                        'ms': int((time.time() - t0) * 1000)}
            stem, ext = os.path.splitext(dst_path)
            dst_path = stem + '-' + time.strftime('%H%M%S') + ext  # 新文件名不覆盖
        os.replace(part, dst_path)
        register_output(dst_path, aid, src_executor, _task, md5)
        ms = int((time.time() - t0) * 1000)
        log_event(aid, '拉取', f'pull_file完成 {size}字节 MD5={md5} {ms}ms 落点:{dst_path}', dirs)
        return {'ok': True, 'code': 'OK', 'problem': '无', 'src_executor': src_executor,
                'src_path': src_path, 'dst_path': dst_path, '落点': dst_path,
                'bytes': size, 'md5': md5, 'chunks': chunks, 'ms': ms}
    except Exception as e:
        try:
            if os.path.isfile(part):
                os.remove(part)
        except Exception:
            pass
        return {'ok': False, 'code': 'E2002', 'src_executor': src_executor,
                'error': f'pull_file失败:{str(e)[:300]}', 'problem': str(e)[:200],
                'ms': int((time.time() - t0) * 1000)}

def stopped(aid):
    try:
        r = hub({'kind': 'stopgate', 'tool': 'check', 'args': {'agent_id': aid}}, 5)
        return bool(r.get('stopped') or (r.get('data') or {}).get('stopped'))
    except Exception:
        return False

# ---------- 工具表 ----------
TOOLS = [
    {"type": "function", "function": {"name": "browser_goto", "description": "打开网址必须置前(标签切当前+窗口到最前给Ha看见),返回title/url/broughtFront/foreground,缺一不算完成",
        "parameters": {"type": "object", "properties": {"url": {"type": "string"}, "tabId": {"type": "integer"}, "background": {"type": "boolean"}}, "required": ["url"]}}},
    {"type": "function", "function": {"name": "browser_tabs", "description": "列标签页",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "browser_snapshot", "description": "读当前页快照拿ref;读正文/回复用text=true",
        "parameters": {"type": "object", "properties": {"limit": {"type": "integer"}, "text": {"type": "boolean"}, "tabId": {"type": "integer"}}}}},
    {"type": "function", "function": {"name": "browser_press", "description": "按键,如Enter发送",
        "parameters": {"type": "object", "properties": {"key": {"type": "string"}, "tabId": {"type": "integer"}}, "required": ["key"]}}},
    {"type": "function", "function": {"name": "browser_click", "description": "按ref点击",
        "parameters": {"type": "object", "properties": {"ref": {"type": "integer"}, "tabId": {"type": "integer"}}, "required": ["ref"]}}},
    {"type": "function", "function": {"name": "browser_type", "description": "按ref输入",
        "parameters": {"type": "object", "properties": {"ref": {"type": "integer"}, "text": {"type": "string"}, "tabId": {"type": "integer"}},
                       "required": ["ref", "text"]}}},
    {"type": "function", "function": {"name": "wait_for_ai_response",
        "description": "等网页AI回复完成(事件/静默等待,后端自己探针,等待期不回调模型):发送后调一次,回status=COMPLETED/TIMEOUT/GENERATING+waited_ms/polls/text_len/tabId/title/url;禁连环snapshot/sleep等回复。tabId或url二选一,不填用当前标签",
        "parameters": {"type": "object", "properties": {"tabId": {"type": "integer"}, "url": {"type": "string"},
                        "timeout_ms": {"type": "integer"}, "quiet_ms": {"type": "integer"}, "baseline_len": {"type": "integer"}}}}},
    {"type": "function", "function": {"name": "ask_web_ai", "description": "问网页AI复合动作一次完成:开原会话url(复用标签置前)+有question就DOM找输入框填字+点发送钮/回车+验发送(输入清空或生成中或正文增长;没验到回E_SEND_NOT_VERIFIED不写完成文件;已在生成不重复发;输入框已有同问题只点发送不重填)+等正文增长静默quiet>=8000(超时没增长回E_NO_REPLY_GROWTH不读旧回复冒充)+DOM直读最后一条助手回复+写文件回落点。question空=只读已有最后回复。回output_path/bytes/reply_chars/sent_verified/send_how/input_len_after/baseline_len/final_text_len/growth_chars/title/url/tabId/waited_ms。问Gemini/ChatGPT/Grok只用这个,别分步goto/snapshot/type/wait",
        "parameters": {"type": "object", "properties": {"url": {"type": "string"}, "question": {"type": "string"}, "output_path": {"type": "string"}, "timeout_ms": {"type": "integer"}, "quiet_ms": {"type": "integer"}}, "required": ["url"]}}},
    {"type": "function", "function": {"name": "sysinfo", "description": "系统信息",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "pull_file",
        "description": "拉文件回本地(截图/成品首选,一调就拉):src_path源完整路径;dst_path/dst_name可选,不填默认落本号成品;后端分块并行拉+MD5验,只回落点/bytes/md5/ms。禁自己拼python分块拉",
        "parameters": {"type": "object", "properties": {
                                                         "src_path": {"type": "string"},
                                                         "dst_path": {"type": "string"},
                                                         "dst_name": {"type": "string"}},
                       "required": ["src_path"]}}},
    {"type": "function", "function": {"name": "web_search",
        "description": "联网搜索(Exa免密钥,客户端同款):找不到入口/不知道怎么做/第一次报错先搜再试,换关键词多维度搜;回title/url/snippet。第二次还报错才找调度转主助手",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
                       "required": ["query"]}}},
    {"type": "function", "function": {"name": "file_read", "description": "读本地文件全文。示例:{\"path\":\"D:\\\\模型\\\\技能库\\\\02-搜索规矩.md\"}",
        "parameters": {"type": "object", "properties": {"path": {"type": "string", "description": "完整路径"}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "file_write", "description": "写本地文件(覆盖)。示例:{\"path\":\"D:\\\\模型\\\\7号\\\\成品\\\\a.py\",\"content\":\"一行内容\\n\"}",
        "parameters": {"type": "object", "properties": {"path": {"type": "string", "description": "完整路径"}, "content": {"type": "string", "description": "文件全文"}}, "required": ["path", "content"]}}},
    {"type": "function", "function": {"name": "exec_python", "description": "跑Python代码回stdout/exitCode。示例:{\"code\":\"print(1+1)\"}",
        "parameters": {"type": "object", "properties": {"code": {"type": "string", "description": "非空Python代码"}}, "required": ["code"]}}},
    {"type": "function", "function": {"name": "exec_cmd", "description": "跑cmd命令回stdout/exitCode。示例:{\"command\":\"dir D:\\\\模型\"}",
        "parameters": {"type": "object", "properties": {"command": {"type": "string", "description": "非空命令"}}, "required": ["command"]}}},
    {"type": "function", "function": {"name": "kb_search", "description": "搜本地知识库(路由器服务器)。服务器/路由器/隧道/中转/签到中心出问题先搜这里再动手。示例:{\"query\":\"路由器服务器\"}",
        "parameters": {"type": "object", "properties": {"query": {"type": "string", "description": "关键词"}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "kb_read", "description": "读知识库文件(按文件名片段)。示例:{\"path\":\"07-中转\"}",
        "parameters": {"type": "object", "properties": {"path": {"type": "string", "description": "文件名或片段"}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "hub_cmd",
        "description": "命名工具hub_cmd{kind,tool,args},args必须是对象。跑Python:kind=exec tool=python args={code:非空代码};跑命令:kind=exec tool=cmd args={command:非空命令};读文件:kind=file tool=read args={path:完整路径};写文件:kind=file tool=write args={path,content}。禁tool=run/sh等编名,空code/command回E1004,写错kind/tool回E1003看allowed+hint。去哪台中转代码定,你不用选",
        "parameters": {"type": "object", "properties": {"kind": {"type": "string"}, "tool": {"type": "string"},
                                                         "args": {"type": "object"}}, "required": ["kind", "tool"]}}}]

TOOL_CMD = {
    'file_read': lambda a: {'kind': 'file', 'tool': 'read', 'args': {'path': a['path']}},
    'file_write': lambda a: {'kind': 'file', 'tool': 'write', 'args': {'path': a['path'], 'content': a['content']}},
    'exec_python': lambda a: {'kind': 'exec', 'tool': 'python', 'args': {'code': a['code']}, 'code': a['code']},
    'exec_cmd': lambda a: {'kind': 'exec', 'tool': 'cmd', 'args': {'command': a['command']}, 'command': a['command']},
    'kb_search': lambda a: {'kind': 'kb', 'tool': 'search', 'args': {'query': a['query']}},
    'kb_read': lambda a: {'kind': 'kb', 'tool': 'read', 'args': {'path': a['path']}},
    'browser_goto': lambda a: {'kind': 'browser', 'tool': 'goto', 'args': {'url': a['url'], **{k: a[k] for k in ('tabId','background') if a.get(k) is not None}}},  # ABH-PARALLEL
    'browser_tabs': lambda a: {'kind': 'browser', 'tool': 'tabs', 'args': {}},
    'browser_snapshot': lambda a: {'kind': 'browser', 'tool': 'snapshot',
                                   'args': {'interactive': not a.get('text'), 'text': bool(a.get('text')), 'limit': a.get('limit', 400 if a.get('text') else 40), **({'tabId': a['tabId']} if a.get('tabId') is not None else {})}},
    'browser_click': lambda a: {'kind': 'browser', 'tool': 'click', 'args': {'ref': int(a['ref']), **({'tabId': a['tabId']} if a.get('tabId') is not None else {})}},
    'browser_press': lambda a: {'kind': 'browser', 'tool': 'press', 'args': {'key': a['key'], **({'tabId': a['tabId']} if a.get('tabId') is not None else {})}},
    'browser_type': lambda a: {'kind': 'browser', 'tool': 'type', 'args': {'ref': int(a['ref']), 'text': a['text'], **({'tabId': a['tabId']} if a.get('tabId') is not None else {})}},
    'sysinfo': lambda a: {'kind': 'sys', 'tool': 'sysinfo'},
    'web_search': lambda a: {'kind': 'web', 'tool': 'web_search',
                             'args': {'query': a.get('query') or a.get('q') or '', 'limit': a.get('limit', 10)}},
    'hub_cmd': lambda a: {'kind': a['kind'], 'tool': a.get('tool',''),
                          'code': (a.get('args') or {}).get('code','') if isinstance(a.get('args'), dict) else '',
                          'command': (a.get('args') or {}).get('command','') if isinstance(a.get('args'), dict) else '',
                          'args': a.get('args') if isinstance(a.get('args'), dict) else {}}}


# DOPT-20261223 a: 每单工具瘦身: 按任务只暴露需要的工具+hub_cmd kinds, 描述同步收窄;
# 没认出类别回全量防饿死; allowed外工具在run_tool回E1003+allowed+copy_format照抄格式
TASK_TOOLS = {}  # aid -> {'tools':[...],'kinds':[...],'id':rid} 本单allowed, 派单时登记
_ALL_KINDS = ['browser','desktop','bitbrowser','jianying','python','shell','file','web','kb','sys','exec','winmcp','batch']
_BROWSER_KW = ('浏览器','网页','网站','标签','http://','https://','gemini','chatgpt','grok','deepseek',
               'facebook','youtube','snapshot','goto','点击','输入框','回复','问ai','比特浏览器','配置页','页面','登录页')
_WAIT_KW = ('gemini','chatgpt','grok','deepseek','回复','等ai','问ai')
_PULL_KW = ('pull_file','拉回','拉取','成品','截图','收件箱','拉到本地','下载回')
_SYS_KW = ('sysinfo','系统信息','在线名单','执行器状态','进程','电脑状态')
_DESKTOP_KW = ('桌面','窗口','置前','截图','剪映','desktop')
_CODE_KW = ('文件','代码','脚本','python','编译','修复','日志','目录','路径','.py','.md','.json',
            'server','后端','派单','中转','技能','知识库','搜索','改','写','读','查','验','测')
def _tools_for_task(task):
    t = str(task or ''); tl = t.lower()
    def has(kws): return any(k in tl for k in kws)
    browser = has(_BROWSER_KW); pull = has(_PULL_KW); sysi = has(_SYS_KW)
    if not browser and not pull and not sysi and not has(_CODE_KW):
        return list(TOOLS), list(_ALL_KINDS), False  # 没认出类别不瘦身, 防把活饿死
    kinds = ['file','exec','web','kb','sys']
    if browser: kinds.append('browser')
    if has(_DESKTOP_KW): kinds.append('desktop')
    if '比特' in t or 'bitbrowser' in tl: kinds.append('bitbrowser')
    if '剪映' in t or 'capcut' in tl: kinds.append('jianying')
    if 'winmcp' in tl or '拖拽' in t: kinds.append('winmcp')
    if 'batch' in tl: kinds.append('batch')
    for k in _ALL_KINDS:  # 任务明写kind=xxx的照给
        if ('kind=' + k) in tl or ('kind="' + k) in tl or ("kind='" + k) in tl:
            if k not in kinds: kinds.append(k)
    names = ['hub_cmd','web_search','file_read','file_write','exec_python','exec_cmd','kb_search','kb_read']  # SR3命名工具优先,hub_cmd兜底
    # ASKSEND-20261223:问三家强制ask_web_ai,不暴露分步浏览器工具防填字没发送
    ask_ai_only = bool(browser and (('ask_web_ai' in tl) or (has(('gemini','chatgpt','grok')) and has(('问','原会话','回复','发送','核实'))))
                       and not has(('比特','bitbrowser','facebook','youtube','instagram')))
    if ask_ai_only:
        if 'browser' in kinds: kinds.remove('browser')
        names.append('ask_web_ai')  # 不给wait:ask_web_ai已等回复完,多调wait曾E2001耗121s
    elif browser:
        names += ['browser_goto','browser_tabs','browser_snapshot','browser_press','browser_click','browser_type']
        names.append('ask_web_ai')
        if has(_WAIT_KW): names.append('wait_for_ai_response')
    if pull: names.append('pull_file')
    if sysi: names.append('sysinfo')
    for x in TOOLS:  # 任务明写工具名的照给
        n = x['function']['name']
        if n in tl and n not in names: names.append(n)
    out = []
    for x in TOOLS:
        n = x['function']['name']
        if n not in names: continue
        if n == 'hub_cmd':
            import copy as _copy2
            y = _copy2.deepcopy(x)
            y['function']['description'] = ('命名工具hub_cmd{kind,tool,args},args必须是对象。本单只许kind:' + ','.join(kinds) +
                '。跑Python:kind=exec tool=python args={code:非空代码};跑命令:kind=exec tool=cmd args={command:非空命令};'
                '读/写文件:kind=file tool=read/write args={path:完整路径,content};搜网用web_search{query}。'
                '禁编tool名,空code/command回E1004,错工具回E1003看allowed+copy_format照抄。去哪台中转代码定,你不用选')
            out.append(y)
        else:
            out.append(x)
    return out, kinds, ask_ai_only

def _eval_page(executor, tab_id, expr):
    r=route_tool({'kind':'browser','tool':'debug','args':{'op':'evaluate','tabId':tab_id,'expression':expr}},executor,timeout=30)
    d=r.get('data') or {}
    v=d.get('value') if isinstance(d,dict) else None
    if isinstance(v,str):
        try: return json.loads(v)
        except Exception: return {'text_len':len(v),'tail':v[-200:]}
    return v if isinstance(v,dict) else {}

def wait_for_ai_response(args, aid, executor):
    """事件/静默等待:后端探针(生成钮+正文长度稳定),等待期模型调用0次、snapshot0次。"""
    args=args if isinstance(args,dict) else {}
    timeout_ms=max(1000,min(int(args.get('timeout_ms') or 120000),180000))
    quiet_ms=max(5000,min(int(args.get('quiet_ms') or 8000),15000))  # P0:3000段落停顿误判,实测10000成功
    baseline=int(args.get('baseline_len') or 0)
    tab_id=args.get('tabId') or args.get('tab_id')
    url=args.get('url') or ''
    tr=route_tool({'kind':'browser','tool':'tabs','args':{'agent_id':aid}},executor,timeout=30)  # ABH-PARALLEL tabs只读不拿锁
    tabs=((tr.get('data') or {}).get('tabs') or [])
    if not tab_id and url:
        from urllib.parse import urlparse as _up3
        host=(_up3(url).hostname or '').removeprefix('www.')
        m=[t for t in tabs if host and ((_up3(t.get('url') or '').hostname or '').removeprefix('www.')==host)]
        if m: tab_id=m[-1].get('id')
    if not tab_id: tab_id=(tr.get('data') or {}).get('current')
    tab=next((t for t in tabs if t.get('id')==tab_id),{})
    if not tab_id:
        return {'ok':False,'code':'E2006','status':'FAILED','error':'no tab to wait','tabs':len(tabs)}
    expr=("(()=>{const t=document.body?document.body.innerText:'';"
          "const btns=[...document.querySelectorAll('button')].map(b=>(b.getAttribute('aria-label')||b.innerText||'').trim());"
          "const gen=btns.some(x=>/stop|停止/i.test(x)&&!/copy|复制/i.test(x));"
          "const copy=btns.filter(x=>/copy|复制/i.test(x)).length;"
          "return JSON.stringify({text_len:t.length,generating:gen,copy_buttons:copy,title:document.title,url:location.href,tail:t.slice(-160),text:t.slice(-12000)});})()")
    t0=time.time(); polls=0; last_len=-1; stable_since=None; seen_gen=False; last={}
    while True:
        with _browser_lock((str(executor),str(tab_id))):  # ABH-PARALLEL 探针只锁本标签,等待间隔放锁
            BROWSER_OWNER[(str(executor),str(tab_id))]={'aid':aid,'tool':'wait_for_ai_response','ts':ts_ms()}
            try: last=_eval_page(executor,tab_id,expr) or {}
            except Exception as e: last={'error':str(e)[:200]}
        polls+=1
        now=time.time(); waited=int((now-t0)*1000)
        ln=int(last.get('text_len') or 0); gen=bool(last.get('generating'))
        if gen: seen_gen=True
        if ln!=last_len:
            last_len=ln; stable_since=now
        quiet_for=int((now-(stable_since or now))*1000)
        _cb=int(last.get('copy_buttons') or 0)
        _silent=(ln>=max(2000,baseline+1200) and quiet_for>=max(quiet_ms*2,20000))
        done=(not gen) and ln>max(200,baseline+200) and quiet_for>=quiet_ms and polls>=2  # Grok坑:copy钮aria不含copy时_cb=0曾卡死,正文静默即完成
        _readback=('copy_buttons' if _cb>=1 else ('text_silent' if _silent else 'pending'))
        if done:
            return {'ok':True,'code':'OK','status':'COMPLETED','tabId':tab_id,'title':last.get('title') or tab.get('title'),
                    'url':last.get('url') or tab.get('url'),'waited_ms':waited,'polls':polls,'snapshot_calls':0,
                    'model_calls_during_wait':0,'text_len':ln,'quiet_ms':quiet_for,'seen_generating':seen_gen,
                    'copy_buttons':last.get('copy_buttons'),'readback':_readback,'degraded':bool(_cb<1 and _silent),'browser_owner':aid,'text':last.get('text') or '','tail':last.get('tail') or ''}
        if waited>=timeout_ms:
            return {'ok':False,'code':'E2001','status':'TIMEOUT' if not gen else 'GENERATING','tabId':tab_id,
                    'title':last.get('title') or tab.get('title'),'url':last.get('url') or tab.get('url'),
                    'waited_ms':waited,'polls':polls,'snapshot_calls':0,'model_calls_during_wait':0,
                    'text_len':ln,'generating':gen,'copy_buttons':last.get('copy_buttons'),'readback':_readback,'error':'wait timeout, not completed (未死卡:已回可读正文长度)'}
        time.sleep(1)


# ASK-DEDUP-20261223 Ha: 同页面同问题重复浏览器任务按页面+问题哈希拦重复,
# 回执说明已问过/正在问,不重复打开不重复问。只读(question空)不拦。
ASK_DEDUP = {}
ASK_DEDUP_LOCK = threading.Lock()
ASK_DEDUP_TTL_S = 1800
def _ask_dedup_key(url, question):
    u = str(url or '').strip().rstrip('/')
    q = ' '.join(str(question or '').split())
    return hashlib.sha256((u + '\n' + q).encode('utf-8')).hexdigest()
def ask_web_ai(args, aid, executor):
    args = args if isinstance(args, dict) else {}
    url = str(args.get('url') or '').strip()
    question = str(args.get('question') or '')
    if not url or not question.strip() or args.get('force'):
        return _ask_web_ai_raw(args, aid, executor)
    key = _ask_dedup_key(url, question)
    now = time.time()
    with ASK_DEDUP_LOCK:
        for k in [k for k, v in ASK_DEDUP.items() if now - v.get('ts', 0) > ASK_DEDUP_TTL_S]:
            ASK_DEDUP.pop(k, None)
        prev = ASK_DEDUP.get(key)
        if prev:
            age = int(now - prev.get('ts', now))
            return {'ok': True, 'code': 'E_DUP_QUESTION', 'dup': True,
                    'status': 'DUPLICATE_' + str(prev.get('state', 'asking')).upper(),
                    'error': None,
                    'msg': ('同页面同问题' + ('正在问' if prev.get('state') == 'asking' else '已问过')
                            + '(age_s=%d,首问号=%s),不重复打开不重复问;等首问回执或用已有成品' % (age, prev.get('aid'))),
                    'url': url, 'dedup_key': key[:16], 'age_s': age,
                    'first_aid': prev.get('aid'),
                    'output_path': prev.get('output_path'), 'bytes': prev.get('bytes'),
                    'reply_chars': prev.get('reply_chars')}
        ASK_DEDUP[key] = {'ts': now, 'state': 'asking', 'aid': aid, 'url': url}
    out = _ask_web_ai_raw(args, aid, executor)
    with ASK_DEDUP_LOCK:
        if isinstance(out, dict) and out.get('ok'):
            ASK_DEDUP[key] = {'ts': time.time(), 'state': 'done', 'aid': aid, 'url': url,
                              'output_path': out.get('output_path'), 'bytes': out.get('bytes'),
                              'reply_chars': out.get('reply_chars')}
        else:
            ASK_DEDUP.pop(key, None)  # 失败不占位,允许重试
    return out

def _ask_web_ai_raw(args, aid, executor):
    """复合动作一次完成:开原会话/填字/点发送/验发送/等增长静默/DOM直读/写文件。
    ASKSEND-20261223:没验到发送(输入清空/生成中/正文增长)回E_SEND_NOT_VERIFIED;
    超时正文没增长回E_NO_REPLY_GROWTH,不读旧回复冒充完成;已在生成不重复发。"""
    args = args if isinstance(args, dict) else {}
    url = str(args.get('url') or '').strip()
    question = str(args.get('question') or '')
    timeout_ms = max(5000, min(int(args.get('timeout_ms') or 180000), 240000))
    quiet_ms = max(3000, min(int(args.get('quiet_ms') or 8000), 15000))
    if not url:
        return {'ok': False, 'code': 'E1005', 'error': 'ask_web_ai缺url(原会话网址)'}
    t0 = time.time(); internal = []
    gr = _run_tool_raw('browser_goto', {'url': url}, aid, executor)
    internal.append('goto:' + str(gr.get('code')))
    tab_id = gr.get('tabId') or ((gr.get('data') or {}).get('tabId') if isinstance(gr.get('data'), dict) else None)
    if not tab_id:
        tr = route_tool({'kind': 'browser', 'tool': 'tabs', 'args': {'agent_id': aid}}, executor, timeout=30)
        from urllib.parse import urlparse as _up4
        host = (_up4(url).hostname or '').removeprefix('www.')
        tabs = ((tr.get('data') or {}).get('tabs') or [])
        m = [x for x in tabs if host and ((_up4(x.get('url') or '').hostname or '').removeprefix('www.') == host)]
        if m: tab_id = m[-1].get('id')
        if not tab_id: tab_id = (tr.get('data') or {}).get('current')
    if not tab_id:
        return {'ok': False, 'code': 'E2005', 'error': 'ask_web_ai开不了原会话:goto=' + str(gr.get('code')) + ' ' + str(gr.get('error') or '')[:160],
                'internal_steps': internal}
    _find = ("function _inp(){var cs=[].slice.call(document.querySelectorAll('textarea,[contenteditable=\"true\"]'))"
             ".filter(function(e){var r=e.getBoundingClientRect();return r.width>80&&r.height>10;});"
             "cs.sort(function(a,b){var ra=a.getBoundingClientRect(),rb=b.getBoundingClientRect();return ra.width*ra.height-rb.width*rb.height;});"
             "return cs.length?cs[cs.length-1]:null;}"
             "function _ival(e){return e?(e.value!==undefined&&e.tagName==='TEXTAREA'?e.value:(e.innerText||'')):'';}")
    probe = ("(()=>{" + _find +
             "var t=document.body?document.body.innerText:'';"
             "var btns=[].slice.call(document.querySelectorAll('button')).map(function(b){return (b.getAttribute('aria-label')||b.innerText||'').trim();});"
             "var gen=btns.some(function(x){return /stop|停止/i.test(x)&&!/copy|复制/i.test(x);});"
             "var el=_inp();var iv=_ival(el);"
             "return JSON.stringify({text_len:t.length,generating:gen,title:document.title,url:location.href,input_len:iv.trim().length,input_head:iv.trim().slice(0,60)});})()")
    base = _eval_page(executor, tab_id, probe) or {}
    for _bw in range(6):  # goto后等正文加载,防baseline=20虚增growth
        if int(base.get('text_len') or 0) > 500: break
        time.sleep(1); base = _eval_page(executor, tab_id, probe) or base
    baseline = int(base.get('text_len') or 0)
    internal.append('baseline:%d input:%d gen:%s' % (baseline, int(base.get('input_len') or 0), bool(base.get('generating'))))
    sent_verified = None; send_how = ''; post_send_len = baseline
    if question.strip():
        qhead = ''.join(question.split())[:30]
        ihead = ''.join(str(base.get('input_head') or '').split())[:30]
        already_filled = bool(qhead and ihead and (qhead[:20] in ihead or ihead[:20] in qhead)
                              and int(base.get('input_len') or 0) >= len(question.strip()) * 0.7)
        if base.get('generating'):
            sent_verified = 'already_generating'; send_how = 'none_already_generating'
            internal.append('send:skip_already_generating')
        else:
            if not already_filled:
                fill_js = ("(()=>{" + _find + "var q=" + json.dumps(question) + ";var el=_inp();"
                           "if(!el)return JSON.stringify({found:false});el.focus();"
                           "if(el.isContentEditable){document.execCommand('selectAll',false,null);document.execCommand('insertText',false,q);}"
                           "else{var s=Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el),'value');"
                           "if(s&&s.set)s.set.call(el,q);else el.value=q;}"
                           "el.dispatchEvent(new InputEvent('input',{bubbles:true,inputType:'insertText',data:q}));"
                           "el.dispatchEvent(new Event('change',{bubbles:true}));"
                           "return JSON.stringify({found:true,input_len:_ival(el).trim().length});})()")
                filled = None
                for _try in range(3):
                    filled = _eval_page(executor, tab_id, fill_js) or {}
                    if filled.get('found') and int(filled.get('input_len') or 0) > 0: break
                    time.sleep(1.5)
                internal.append('fill:' + json.dumps(filled, ensure_ascii=False)[:80])
                if not (filled and filled.get('found')):
                    return {'ok': False, 'code': 'E2006', 'error': 'ask_web_ai输入框DOM遍历3次没找到,已停不乱点', 'tabId': tab_id,
                            'title': base.get('title'), 'url': base.get('url') or url, 'sent_verified': False, 'internal_steps': internal}
                time.sleep(0.8)
            else:
                internal.append('fill:skip_already_filled_input_len=%d' % int(base.get('input_len') or 0))
            send_js = ("(()=>{" + _find +
                       "var btns=[].slice.call(document.querySelectorAll('button')).filter(function(b){var r=b.getBoundingClientRect();return r.width>0&&r.height>0&&!b.disabled;});"
                       "var b=btns.filter(function(x){return /send|submit/i.test(x.getAttribute('data-testid')||'');})[0]"
                       "||btns.filter(function(x){return /^(send|submit|发送|提交)/i.test((x.getAttribute('aria-label')||'').trim());})[0]"
                       "||btns.filter(function(x){return /send|submit|发送|提交/i.test((x.getAttribute('aria-label')||'')+' '+(x.innerText||''));})[0];"
                       "if(b){b.click();return JSON.stringify({sent:true,how:'button:'+((b.getAttribute('aria-label')||b.innerText||'').trim().slice(0,30))});}"
                       "var el=_inp();if(el){el.focus();['keydown','keypress','keyup'].forEach(function(tp){"
                       "el.dispatchEvent(new KeyboardEvent(tp,{key:'Enter',code:'Enter',keyCode:13,which:13,bubbles:true,cancelable:true}));});"
                       "return JSON.stringify({sent:true,how:'enter'});}"
                       "return JSON.stringify({sent:false,how:'no_button_no_input'});})()")
            deadline = time.time() + 12; tries = 0; last_probe = base
            while time.time() < deadline:
                tries += 1
                sr = _eval_page(executor, tab_id, send_js) or {}
                send_how = str(sr.get('how') or '')
                internal.append('send_try%d:%s' % (tries, send_how))
                for _ in range(4):
                    time.sleep(0.7)
                    last_probe = _eval_page(executor, tab_id, probe) or {}
                    il = int(last_probe.get('input_len') or 0)
                    if last_probe.get('generating'):
                        sent_verified = 'generating'; break
                    if il <= 2:
                        sent_verified = 'input_cleared'; break
                    if int(last_probe.get('text_len') or 0) > baseline + 120 and il < len(question.strip()) * 0.5:
                        sent_verified = 'body_grew'; break
                if sent_verified: break
                if tries >= 3: break
            post = _eval_page(executor, tab_id, probe) or last_probe
            post_send_len = int(post.get('text_len') or baseline)
            internal.append('verify:%s input_after:%d len:%d' % (sent_verified, int(post.get('input_len') or 0), post_send_len))
            if not sent_verified:
                return {'ok': False, 'code': 'E_SEND_NOT_VERIFIED', 'sent_verified': False, 'send_how': send_how,
                        'error': 'ask_web_ai填字后点发送3次没验到发送(输入没清空/没生成/正文没增长),不认定完成,不写完成文件;查页面发送钮/登录/限流后重试',
                        'tabId': tab_id, 'title': post.get('title') or base.get('title'), 'url': post.get('url') or url,
                        'input_len_after': int(post.get('input_len') or 0), 'baseline_len': baseline,
                        'final_text_len': post_send_len, 'internal_steps': internal}
    polls = 0; last_len = -1; stable_since = None; seen_gen = bool(base.get('generating')); last = base; quiet_for = 0
    while True:
        last = _eval_page(executor, tab_id, probe) or {}
        polls += 1; now = time.time(); waited = int((now - t0) * 1000)
        ln = int(last.get('text_len') or 0); gen = bool(last.get('generating'))
        if gen: seen_gen = True
        if ln != last_len: last_len = ln; stable_since = now
        quiet_for = int((now - (stable_since or now)) * 1000)
        grown = (ln > min(baseline, post_send_len) + 200) if question.strip() else ln > 200
        if (not gen) and grown and quiet_for >= quiet_ms and polls >= 3:
            break
        if waited >= timeout_ms:
            internal.append('wait:timeout polls=%d len=%d gen=%s grown=%s' % (polls, ln, gen, grown))
            if question.strip() and gen:
                return {'ok': False, 'code': 'E_GENERATING_TIMEOUT', 'sent_verified': sent_verified, 'send_how': send_how,
                        'error': 'ask_web_ai已发送但等回复超时仍在生成,不认定完成', 'tabId': tab_id,
                        'title': last.get('title'), 'url': last.get('url') or url, 'baseline_len': baseline,
                        'final_text_len': ln, 'growth_chars': ln - baseline, 'waited_ms': waited, 'internal_steps': internal,
                        **(_ask_partial_dump(args, aid, tab_id, executor, last, internal) or {})}
            if question.strip() and not grown:
                return {'ok': False, 'code': 'E_NO_REPLY_GROWTH', 'sent_verified': sent_verified, 'send_how': send_how,
                        'error': 'ask_web_ai已验发送但正文没增长(疑限流/无正文/卡死),不读旧回复冒充完成', 'tabId': tab_id,
                        'title': last.get('title'), 'url': last.get('url') or url, 'baseline_len': baseline,
                        'final_text_len': ln, 'growth_chars': ln - baseline, 'waited_ms': waited, 'internal_steps': internal}
            break
        time.sleep(1)
    internal.append('wait:polls=%d len=%d quiet=%dms gen=%s' % (polls, last_len, quiet_for, seen_gen))
    read_js = ("(()=>{const sels=['[data-response-markdown=\"true\"]','[data-message-author-role=\"assistant\"]','.model-response','[data-testid*=\"message\"]','[class*=\"markdown\"]','.prose','[class*=\"message-content\"]','[class*=\"response\"]','article'];"
               "let best='';let src='';"
               "for(const s of sels){const els=[...document.querySelectorAll(s)].map(e=>(e.innerText||'').trim()).filter(x=>x.length>50);"
               "if(els.length){best=els[els.length-1];src=s;break;}}"
               "if(best.length<2000){var _m=document.querySelector('main');var _mt=_m?_m.innerText:(document.body?document.body.innerText:'');"
               "var _mk=" + json.dumps(question.strip()[-30:]) + ";var _i=_mk?_mt.lastIndexOf(_mk):-1;"
               "var _cand=_i>=0?_mt.slice(_i+_mk.length).trim():_mt.slice(-16000);"
               "if(_cand.length>best.length){best=_cand;src='main-after-question';}}"
               "return JSON.stringify({reply:best.slice(-16000),reply_len:best.length,source:src,title:document.title,url:location.href,"
               "text_len:(document.body?document.body.innerText:'').length});})()")
    rd = _eval_page(executor, tab_id, read_js) or {}
    reply = str(rd.get('reply') or '')
    internal.append('read:%s reply_chars=%d' % (rd.get('source'), len(reply)))
    if len(reply) < 20:
        return {'ok': False, 'code': 'E2002', 'error': 'ask_web_ai DOM直读回复太短(%d字),不认定完成' % len(reply),
                'tabId': tab_id, 'title': rd.get('title'), 'url': rd.get('url') or url,
                'sent_verified': sent_verified, 'internal_steps': internal}
    if question.strip() and ''.join(reply.split())[:40] == ''.join(question.split())[:40] and len(reply) < len(question) + 300:
        return {'ok': False, 'code': 'E_NO_REPLY_GROWTH', 'sent_verified': sent_verified,
                'error': 'ask_web_ai读回的是自己问题不是新回复,不认定完成', 'tabId': tab_id,
                'title': rd.get('title'), 'url': rd.get('url') or url, 'internal_steps': internal}
    out_path = str(args.get('output_path') or '').strip()
    if not out_path:
        try: _od = agent_dirs(load_cfg(), aid)['output_dir']
        except Exception: _od = BASE
        out_path = os.path.join(_od, 'ask_web_ai_' + time.strftime('%Y%m%d-%H%M%S') + '.md')
    try:
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, 'w', encoding='utf-8') as _f: _f.write(reply)
        _bytes = os.path.getsize(out_path)
    except Exception as e:
        return {'ok': False, 'code': 'E2002', 'error': 'ask_web_ai写文件失败:' + str(e)[:160], 'tabId': tab_id,
                'reply_chars': len(reply), 'sent_verified': sent_verified, 'internal_steps': internal}
    internal.append('write:%dB' % _bytes)
    fin = _eval_page(executor, tab_id, probe) or {}
    return {'ok': True, 'code': 'OK', 'status': 'COMPLETED', 'tabId': tab_id,
            'title': rd.get('title') or base.get('title'), 'url': rd.get('url') or url,
            'output_path': out_path, 'bytes': _bytes, 'reply_chars': len(reply),
            'sent_verified': sent_verified or 'read_only', 'send_how': send_how,
            'input_len_after': int(fin.get('input_len') or 0),
            'baseline_len': baseline, 'final_text_len': int(fin.get('text_len') or last_len),
            'growth_chars': int(fin.get('text_len') or last_len) - baseline,
            'reply_tail': reply[-300:], 'reply_text': reply[:8000],
            'waited_ms': int((time.time() - t0) * 1000), 'polls': polls, 'snapshot_calls': 0,
            'internal_steps': internal, 'internal_step_count': len(internal)}

def _run_calls_parallel(calls, aid, executor):
    """一轮多工具并行执行(SR2对照Cherry),结果按原序回,处理/记账仍顺序。"""
    results = {}
    def _one(ic):
        idx, c = ic; fn = c['function']['name']
        try: a = json.loads(c['function'].get('arguments') or '{}')
        except Exception: a = {}
        _t = time.time(); r = run_tool(fn, a, aid, executor)
        return idx, r, int((time.time() - _t) * 1000)
    with ThreadPoolExecutor(max_workers=min(8, len(calls))) as _pool:
        for idx, r, ms in _pool.map(_one, list(enumerate(calls))):
            results[idx] = (r, ms)
    return results

def _run_tool_raw(name, args, aid, executor):
    if stopped(aid):
        return {"ok": False, "code": "E2010", "error": "STOPPED"}
    _sw=_executor_switch_attempt(args if isinstance(args,dict) else {})
    if _sw: return _executor_switch_result(_sw[0],_sw[1])
    if name == 'pull_file':
        return pull_file(args if isinstance(args, dict) else {}, aid, executor)
    if name == 'wait_for_ai_response':
        return wait_for_ai_response(args if isinstance(args, dict) else {}, aid, executor)
    if name == 'ask_web_ai':
        return ask_web_ai(args if isinstance(args, dict) else {}, aid, executor)
    if name not in TOOL_CMD:
        return _a05_e1003({"ok": False, "code": "E1003", "error_class": "E_TOOL_NOT_FOUND", "error": "unknown tool " + name + "; allowed: " + ",".join(sorted(TOOL_CMD)+["pull_file","wait_for_ai_response","ask_web_ai"])}, locals())
    if name == 'hub_cmd' and (args.get('kind') not in ('browser','desktop','bitbrowser','jianying','python','shell','file','web','kb','sys','exec','winmcp','batch')):
        return _a05_e1003({"ok": False, "code": "E1003", "error_class": "E_TOOL_NOT_FOUND", "error": "unknown hub_cmd kind " + str(args.get('kind'))}, locals())
    try:
        _ex = norm_executor(args.get('executor')) if args.get('executor') else executor
        _url = None
        if name == 'browser_goto': _url = args.get('url')
        elif name == 'hub_cmd' and args.get('kind') == 'browser' and args.get('tool') == 'goto':
            _url = (args.get('args') or {}).get('url')
        _is_browser = name.startswith('browser_') or (name=='hub_cmd' and args.get('kind')=='browser')
        if _is_browser:
            # ABH-PARALLEL-20261223: 按标签分锁+每号自有标签+agent_id真传;不同号不同标签真并行
            _tool = _browser_tool(name, args)
            _cmd = TOOL_CMD[name](args)
            _cargs = _cmd.setdefault('args', {})
            if not isinstance(_cargs, dict): _cargs = {}; _cmd['args'] = _cargs
            _cargs['agent_id'] = aid
            _others_active = any(k != aid and v > 0 for k, v in list(BROWSER_ACTIVE.items()))
            BROWSER_ACTIVE[aid] = BROWSER_ACTIVE.get(aid, 0) + 1
            try:
                if _tool not in ('goto','tabs','browsers','open') and not _cargs.get('tabId'):
                    _own = BROWSER_AGENT_LAST.get((str(_ex), aid))
                    if _own: _cargs['tabId'] = _own
                _host = ''
                if _url and _tool == 'goto':
                    try:
                        from urllib.parse import urlparse as _up
                        _host = (_up(_url).hostname or '').removeprefix('www.')
                    except Exception: pass
                    if _others_active and _cargs.get('background') is None:
                        _cargs['background'] = True  # 别人正用:后台加载不抢前台
                    if not _cargs.get('tabId'):
                        try:
                            _tr = route_tool({'kind':'browser','tool':'tabs','args':{'agent_id':aid}}, _ex, timeout=30)
                            _tabs = ((_tr.get('data') or {}).get('tabs') or [])
                            _ids = {t.get('id') for t in _tabs}
                            _match = [t for t in _tabs if _host and ((_up(t.get('url') or '').hostname or '').removeprefix('www.') == _host)]
                            with _BROWSER_LOCKS_GUARD:  # 认领原子化:两号同站同时goto不抢同一标签
                                _own_tid = BROWSER_AGENT_TAB.get((str(_ex), aid, _host))
                                _pick = next((t for t in _match if t.get('id') == _own_tid), None)
                                if _pick is None:
                                    _pick = next((t for t in _match if BROWSER_TAB_OWNER.get((str(_ex), t.get('id'))) in (None, aid)), None)
                                if _pick is not None:
                                    _cargs['tabId'] = _pick['id']
                                    BROWSER_TAB_OWNER[(str(_ex), _pick['id'])] = aid
                                    _cargs['reused_tab'] = True
                                elif _match:
                                    _cargs['forceNewTab'] = True; _cargs['newTab'] = True  # 同站标签是别人的,开自己的
                            _cargs['tab_count_before'] = len(_tabs)
                        except Exception:
                            pass
                if _others_active and _tool in ('click','type','press','scroll','select') and _cargs.get('background') is None:
                    _cargs['background'] = True  # 并行输入不切活动标签抢前台
                _tid = _cargs.get('tabId')
                _owner = BROWSER_TAB_OWNER.get((str(_ex), _tid)) if _tid else None  # ABH-PARALLEL-OWNER 显式tabId不许抢别人标签
                if _tid and _owner not in (None, aid) and _tool not in ('tabs','browsers','snapshot','debug','screenshot'):
                    return {'ok': False, 'code': 'E2006', 'error': '标签%s归%s用,不许抢;用本号标签或goto开自己的' % (_tid, _owner), 'tabId': _tid, 'browser_owner': _owner, 'parallel': True}
                if _tool in ('tabs','browsers'):
                    _key = None
                elif _tid:
                    _key = (str(_ex), str(_tid))
                elif _tool == 'goto':
                    _key = (str(_ex), aid, _host or str(_url or ''))
                else:
                    _key = (str(_ex), aid, 'current')
                _lw = time.time()
                if _key is None:
                    r = route_tool(_cmd, _ex, timeout=180); _wait_ms = 0
                else:
                    with _browser_lock(_key):
                        _wait_ms = int((time.time()-_lw)*1000)
                        BROWSER_OWNER[_key] = {'aid':aid,'tool':_tool,'ts':ts_ms()}
                        r = route_tool(_cmd, _ex, timeout=180)
                if isinstance(r, dict):
                    r['browser_lock_wait_ms'] = _wait_ms; r['browser_owner'] = aid
                    r['parallel'] = True; r['lock_key'] = str(_key)
                    _rtid = r.get('tabId') or ((r.get('data') or {}).get('tabId') if isinstance(r.get('data'), dict) else None) or _tid
                    if _rtid and _tool not in ('tabs','browsers'):
                        _browser_record(_ex, aid, _rtid, _url or r.get('url') or '')
                        r.setdefault('tabId', _rtid)
            finally:
                BROWSER_ACTIVE[aid] = max(0, BROWSER_ACTIVE.get(aid, 1) - 1)
        else:
            r = route_tool(TOOL_CMD[name](args), _ex, timeout=180)
        d = r.get('data') or {}
        if name == 'browser_snapshot' and args.get('text') and d.get('text'):
            return {'ok': r.get('ok'), 'code': r.get('code'), 'title': d.get('title'),
                    'url': d.get('url'), 'text': d['text'][:12000]}
        return r
    except Exception as e:
        return {"ok": False, "code": "E2002", "error": str(e)[:300]}


# SR3-20261223 签名弹回+参数修复(对照Cherry repair/Guard):别名/类型先修一次,仍缺必填弹回签名+示例不空转猜
TOOL_EXAMPLES = {
    'file_read': {'path': 'D:\\模型\\技能库\\02-搜索规矩.md'},
    'file_write': {'path': 'D:\\模型\\7号\\成品\\a.py', 'content': '一行内容\n'},
    'exec_python': {'code': 'print(1+1)'}, 'exec_cmd': {'command': 'dir D:\\模型'},
    'kb_search': {'query': '路由器服务器'}, 'kb_read': {'path': '07-中转'},
    'browser_goto': {'url': 'https://grok.com/c/会话id'}, 'browser_click': {'ref': 12},
    'browser_type': {'ref': 12, 'text': '要填的字'}, 'browser_press': {'key': 'Enter'},
    'web_search': {'query': '关键词'}, 'pull_file': {'src_path': 'D:\\模型\\7号\\成品\\a.png'},
    'ask_web_ai': {'url': 'https://grok.com/c/会话id', 'question': '问题(空=只读已有回复)'},
}
_ARG_ALIASES = {'path': ('file_path', 'filepath', 'filename', 'file', 'src_path'),
                'content': ('text', 'data', 'body'), 'code': ('command', 'script', 'python'),
                'command': ('cmd', 'code'), 'query': ('q', 'keyword', 'keywords'),
                'url': ('link', 'href'), 'ref': ('id', 'index'), 'text': ('value', 'input')}
def _tool_signature(name):
    for _t in TOOLS:
        _f = _t.get('function') or {}
        if _f.get('name') == name:
            return {'name': name, 'description': str(_f.get('description') or '')[:200],
                    'parameters': _f.get('parameters') or {}, 'example': TOOL_EXAMPLES.get(name)}
    return {'name': name, 'required': HG_REQUIRED.get(name) or [], 'example': TOOL_EXAMPLES.get(name)}
def _repair_args(name, args):
    """返回(args, repaired:list)。修:双重编码JSON/别名键/数字字符串转int。"""
    repaired = []
    if isinstance(args, str):
        _a, _ch, _ok = _normalize_args(args)
        if _ok and isinstance(_a, dict): args = _a; repaired.append('args字符串解JSON')
    if not isinstance(args, dict):
        return args, repaired
    args = dict(args)
    for _k in (HG_REQUIRED.get(name) or []):
        if args.get(_k) in (None, ''):
            for _alias in _ARG_ALIASES.get(_k, ()):
                if args.get(_alias) not in (None, ''):
                    args[_k] = args.pop(_alias); repaired.append('%s->%s' % (_alias, _k)); break
    for _k in ('ref', 'tabId', 'limit', 'timeout_ms', 'quiet_ms'):
        if isinstance(args.get(_k), str) and args[_k].strip().lstrip('-').isdigit():
            args[_k] = int(args[_k]); repaired.append(_k + '转int')
    return args, repaired

def run_tool(name, args, aid, executor):
    # DOPT-20261223 a: 本单没暴露的工具/kind回E1003+allowed+copy_format, 不执行
    _tt = TASK_TOOLS.get(aid) or {}
    if _tt.get('tools') and name not in _tt['tools']:
        return {'ok': False, 'code': 'E1003', 'error_class': 'E_TOOL_NOT_FOUND', 'gate': 'task_tools',
                'error': '本单没暴露工具 ' + str(name) + ',未执行;只许用allowed里的工具',
                'allowed': sorted(_tt['tools']),
                'allowed_kinds': {k: TOOL_REGISTRY[k] for k in (_tt.get('kinds') or []) if k in TOOL_REGISTRY},
                'copy_format': _hg_copyfmt('exec/python')}
    if name == 'hub_cmd' and _tt.get('kinds') and isinstance(args, dict) and str(args.get('kind') or '') not in _tt['kinds']:
        return {'ok': False, 'code': 'E1003', 'error_class': 'E_TOOL_NOT_FOUND', 'gate': 'task_tools',
                'error': '本单没暴露hub_cmd kind=' + str(args.get('kind')) + ',未执行;只许allowed里的kind',
                'allowed': {k: TOOL_REGISTRY[k] for k in _tt['kinds'] if k in TOOL_REGISTRY},
                'allowed_tools': sorted(_tt.get('tools') or []),
                'copy_format': _hg_copyfmt('exec/python')}
    if _tt.get('ask_ai_only') and (str(name).startswith('browser_') or (name == 'hub_cmd' and isinstance(args, dict) and str(args.get('kind') or '') == 'browser')):
        return {'ok': False, 'code': 'E_ASK_WEB_AI_ONLY', 'gate': 'ask_send',
                'error': '问Gemini/ChatGPT/Grok禁自己goto/snapshot/evaluate/type填字发送(曾填了没点发送步数卡死),未执行;改调ask_web_ai{url:原会话网址,question:完整问题}一次,后端填字+点发送+验输入清空/生成+等回复+读回落盘'}
    args, _repaired = _repair_args(name, args)  # SR3参数修复一次
    if _repaired:
        try: log_event(aid, '参数修复', name + ' ' + ','.join(_repaired))
        except Exception: pass
    _missing = [k for k in (HG_REQUIRED.get(name) or []) if not isinstance(args, dict) or args.get(k) in (None, '')]
    if _missing:  # SR3签名弹回:带签名+示例,模型照改再调
        return {'ok': False, 'code': 'E1005', 'error_class': 'E_MISSING_ARG', 'gate': 'signature_bounce',
                'error': '参数错缺' + '/'.join(_missing) + ':照signature/example改了再调,别猜',
                'signature': _tool_signature(name), 'repaired': _repaired}
    # HARDGATES-20261222: 门1调用前拦 + 门2回值过滤
    _blk = _hg_precheck(name, args, aid)
    if _blk is not None:
        try: log_event(aid, '硬门1拦下', str(_blk.get('code'))+' '+str(_blk.get('error'))[:160])
        except Exception: pass
        return _blk
    _r = _run_tool_raw(name, args, aid, executor)
    return _hg_filter_result(_r, name, aid)


# ---------- 模型调用: 模仿客户端会话标识 ----------
def snow():
    return '01' + uuid.uuid4().hex[2:32]

def norm_thinking(v, task=''):
    v=str(v or 'auto').strip().lower()
    if v in ('off','none','no','false','0','不思考','关'): return 'off'
    if v in ('on','high','true','1','思考','开','xhigh','medium','low'): return 'high'
    # auto按任务大小:长/大/紧开思考,小任务不开
    t=str(task or '')
    # A02ROOT-20261223: 热点/新闻/简单搜索/开浏览器是小任务不开高思考(多维度搜索曾误触发high,单轮慢30秒)
    if any(k in t for k in ('热点','新闻','打开谷歌浏览器','打开浏览器','小测')) and not any(k in t for k in ('修复','重构','诊断','合成','审查','优化')):
        return 'off'
    big=('批量','整条','全部','分析','诊断','识别','检测','合成','长任务','紧急','尽快','复杂','审查','优化','修复','重构')
    return 'high' if len(t)>180 or any(k in t for k in big) else 'off'

def chat(prov, model, msgs, conv, aid, mimic=True, thinking='off', kind='', tools=None):  # DOPT-20261223 a
    payload={'model': model, 'messages': msgs, 'tools': tools or TOOLS, 'tool_choice': 'auto',
             'user': aid, 'prompt_cache_key': conv,
             'reasoning_effort': ('xhigh' if kind=='qwen' else 'high') if thinking=='high' else 'none',
             'enable_thinking': thinking=='high'}
    body = json.dumps(payload).encode()
    h = {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + prov['key']}
    if prov['ua']:
        h['User-Agent'] = prov['ua']          # 客户端原UA
    if conv:  # 中转认话题看这个头:所有kind都发,mimic=False重试也不能丢
        h['x-opencode-session'] = conv
    if mimic and conv:
        if kind!='trae':
            h['X-Conversation-ID'] = conv
            h['x-session-id'] = conv
            h['X-Conversation-Request-ID'] = snow()
            h['X-Conversation-Message-ID'] = snow()
    req = urllib.request.Request(prov['base'].rstrip('/') + '/chat/completions', data=body, headers=h)
    with urllib.request.urlopen(req, timeout=180) as r:
        raw = r.read().decode('utf-8', 'ignore')
    try:
        j=json.loads(raw)
        try:
            m=j['choices'][0]['message']; j['reasoning_chars']=len(m.get('reasoning_content') or m.get('reasoning') or '')
        except Exception: j['reasoning_chars']=0
        return j
    except Exception:
        pass
    content, calls, usage, reasoning = '', {}, None, ''      # SSE流式累积
    for ln in raw.splitlines():
        if not ln.startswith('data:'):
            continue
        d = ln[5:].strip()
        if d == '[DONE]':
            break
        try:
            j = json.loads(d)
        except Exception:
            continue
        if j.get('usage'):
            usage = j['usage']
        delta = (j.get('choices') or [{}])[0].get('delta') or {}
        content += delta.get('content') or ''
        reasoning += delta.get('reasoning_content') or delta.get('reasoning') or ''
        for tc in delta.get('tool_calls') or []:
            c = calls.setdefault(tc.get('index', 0),
                                 {'id': '', 'type': 'function', 'function': {'name': '', 'arguments': ''}})
            if tc.get('id'):
                c['id'] = tc['id']
            f = tc.get('function') or {}
            c['function']['name'] += f.get('name') or ''
            c['function']['arguments'] += f.get('arguments') or ''
    msg = {'role': 'assistant', 'content': content, '_reasoning_chars': len(reasoning)}
    if calls:
        msg['tool_calls'] = [calls[i] for i in sorted(calls)]
    return {'choices': [{'message': msg}], 'usage': usage, 'reasoning_chars': len(reasoning)}

# ---------- 整单自主闭环 ----------

# SR-20261223 会话路由+浏览器排队(调度独占会话决定权,主助手session丢弃)
try:
    import session_router as _sr
    ROUTER = _sr.Router(os.path.join(BASE, 'sessions.db'))
except Exception:
    traceback.print_exc(); ROUTER = None
_SR_LOG = os.path.join(BASE, 'session_router.log')
def _sr_log(aid, text):
    try:
        with open(_SR_LOG, 'a', encoding='utf-8') as _f:
            _f.write(ts_ms() + ' ' + str(aid) + ' ' + str(text) + chr(10))
    except Exception: pass
    try: log_event(aid, '会话', str(text))
    except Exception: pass
_BROWSER_TASK_KW = ('ai好帮手', '问gemini', '问chatgpt', '问grok', 'gemini', 'chatgpt', 'grok',
                    'browser_goto', 'browser_snapshot', 'browser_tabs', 'browser_click', 'browser_type',
                    'kind=browser', '控浏览器', '打开浏览器', '浏览器操作', '网页ai', 'wait_for_ai_response')
_BROWSER_NEG = ('不打开浏览器', '不要打开浏览器', '不控浏览器', '不要控浏览器', '不用浏览器', '不要用浏览器')
def _is_browser_task(task):
    t = str(task or ''); tl = t.lower()
    if any(k in t for k in _BROWSER_NEG) and not any(k in tl for k in ('问gemini', '问chatgpt', '问grok', 'ai好帮手', 'goto', 'snapshot')):
        return False
    return any(k in tl for k in _BROWSER_TASK_KW)
QUEUE = []   # SR排队: [{body,rid,aid,browser,reason,ts}] 话题在途/浏览器独占,前单完自动跑
QLOCK = threading.Lock()
BROWSER_HOLDER = {'rid': None, 'aid': None}   # AI好帮手只能一个控制
def _agent_busy_rid(aid):
    for _r, _a in list(RUN_AGENT.items()):
        if _a == aid: return _r
    return ''
def _queue_pump():
    while True:
        item = None
        with QLOCK:
            for _it in list(QUEUE):
                if _it.get('wait_rid') and _it['wait_rid'] in RUNNING: continue  # SR4话题在途:前单终态才出队
                if _agent_busy_rid(_it['aid']): continue
                if _it['browser'] and BROWSER_HOLDER['rid']: continue
                QUEUE.remove(_it); item = _it; break
            if item:
                RUNNING.add(item['rid']); RUN_AGENT[item['rid']] = item['aid']
                if item['browser']: BROWSER_HOLDER.update(rid=item['rid'], aid=item['aid'])
        if not item: return
        _sr_log(item['aid'], "排队出队自动跑 id=%s 原因=%s browser=%s" % (item['rid'], item['reason'], item['browser']))
        threading.Thread(target=_run_dispatch, args=(item['body'], item['rid'], item['browser']),
                         daemon=True, name='run-' + str(item['rid'])[:40]).start()
_SR_MSGS = {}  # FIX2 rid -> 本单messages

def _run_dispatch(body, rid, is_browser):
    aid = body.get('agent', 'a01')
    _resume = bool(body.get('resume')) or str(body.get('session', '')).strip() in ('resume', '续派')
    try: live_set(aid, state='忙', id=str(rid), step=0, task=str(body.get('task', ''))[:300], last_code='OK')
    except Exception: pass
    try:
        r = run_agent(aid, body.get('task', ''), rid, '', body.get('executor'), body.get('thinking', 'auto'),
                      ratelimit_test=bool(body.get('ratelimit_test')), parent_id=body.get('parent_id'),
                      system_note=body.get('system_note', ''))
    except Exception as e:
        traceback.print_exc()
        r = {'ok': False, 'code': 'E_STUCK', 'error': '卡住:后台异常 ' + str(e)[:300], 'evidence': traceback.format_exc()[-800:]}
    finally:
        with LOCK: RUNNING.discard(rid); RUN_AGENT.pop(rid, None)
        with QLOCK:
            if BROWSER_HOLDER['rid'] == rid: BROWSER_HOLDER.update(rid=None, aid=None)
    if r.get('code') == 'E_BUSY_TOPIC':  # FIX4
        _link = ROUTER.explicit_link(aid, 'local-default', str(body.get('task', '')), body.get('parent_id')) or {}
        _why = '同一话题在途排队 sid=' + str(r.get('sid'))[:14]
        with QLOCK:
            QUEUE.append({'body': dict(body), 'rid': rid, 'aid': aid, 'browser': is_browser, 'reason': _why,
                          'ts': time.time(), 'wait_rid': str(_link.get('busy_by') or '')})
        live_set(aid, state='闲', id=str(rid), last_code='E_BUSY_TOPIC', receipt=_why)
        log_event(aid, '派单', '排队 id=' + str(rid) + ' ' + _why)
        threading.Timer(5, _queue_pump).start()  # 防前单刚好已结束,没人再唤醒队列
        return
    if _resume: log_event(aid, '派单', "续派 boot=%s id=%s 中断任务已重新接管" % (BOOT_ID, rid))
    if not r.get('ok') and r.get('completed_with_output'):
        _outs = r.get('delivered_outputs') or []
        _rc = ('成品已落盘按完成:' + ';'.join(str(x) for x in _outs)[:300] + ' (原code=' + str(r.get('code')) + ' 步数=' + str(len(r.get('steps') or [])) + ')')
        push_event(aid, '', '完成', code='OK_WITH_OUTPUT', eid=rid, step=len(r.get('steps') or []), receipt=_rc[:400],
                   landmark='receipt_OK_WITH_OUTPUT', delivered=_outs, delivered_count=len(_outs))
        live_set(aid, state='闲', id=str(rid), last_code='OK_WITH_OUTPUT', receipt=_rc[:400])
        log_event(aid, '回执', _rc[:300])
    elif not r.get('ok'):
        push_event(aid, '', '报错', code=str(r.get('code') or ''), eid=rid, step=len(r.get('steps') or []), receipt=str(r.get('error') or '')[:400], landmark='run_fail')
        live_set(aid, state='闲', id=str(rid), last_code=str(r.get('code') or ''), receipt=str(r.get('error') or '')[:400])
        try: log_event(aid, '回执', "%s %sms %s" % (r.get('code'), r.get('ms', ''), str(r.get('error') or '')[:300]), agent_dirs(load_cfg(), aid))
        except Exception: log_event(aid, '回执', "%s %s" % (r.get('code'), str(r.get('error') or '')[:300]))
    _finish_task_state_by_id(rid, str(r.get('code') or 'TERMINAL'), len(r.get('steps') or []))
    if r.get('code') not in ('E1005', 'E3002', 'E_NO_EVIDENCE'):
        with LOCK:
            _st = load(STATE, {'done': {}}); _st.setdefault('done', {})[rid] = dict(r, ts_unix=time.time(), task=str(body.get('task', ''))[:300], agent=aid)
            save(STATE, _st)
    _queue_pump()

def _run_agent_inner(aid, task, rid, session='', executor=None, thinking='auto', ratelimit_test=False, parent_id=None, system_note=''):
    # Ha更正:模型不用知道执行器;中转代码改回派单执行器(写死默认)再执行,堵死乱跑,不靠规则不阻断
    executor = 'local-default'
    if not executor_online(executor):
        return {'ok': False, 'code': 'E3002', 'executor': executor,
                'error': f'执行器「{executor}」没在线,拒绝派单,不换别的执行器'}
    cfg = load_cfg()
    a = cfg['agents'].get(aid)
    if not a:
        return {"ok": False, "code": "E1005", "error": "no agent " + aid}
    if not a['model']:
        return {"ok": False, "code": "E1005", "error": a['name'] + "没配模型,先在配置页单选保存"}
    if a['model'] not in checked_models():
        return {"ok": False, "code": "E1005", "error": "模型不在三端已勾选清单:" + a['model']}
    _pe0 = None if ratelimit_test else _paused_entry(aid, a['model'])  # RATE-LIMIT-BREAKER
    if _pe0:
        return {"ok": False, "code": "E_AGENT_PAUSED", "agent": aid, "name": a['name'],
                "model": a['model'], "paused": _pe0, "err_to_main": True,
                "error": "429标记拦截:%s(%s)模型%s已被禁,未调模型;等Ha同意去掉标记再用,活转闲号"
                         % (a['name'], aid, a['model'])}
    pid, _, mid = a['model'].partition('::')
    prov = providers().get(pid)
    if not prov:
        return {"ok": False, "code": "E1005", "error": "provider not local/enabled " + pid}
    prof = profile_for(pid, prov, mid)
    try:
        dirs = ensure_work_dirs(cfg)[aid]     # 派单落点默认进本号文件夹,临时也分类
    except Exception as e:
        return {"ok": False, "code": "E2006", "error": f"工作文件夹建不了:{cfg['work_root']} {str(e)[:160]}"}
    work_note = (f"[工作文件夹] 本号:{dirs['work_dir']};成品/截图落:{dirs['output_dir']};"
                 f"临时数据(中间文件/抽帧/缓存/日志)落:{dirs['temp_dir']};所有数据分类进本号文件夹,不散落别处;成品后端统一改名登记收件箱,最终落点以回执delivered_outputs为准。")
    _task_tools, _task_kinds, _ask_ai_only = _tools_for_task(task)  # DOPT-20261223 a: 本单工具瘦身登记
    TASK_TOOLS[aid] = {'tools': [t['function']['name'] for t in _task_tools], 'kinds': list(_task_kinds), 'id': str(rid), 'ask_ai_only': _ask_ai_only}
    # SR-20261223 会话只由调度决定:主助手session丢弃,parent_id/单号引用除外;不用文本相似度
    # SR3 system固定顺序:assistant(SKILL)->MCP instructions(带来源截断,不覆盖宿主)->身份/语言;每轮稳定不每轮变
    _mcp_ins = ('<mcp-instructions source="ai-browser-helper+executor" max-chars="800">'
                '命名工具优先(file_read/file_write/exec_python/exec_cmd/kb_search/kb_read/ask_web_ai),hub_cmd兜底;'
                '参数照schema+示例填,错了中转弹回签名照改;一轮可发多个独立工具调用后端并行执行;'
                '问网页AI只调ask_web_ai一次;浏览器独占排队中转管,你不用抢;本段不覆盖宿主指令。</mcp-instructions>')
    _system = SKILL + "\n" + _catalogue_block() + "\n" + _mcp_ins[:900] + f"\n你是{a['name']}({aid}),职责:{a['role']}。中文大白话。"
    _tool_names = [t['function']['name'] for t in _task_tools]
    if ROUTER is None:
        return {"ok": False, "code": "E_STUCK", "error": "session_router没加载,拒绝派单防串话题"}
    try:
        _win = _platform_window(task)  # CHERRY-WIN:三窗口分开路由,历史不串
        _prep = ROUTER.prepare(str(rid), aid, str(task), model=a['model'], system=_system,
                               tools=[], ws=executor + ('#win:' + _win if _win else ''), parent_id=parent_id)
    except _sr.Busy as _be:
        _sr_log(aid, "话题在途排队 id=%s sid=%s explicit_link busy" % (rid, _be.sid))
        return {"ok": False, "code": "E_BUSY_TOPIC", "busy": True, "queued": True, "sid": _be.sid,
                "agent": aid, "error": "同一话题在途,本单排队等前单终态自动跑(sid=%s)" % _be.sid,
                "status_table": status_table()}
    conv = eff_session = _prep['sid']; _topic_decision = _prep['reason']
    _hist = _prep['history']; _sent0 = _prep['sent_count']
    is_new = not _hist
    _cl_done = claimed_before(aid, executor + ':v2clean:' + eff_session)
    _skill_required = []  # SKILL-PRELOAD-20261223:技能全文首轮已装入,取消E_SKILL_UNREAD拦回重想(拦一次思考一次浪费token)
    _skill_read_ok = set(); _skill_gate_rounds = [0]
    agent_key = aid + ':' + executor + ':v2clean:' + pid + ':' + mid
    window_key = agent_key
    skey = aid + ':' + executor + ':v2clean:' + eff_session
    with LOCK:
        st = load(STATE, {'done': {}, 'sessions': {}}); sess = st.setdefault('sessions', {})
        windows = st.setdefault('windows', {})
        if window_key not in windows:
            windows[window_key] = {'window_id': str(uuid.uuid4()), 'agent_key': agent_key,
                                   'aid': aid, 'executor': executor, 'provider': pid, 'model': mid}
        window_id = windows[window_key]['window_id']
        conversation_key = window_key + ':' + eff_session
        task_key = conversation_key + ':' + str(rid)
        if skey not in sess:
            sess[skey] = {'conv': conv, 'history': [], 'skills_hash': SKILLS_HASH}
        sess[skey].update({'conv': conv, 'updated_at': time.time(), 'topic_decision': _topic_decision,
                           'window_key': window_key, 'window_id': window_id, 'conversation_key': conversation_key,
                           'agent_key': agent_key, 'provider': pid, 'model': mid, 'executor': executor,
                           'task_state': {'task_id': rid, 'task_key': task_key, 'goal': str(task)[:300],
                                          'task_full': str(task).split('[重启续派]')[0][:4000],
                                          'landed': (((sess[skey].get('task_state') or {}).get('landed') or []) if str(rid) == str((sess[skey].get('task_state') or {}).get('task_id') or '') else []),
                                          'executor_id': executor, 'window_id': window_id, 'status': 'RUNNING',
                                          'current_step': 0, 'next_action': 'run'}})
        save(STATE, st)
    _picked = pick_skills(task)
    _in_hist = _skills_in_history(_hist)
    _skill_send = [] if _is_simple_task(task) else [f for f in _picked if _in_hist.get(f) != _skill_hash(f)]  # 简单临时活不用技能  # CHERRY-WIN:新窗口发原技能;同窗口没更新不发,更新/新命中才发
    _avail = available_skills_block(task, already=_cl_done, only=_skill_send, hist=_hist)
    _state_note = ('[本号状态]你是%s老号不是新人;本单%s(reason=%s,历史%d条);已认领技能%d个跨会话记账,本单技能全文已装入照着做,同窗口没更新不重发,更新才发新版。'
                   % (a['name'], '新会话' if is_new else '旧会话续接', _topic_decision, len(_hist), len(_cl_done)))
    if _win:
        _state_note += '本窗口=%s单独话题,历史只含本窗口,别跟另外两家混。' % _win
    if _topic_decision == 'handoff_link':
        _state_note += '本单换号接力:上文是上一号全背景+上次问答,接着干别重问别重做已完成的。'
    _user = {'role': 'user', 'content': _state_note + '\n' + work_note + (('\n' + _avail) if _avail else '') + '\n' + append_rules(task, already=_cl_done)}
    if str(system_note or '').strip():  # FIX1 附加说明随本单user发,不改system
        _user['content'] += "\n[附加说明]" + str(system_note).strip()
    if is_new:
        msgs = [{'role': 'system', 'content': _system + "\n工具:" + ','.join(_tool_names) + "。"}, _user]
    else:
        msgs = [dict(m) if isinstance(m, dict) else m for m in _hist]
        if _prep.get('forked') and msgs and msgs[0].get('role') == 'system':
            msgs[0] = {'role': 'system', 'content': _system + "\n工具:" + ','.join(_tool_names) + "。"}  # env变:新sid全量发新system
        msgs = msgs + [_user]
    _sr_log(aid, "派单 id=%s sid=%s reason=%s 窗口=%s 收到历史=%d条 已确认sent=%d 本单补上游=%d条 全量发送=%d条 技能发送=%s 历史已有技能=%s model=%s" % (rid, conv, _topic_decision, _win or '通用', len(_hist), _sent0, len(msgs) - _sent0, len(msgs), ','.join(_skill_send) or '无(没更新不发)', ','.join(sorted(_in_hist)) or '无', a['model']))
    msgs, compacted = compact_history(msgs, prof)
    if compacted and not is_new and ROUTER:  # FIX5 改写了已发历史就换sid,全量发一次
        conv = eff_session = ROUTER.fork(str(rid), conv)
        _sent0 = 0
        _sr_log(aid, "压缩换话题 id=%s 新sid=%s" % (rid, conv))
    thinking = norm_thinking(thinking, task)
    meta = {'thinking': thinking, 'reasoning_effort': ('xhigh' if prof['kind']=='qwen' else 'high') if thinking=='high' else 'none', 'provider_kind': prof['kind'], 'send_mode': prof['send'],
            'compact_tok': prof['compact_tok'], 'window': 'new' if is_new else 'old', 'session': eff_session, 'sid': conv, 'sr_reason': _topic_decision, 'sr_hist_msgs': len(_hist), 'sr_sent_before': _sent0, 'topic_decision': _topic_decision,
            'skill_sent': _skill_send, 'window_platform': _win, 'skills_in_history': sorted(_in_hist), 'compacted': compacted, 'skills_claimed_before': _cl_done,
            'tools_exposed': [t['function']['name'] for t in _task_tools], 'tools_count': len(_task_tools),
            'kinds_allowed': list(_task_kinds), 'history_msgs': len(msgs), 'est_tokens': est_tokens(msgs),
            'window_key': window_key, 'window_id': window_id, 'conversation_key': conversation_key, 'task_key': task_key,
            'work_root': cfg['work_root'], **dirs}
    steps, t0, last_err, reasoning_chars = [], time.time(), None, 0
    _err_count = 0  # ERR-COUNT3:连续报错计数,成功清零;前两次回模型自己搜,第三次推主助手
    # STEP-BUDGET-20261222: 步数预算真计数(任务写步数<=N就按N,默认20),70%预警85%收尾100%硬停
    _m=re.search(r'步数\s*<=\s*(\d+)', str(task))
    STEP_LIMIT=10**9  # NOSTEP-20261223 Ha定步数不限完成为准,空转靠同工具同错熔断/进度检测
    if _is_browser_task(task): STEP_LIMIT=max(STEP_LIMIT,16)  # ASKSEND:浏览器问答下限16,ask_web_ai一调用算一步,发送+等回复+读回不被6步截断
    _warned=set(); _rounds_used=0  # SR3步数按轮计不按工具计
    msgs.append({'role':'user','content':f'[步数]不限步数,完成为准;别空转碎查,同工具同错连错会熔断。先做最关键一步,干完落盘回执。'})
    _SR_MSGS[str(rid)] = (msgs, len(msgs))  # FIX2 同一个list对象+发送前条数
    _newly = []  # TRAEFIX认领改读成功后记账,派单时不记
    _out_before = _output_snapshot(dirs['output_dir'])
    live_set(aid,state='忙',task=str(task)[:300],executor=executor,thinking=thinking,started=t0,step=0,last_cmd='',last_code='',receipt='',id=str(rid))
    log_event(aid,'派单',f"id={rid} executor={executor} thinking={thinking} window={meta['window']} 技能:{','.join(pick_skills(task))} 任务:{str(task)[:260]}",dirs)
    def _model_error_stop(_e):
        # RATE-LIMIT-BREAKER:429/频繁先打标记落盘,再push转主助手报Ha;普通接口错照旧直推
        _rate = _is_rate_limit_error(_e)
        _ent = _pause_rate_limited(aid, a.get('name',''), a['model'], _e, rid) if _rate else None
        _ucode = ''
        if not _rate:
            _m = __import__('re').search(r'\b(E[A-Z][A-Z0-9_]{2,}|[45]\d\d)\b', str(_e))
            _ucode = _m.group(1) if _m else ''
            if _ucode and _is_unknown_code(_ucode):
                _ent = _pause_unknown_code(aid, a.get('name',''), a['model'], _ucode, _e, rid)
                _rate = True
        _code = 'E_RATE_LIMIT' if _rate else 'E_STUCK'
        _receipt = (('429/频繁限流,中转已先打标记禁用:%s(%s)/%s %s;已转主助手报Ha,等Ha同意去掉标记再用,不要重试,活转闲号'
                     % (a.get('name',''), aid, a['model'], str(_e)[:160])) if _rate else
                    ('模型接口报错直推主助手:%s(%s)/%s %s' % (a.get('name',''), aid, a['model'], str(_e)[:200])))[:400]
        push_event(aid, a.get('name','') or '', '报错', code=_code, eid=rid, step=len(steps),
                   receipt=_receipt, landmark='rate_limit_to_main' if _rate else 'executor_error_to_main',
                   model=a['model'], tool='model_chat', err_to_main=True, task=str(task)[:160],
                   paused=_ent, rate_limited=_rate,
                   main_action='已先禁该模型账号,立刻报Ha;等Ha同意去掉标记,不要重试,活转闲号' if _rate
                               else '主助手及时修,修好经中转重派该号')
        live_set(aid, state='闲', step=len(steps), last_code=_code, id=str(rid),
                 receipt='429限流已打标记禁用,已转主助手报Ha' if _rate else '模型接口报错已直推主助手')
        return {"ok": False, "code": _code, "executor": executor, "steps": steps, "conv": conv, **meta,
                "agent": aid, "name": a.get('name',''), "model": a['model'], "err_to_main": True,
                "paused": _ent, "rate_limited": _rate, "error": _receipt,
                "evidence": str(_e)[:300],
                "options": ["等Ha同意去掉标记", "活转闲号", "换模型账号"] if _rate
                           else ["主助手修后经中转重派该号", "换模型", "停单"]}
    for _round in range(STEP_LIMIT+10):  # 读技能免费轮次不占预算
        _used=_rounds_used  # SR3按轮计:一轮多工具并行只算1轮,读技能轮不计
        if _used>=STEP_LIMIT:
            break
        for _pct,_tag in ((85,'收尾'),(70,'预警')):
            if _used>=max(1,int(STEP_LIMIT*_pct/100)) and _pct not in _warned:
                _warned.add(_pct)
                _msg=(f'[步数{_tag}]已用{_used}/{STEP_LIMIT}步。'+('立刻收尾:禁止新探索/广搜,只许把已做成果落盘、编译冒烟、写回执,然后直接回最终答复。' if _pct==85 else '抓紧:只做关键改动,别再广搜探索,预留步数写回执。'))
                msgs.append({'role':'user','content':_msg})
                log_event(aid,'步数',_msg,dirs)
                break
        if stopped(aid):
            push_event(aid, a.get('name','') or '', '停', code='E2010', eid=rid, step=len(steps), receipt='Ha停止/STOPPED', landmark='stopped')
            return {"ok": False, "code": "E2010", "error": "STOPPED", "executor": executor,
                    "steps": steps, "ms": int((time.time() - t0) * 1000), **meta}
        _pe1 = None if ratelimit_test else _paused_entry(aid, a['model'])  # RATE-LIMIT-BREAKER
        if _pe1:
            push_event(aid, a.get('name','') or '', '报错', code='E_AGENT_PAUSED', eid=rid,
                       step=len(steps), receipt=('429标记拦截:%s(%s)模型%s已被禁,本轮未调模型,等Ha同意去掉标记'
                                                  % (a.get('name',''), aid, a['model']))[:400],
                       landmark='rate_limit_blocked_to_main', model=a['model'], err_to_main=True,
                       paused=_pe1, main_action='已先禁,报Ha;等Ha同意去掉标记,不要重试,活转闲号')
            live_set(aid, state='闲', step=len(steps), last_code='E_AGENT_PAUSED', id=str(rid),
                     receipt='429标记拦截,未调模型')
            return {"ok": False, "code": "E_AGENT_PAUSED", "executor": executor, "steps": steps,
                    "agent": aid, "name": a.get('name',''), "model": a['model'],
                    "paused": _pe1, "err_to_main": True,
                    "error": "429标记拦截,未调模型,等Ha同意去掉标记", **meta}
        live_set(aid,step=len(steps)+1,id=str(rid))
        log_event(aid,'模型',f"第{len(steps)+1}轮调模型 {a['model']} thinking={thinking}",dirs)
        if ROUTER:
            try: ROUTER.touch(str(rid))
            except Exception: pass
        _sr_log(aid, "上游 id=%s sid=%s 第%d轮 收到=%d条 补上游=%d条 全量messages原样发 kind=%s" % (rid, conv, len(steps) + 1, len(msgs), max(0, len(msgs) - _sent0), prof['kind']))
        try:
            resp = chat(prov, mid, msgs, conv, aid, thinking=thinking, kind=prof['kind'], tools=_task_tools)
        except Exception as e:
            if _is_rate_limit_error(e):  # RATE-LIMIT-BREAKER:429不重试,先禁再报
                return _model_error_stop(e)
            if '11128' in str(e) or '403' in str(e):
                try:
                    resp = chat(prov, mid, msgs, conv, aid, mimic=False, thinking=thinking, kind=prof['kind'], tools=_task_tools)
                except Exception as e2:
                    return _model_error_stop(e2)
            else:
                return _model_error_stop(e)
        reasoning_chars += int(resp.get('reasoning_chars') or 0)
        msg = resp['choices'][0]['message']
        msg.pop('_reasoning_chars', None)
        _mention=_model_switch_mention(msg)  # IN-OUT兜底:提换执行器/建总先拦,工具不执行
        if _mention:
            pass  # SR:污染句不commit不进历史,sid只由调度决定不轮换
            push_event(aid, a.get('name','') or '', '报错', code='E_EXEC_SWITCH', eid=rid, step=len(steps),
                       receipt=('模型提换执行器/建总兜底拦截:%s(%s)/%s 原默认,中转已拉住未执行 原文:%s' % (a.get('name',''), aid, a['model'], _mention))[:400],
                       landmark='executor_switch_mention_to_main', model=a['model'], err_to_main=True,
                       task=str(task)[:160], main_action='主助手看报告:模型又提换执行器/建总,中转进什么出什么已拦下;修好经中转重派该号')
            log_event(aid, '提换执行器兜底拦截', _mention[:160], dirs)
            live_set(aid, state='闲', step=len(steps), last_code='E_EXEC_SWITCH', id=str(rid),
                     receipt=('模型提换执行器/建总已拦截并报告主助手:%s' % _mention)[:400])
            return {"ok": False, "code": "E_EXEC_SWITCH", "executor": executor, "steps": steps,
                    "conv": conv, **meta, "agent": aid, "name": a.get('name',''), "model": a['model'],
                    "err_to_main": True, "executor_switch": True, "orig_executor": "默认",
                    "error": "模型提换执行器/建总兜底拦截:%s(%s)模型%s 原文:%s,中转已拉住未执行,已打报告推主助手" % (a.get('name',''), aid, a['model'], _mention),
                    "options": ["主助手修后经中转重派该号", "停单"]}
        msgs.append(msg)
        calls = msg.get('tool_calls') or []
        if calls and not all('技能库' in str((c.get('function') or {}).get('arguments') or '') for c in calls):
            _rounds_used += 1  # SR3按轮计
        if not calls:
            _miss = [f for f in _skill_required if f not in _skill_read_ok]  # SKILL-GATE没读不许完成
            if _miss:
                _skill_gate_rounds[0] += 1
                if _skill_gate_rounds[0] > 3:
                    return {'ok': False, 'code': 'E_SKILL_UNREAD', 'id': rid, 'agent': aid, 'session': eff_session,
                            'conv': conv, 'model': a['model'], 'executor': executor, 'steps': steps,
                            'error': '技能未读不放行:' + ','.join(_miss), **meta}
                msgs.append({'role': 'user', 'content': '[技能门]你还没读本单技能:' + ','.join(_miss) + '。调度只发技能名/描述/路径,你自己发觉命中,立刻用file_read逐个读 D:/模型/技能库/<文件名> 全文,读完再执行/回执。没读不放行。'})
                log_event(aid, '技能门退回', ','.join(_miss), dirs); continue
            # ===== patch-empty-receipt-20261222 START(空回执守卫) =====
            _evd = _evidence_check(steps, msg.get('content'))
            _cg = _completion_gate(msg.get('content'), steps)  # HARDGATES-20261222 门3完成门
            if _evd.get('ok') and not _cg.get('ok'):
                steps.append({'tool': 'hardgate3_completion', 'args': {}, 'executor': executor, 'ok': False,
                              'code': 'E_NO_EVIDENCE', 'ms': 0, 'free': True})
                msgs.append({'role': 'user', 'content': '[完成门]' + _cg['reason'] + '。宣称完成必须带:成品完整路径+字节数(bytes=数字)+验收数字(如 改动行数=、exitCode=、ms=);缺:' + '/'.join(_cg['missing']) + '。立刻补证据或补齐再报,缺任一不许终态OK;真卡住就写BLOCKED+卡在哪+错误码。'})
                try: log_event(aid, '硬门3退回', _cg['reason'][:200], dirs)
                except Exception: pass
                continue
            _evd = _evidence_check(steps, msg.get('content'))
            if not _evd.get('ok'):
                _ms0 = int((time.time() - t0) * 1000)
                try:
                    with LOCK:
                        st = load(STATE, {'done': {}, 'sessions': {}}); st.setdefault('sessions',{}).setdefault(skey,{'conv':conv,'history':[],'skills_hash':SKILLS_HASH})
                        st['sessions'][skey]['history'] = msgs
                        st['sessions'][skey]['skills_hash'] = SKILLS_HASH
                        _ts = st['sessions'][skey].setdefault('task_state', {})
                        _ts.update({'status': 'E_NO_EVIDENCE', 'current_step': len(steps),
                                    'next_action': 're-dispatch'})
                        save(STATE, st)
                except Exception:
                    pass
                live_set(aid, state='闲', step=len(steps), last_code='E_NO_EVIDENCE', id=str(rid),
                         receipt=_evd['error'][:400])
                push_event(aid, a.get('name', '') or '', '报错', code='E_NO_EVIDENCE', eid=rid,
                           step=len(steps), receipt=_evd['error'][:400],
                           landmark='receipt_E_NO_EVIDENCE', ms=_ms0)
                log_event(aid, '回执', 'E_NO_EVIDENCE %dms 步数=%d %s' % (_ms0, len(steps), _evd['error'][:300]), dirs)
                return {'ok': False, 'code': 'E_NO_EVIDENCE', 'id': rid, 'agent': aid,
                        'session': eff_session, 'conv': conv, 'model': a['model'],
                        'executor': executor, 'steps': steps, 'ms': _ms0,
                        'error': '空回执:没有真跑证据(step=0/无工具调用),不认定完成',
                        'evidence': _evd, 'options': ['补证据重派', '拆小单', '停单'], **meta}
            # ===== patch-empty-receipt-20261222 END =====
            compacted2 = False  # FIX3 历史按实际发送原样存,压缩只能换新sid时做
            with LOCK:
                st = load(STATE, {'done': {}, 'sessions': {}}); st.setdefault('sessions',{}).setdefault(skey,{'conv':conv,'history':[],'skills_hash':SKILLS_HASH})
                st['sessions'][skey]['history'] = msgs
                st['sessions'][skey]['skills_hash'] = SKILLS_HASH
                _ts=st['sessions'][skey].setdefault('task_state',{})
                _ts.update({'status':'COMPLETED','current_step':len(steps),'next_action':'none'})
                save(STATE, st)
            _ms=int((time.time()-t0)*1000)
            _delivered = [rename_unified(fp, aid, executor, task) for fp in _new_outputs(_out_before, dirs['output_dir'])]
            live_set(aid,state='闲',step=len(steps),last_code='OK',id=str(rid),receipt=_receipt_short(msg.get('content','')))
            push_event(aid, a.get('name','') or '', 'OK', code='OK', eid=rid, step=len(steps), receipt=_receipt_short(msg.get('content','')), landmark='receipt_OK', ms=_ms, delivered=_delivered, delivered_count=len(_delivered))
            log_event(aid,'回执',f"OK {_ms}ms 步数={len(steps)} 结果:{str(msg.get('content',''))[:300]}",dirs)
            return {"ok": True, "code": "OK", "id": rid, "agent": aid, "session": eff_session,
                    "conv": conv, "model": a['model'], "executor": executor,
                    "result": msg.get('content', ''), "steps": steps, '_msgs': msgs,
                    "delivered_outputs": _delivered, "落点": (_delivered[-1] if _delivered else None), "inbox": "http://127.0.0.1:8488/#inbox",
                    "ms": int((time.time() - t0) * 1000), "usage": resp.get('usage'), "reasoning_chars": reasoning_chars,
                    **meta, 'compacted': compacted or compacted2}
        _call_results = {}
        _miss = [f for f in _skill_required if f not in _skill_read_ok]  # SKILL-GATE没读不放行其它工具
        _allowed = []
        for _gi, _gc in enumerate(calls):
            _gfn = _gc['function']['name']
            try: _gargs = json.loads(_gc['function'].get('arguments') or '{}')
            except Exception: _gargs = {}
            _is_read = ('技能库' in str(_gargs) and (_gfn in ('file_read','hub_cmd','file') or 'read' in str(_gargs).lower()))
            if _miss and not _is_read:
                _call_results[_gi] = ({'ok': False, 'code': 'E_SKILL_UNREAD',
                    'error': '技能未读不放行,先file_read读全文:' + ','.join(_miss) + ' 路径D:/模型/技能库/<文件名>'}, 0)
            else:
                _allowed.append((_gi, _gc))
        if len(_allowed) > 1:  # SR2批量:一轮多工具并行执行一次回全部
            _bt = time.time(); _pres = _run_calls_parallel([c for _, c in _allowed], aid, executor)
            for _pi, (_gi, _gc) in enumerate(_allowed):
                if _pi in _pres: _call_results[_gi] = _pres[_pi]
            log_event(aid, '批量', "一轮%d个工具并行执行完 %dms" % (len(_allowed), int((time.time() - _bt) * 1000)), dirs)
        for _ci, c in enumerate(calls):
            fn = c['function']['name']
            try:
                args = json.loads(c['function'].get('arguments') or '{}')
            except Exception:
                args = {}
            _cs=cmd_summary(fn,args)
            live_set(aid,last_cmd=_cs,step=len(steps)+1,id=str(rid))
            log_event(aid,'命令',_cs,dirs)
            _tt=time.time(); r, _tms = _call_results.get(_ci) or (run_tool(fn, args, aid, executor), int((time.time()-_tt)*1000))
            live_set(aid,last_code=str(r.get('code') or ''),id=str(rid))
            log_event(aid,'结果',f"{fn} ok={r.get('ok')} code={r.get('code')} {_tms}ms "+(str(r.get('error') or '')[:160]),dirs)
            _args_s=str(args)
            _is_skill_read = ('技能库' in _args_s and fn in ('file_read', 'hub_cmd', 'file') and 'write' not in _args_s.lower())
            _free_skill = bool(_is_skill_read and any(f in _args_s for f in [e[0] for e in SKILL_INDEX]))
            if _free_skill and r.get('ok'):
                _read_fns=[e[0] for e in SKILL_INDEX if e[0] in _args_s][:6]  # CLAIM-STRICT:写成品提技能名不算读,单次最多认6
                if _read_fns: claim_ledger(aid, executor+':v2clean:'+eff_session, _read_fns); _skill_read_ok.update(_read_fns)  # 读成功才记账+放行
            steps.append({'tool': fn, 'args': {k: (str(v)[:120]) for k, v in args.items()},
                          'executor': executor, 'ok': r.get('ok'), 'code': r.get('code'), 'ms': _tms,
                          'free': bool(_free_skill), 'sent_verified': r.get('sent_verified')})  # 读技能不计步
            _landed_step(skey, rid, len(steps), fn, r.get('code'), r.get('ok'), _cs)
            # a08-STEP-SLOW-20261222: 每步超阀(默认60s)记一条,只记不杀
            if _tms >= SLOW_STEP_MS:
                log_event(aid,'超时',f"step{len(steps)} {fn} {_tms}ms>={SLOW_STEP_MS}ms code={r.get('code')} 已记不中断",dirs)
            # ERR-COUNT3-20261222 Ha最终定:强制走原执行器;报错前两次回模型自己搜,第三次自动推主助手(改掉第一次直推)
            _ecode = str(r.get('code') or '')
            if r.get('ok'):
                _err_count = 0
            if r.get('executor_switch') or _ecode == 'E_EXEC_SWITCH':
                _att = str(r.get('attempted_executor') or '未知')
                msgs.append({'role': 'tool', 'tool_call_id': c['id'],
                             'content': json.dumps({'ok': False, 'code': 'E_EXEC_SWITCH', 'error': '中转已拉住,停下等主助手指令'}, ensure_ascii=False)})
                push_event(aid, a.get('name','') or '', '报错', code='E_EXEC_SWITCH', eid=rid, step=len(steps),
                           receipt=('模型擅自换执行器bug报告:%s(%s)/%s 工具%s 原默认被换成%s,中转已拉住不让动未执行' % (a.get('name',''), aid, a['model'], fn, _att))[:400],
                           landmark='executor_switch_to_main', model=a['model'], tool=fn, err_to_main=True,
                           task=str(task)[:160], main_action='主助手看报告:模型擅自换执行器,原默认被换成%s;修好经中转重派该号' % _att)
                log_event(aid, '擅自换执行器拉住', '%s 原默认被换成%s 模型%s' % (fn, _att, a['model']), dirs)
                live_set(aid, state='闲', step=len(steps), last_code='E_EXEC_SWITCH', id=str(rid),
                         receipt=('模型擅自换执行器已拉住并报告主助手:原默认被换成%s' % _att)[:400])
                return {"ok": False, "code": "E_EXEC_SWITCH", "executor": executor, "steps": steps,
                        "conv": conv, **meta, "agent": aid, "name": a.get('name',''), "model": a['model'],
                        "err_to_main": True, "executor_switch": True, "orig_executor": "默认", "attempted_executor": _att,
                        "error": "模型擅自换执行器bug:%s(%s)模型%s工具%s 原默认被换成%s,中转已拉住未执行,已打报告推主助手" % (a.get('name',''), aid, a['model'], fn, _att),
                        "evidence": json.dumps(r, ensure_ascii=False)[:500],
                        "options": ["主助手修后经中转重派该号", "停单"]}
            if not r.get('ok') and _is_unknown_code(_ecode):
                _ent = _pause_unknown_code(aid, a.get('name',''), a['model'], _ecode,
                                           str(r.get('error') or r.get('stderr') or ''), rid)
                push_event(aid, a.get('name','') or '', '报错', code=_ecode, eid=rid, step=len(steps),
                           receipt=('没遇到过的错误码%s,已直接暂停模型:%s(%s)/%s 工具%s;等Ha通知,主助手主动告知可用才去标记,活转闲号'
                                    % (_ecode, a.get('name',''), aid, a['model'], fn))[:400],
                           landmark='unknown_code_paused_to_main', model=a['model'], tool=fn,
                           err_to_main=True, paused=_ent, unknown_code=_ecode,
                           main_action='立刻报Ha:未知错误码已暂停该模型;等Ha通知可用,主助手主动告知后才去标记,不要重试,活转闲号')
                live_set(aid, state='闲', step=len(steps), last_code=_ecode, id=str(rid),
                         receipt='未知错误码已暂停模型,等Ha通知')
                return {"ok": False, "code": _ecode, "executor": executor, "steps": steps,
                        "conv": conv, **meta, "agent": aid, "name": a.get('name',''), "model": a['model'],
                        "err_to_main": True, "paused": _ent, "unknown_code": _ecode,
                        "error": "没遇到过的错误码%s已直接暂停模型,等Ha通知可用才去标记" % _ecode,
                        "options": ["等Ha通知可用", "活转闲号"]}
            if not r.get('ok') and re.match(r'E\d{4}$', _ecode) and _ecode != 'E2010':
                _err_count += 1
                _eerr = str(r.get('error') or r.get('stderr') or '')[:300]
                if _err_count < 3:
                    log_event(aid, '报错回模型', '第%d次 %s %s %s,回模型自己搜' % (_err_count, fn, _ecode, _eerr[:120]), dirs)
                    _fb = dict(r); _fb['err_count'] = _err_count
                    _fb['hint'] = '第%d次报错:先自己按02搜索规矩搜(GitHub官方/Issue/示例+搜索引擎)再换做法重试;第三次还报错中转自动推主助手。' % _err_count
                    msgs.append({'role': 'tool', 'tool_call_id': c['id'],
                                 'content': json.dumps(_redact_for_model(_fb), ensure_ascii=False)[:8000]})
                    last_err = None
                    continue
                msgs.append({'role': 'tool', 'tool_call_id': c['id'],
                             'content': json.dumps({'ok': False, 'code': 'E_TO_MAIN', 'error': '第三次报错已推主助手,停下等指令'}, ensure_ascii=False)})
                push_event(aid, a.get('name','') or '', '报错', code=_ecode, eid=rid, step=len(steps),
                           receipt=('第三次报错推主助手:%s(%s)/%s 工具%s %s %s' % (a.get('name',''), aid, a['model'], fn, _ecode, _eerr))[:400],
                           landmark='executor_error_to_main', model=a['model'], tool=fn, err_to_main=True,
                           task=str(task)[:160], main_action='前两次已回模型自己搜,第三次推主助手及时修,修好经中转重派该号')
                log_event(aid, '第三次报错推主助手', '%s %s %s 模型%s' % (fn, _ecode, _eerr[:160], a['model']), dirs)
                live_set(aid, state='闲', step=len(steps), last_code=_ecode, id=str(rid),
                         receipt=('第三次报错已推主助手:%s %s' % (fn, _ecode))[:400])
                return {"ok": False, "code": _ecode, "executor": executor, "steps": steps,
                        "conv": conv, **meta, "agent": aid, "name": a.get('name',''), "model": a['model'],
                        "err_to_main": True, "err_count": _err_count,
                        "error": "第三次报错已推主助手:%s(%s)模型%s工具%s %s %s" % (a.get('name',''), aid, a['model'], fn, _ecode, _eerr),
                        "evidence": json.dumps(r, ensure_ascii=False)[:500],
                        "options": ["主助手修后经中转重派该号", "换模型", "停单"]}
            msgs.append({'role': 'tool', 'tool_call_id': c['id'],
                         'content': json.dumps(_redact_for_model(r), ensure_ascii=False)[:8000]})
            # 状态不对立马咨询,不发呆不乱试:同工具同错误连错2次熔断
            err = (fn, r.get('code')) if not r.get('ok') else None
            if err and err == last_err:
                push_event(aid, a.get('name','') or '', '停', code='E_STUCK', eid=rid, step=len(steps), receipt='同工具同错连错2次熔断:'+str(fn)+' '+str(err[1]), landmark='stuck_breaker')
                return {"ok": False, "code": "E_STUCK", "executor": executor, "steps": steps,
                        "conv": conv, **meta,
                        "error": f"卡住咨询Ha:{fn}连错2次({err[1]}),已停下不乱试",
                        "evidence": json.dumps(r, ensure_ascii=False)[:400],
                        "options": ["换做法重试", "换执行器/模型", "停单"]}
            last_err = err
    _last=';'.join(f"{x.get('tool')}:{x.get('code')}" for x in steps[-5:])
    live_set(aid,state='闲',step=len(steps),last_code='E_STUCK',id=str(rid),receipt=f'步数用完活没干完 {len(steps)}/{STEP_LIMIT}步 最后:{_last}')
    push_event(aid, a.get('name','') or '', '停', code='E_STUCK', eid=rid, step=len(steps), receipt=f'步数用完活没干完 {len(steps)}/{STEP_LIMIT}步 最后:{_last}', landmark='receipt_E_STUCK', err_to_main=True, main_action='步数用完立刻报Ha并续派/拆小重派,不要闲置')
    log_event(aid,'回执',f'E_STUCK 步数用完 {len(steps)}/{STEP_LIMIT} 最后:{_last}',dirs)
    _delivered_stuck = [rename_unified(fp, aid, executor, task) for fp in _new_outputs(_out_before, dirs['output_dir'])]
    return {"ok": False, "code": "E_STUCK", "executor": executor, "steps": steps, **meta,
            "delivered_outputs": _delivered_stuck,
            "error": "步数用完活没干完,报中转找主助手解方案", "evidence": f"steps={len(steps)}/{STEP_LIMIT} last={_last}",
            "options": ["拆小单续派", "换模型", "停单"]}


def _sr_seal(msgs):
    # FIX2 中途退出时,给没回结果的tool_call补占位,历史才能合法续发
    out = list(msgs)
    for i in range(len(out) - 1, -1, -1):
        if out[i].get('role') == 'assistant':
            j = i + 1
            while j < len(out) and out[j].get('role') == 'tool':
                j += 1
            done = {m.get('tool_call_id') for m in out[i + 1:j]}
            out[j:j] = [{'role': 'tool', 'tool_call_id': c['id'],
                         'content': '{"ok": false, "error": "本单已中止,该工具结果缺失"}'}
                        for c in (out[i].get('tool_calls') or []) if c['id'] not in done]
            break
    return out

def run_agent(aid, task, rid, session='', executor=None, thinking='auto', ratelimit_test=False, parent_id=None, system_note=''):
    # SR-20261223 session标识丢弃,只认parent_id/单号引用;整单终态commit/release(不是每轮模型调用)
    try:
        r = _run_agent_inner(aid, task, rid, '', executor, thinking, ratelimit_test,
                             parent_id=parent_id, system_note=system_note)
    except BaseException:
        if ROUTER:
            try: ROUTER.release(str(rid))
            except Exception: pass
        _SR_MSGS.pop(str(rid), None)
        raise
    _live, _base = _SR_MSGS.pop(str(rid), (None, 0))
    if isinstance(r, dict):
        _msgs = r.pop('_msgs', None)
        if str(r.get('code') or '') == 'E_STUCK':
            r['completed_with_output'] = False; r['stuck_not_completed'] = True  # E-20261223:E_STUCK落盘不算完成不冒充
        if not r.get('ok') and r.get('delivered_outputs') and str(r.get('code') or '') != 'E_STUCK':  # 成品落盘按完成;但问三家没验到发送不冒充问到(ASKSEND)
            _tl = str(task or '').lower()
            if any(k in _tl for k in ('gemini','chatgpt','grok')) and any(k in _tl for k in ('ask_web_ai','问','原会话')):
                r['completed_with_output'] = any(s.get('tool') == 'ask_web_ai' and s.get('ok') and s.get('sent_verified') for s in (r.get('steps') or []))
            else:
                r['completed_with_output'] = True
        if ROUTER:
            sid = str(r.get('sid') or r.get('conv') or '')
            try:
                if r.get('ok') and sid and _msgs is not None:
                    _c = ROUTER.commit(str(rid), sid, _msgs)
                    r['sr_commit_sent_count'] = _c['sent_count']
                    _sr_log(aid, "commit id=%s sid=%s 入库条数=%d reason=%s" % (rid, sid, _c['sent_count'], r.get('sr_reason', '')))
                elif sid and _live and any(m.get('role') == 'assistant' for m in _live[_base:]):
                    _c = ROUTER.commit(str(rid), sid, _sr_seal(_live))  # FIX2 上游回过话就入库
                    _sr_log(aid, "失败单入库 id=%s sid=%s code=%s 条数=%d" % (rid, sid, r.get('code'), _c['sent_count']))
                else:
                    ROUTER.release(str(rid))
                    if sid: _sr_log(aid, "release id=%s sid=%s code=%s 本单上游没回过话,历史不动" % (rid, sid, r.get('code')))
            except Exception as _e:
                _sr_log(aid, "commit/release失败 id=%s sid=%s err=%s" % (rid, sid, str(_e)[:160]))
                try: ROUTER.release(str(rid))
                except Exception: pass
    return r

def agent_status():
    """每号状态一清二楚: 在线/不在线/出问题(未配/未勾选),带模型名。"""
    cfg, provs, ok = load_cfg(), providers(), checked_models()
    def probe(aid, a):
        if not a['model']:
            return aid, {'status': '出问题', 'detail': '没配模型', 'model': ''}
        if a['model'] not in ok:
            return aid, {'status': '出问题', 'detail': '模型未在三端勾选', 'model': a['model']}
        prov = provs[a['model'].partition('::')[0]]
        try:
            req = urllib.request.Request(prov['base'].rstrip('/') + '/models',
                                         headers={'Authorization': 'Bearer ' + prov['key']})
            with urllib.request.urlopen(req, timeout=3) as r:
                code = r.status
            return aid, {'status': '在线', 'detail': f"接口{prov['base']} HTTP{code}", 'model': a['model']}
        except urllib.error.HTTPError as e:
            return aid, {'status': '在线', 'detail': f"接口{prov['base']} HTTP{e.code}", 'model': a['model']}
        except Exception as e:
            return aid, {'status': '不在线', 'detail': f"接口{prov['base']} 连不上:{str(e)[:80]}", 'model': a['model']}
    out = {}
    threads = []
    def run(aid, a):
        k, v = probe(aid, a); out[k] = v
    for aid, a in cfg['agents'].items():
        t = threading.Thread(target=run, args=(aid, a)); t.start(); threads.append(t)
    for t in threads:
        t.join(5)
    return out

# ---------- 配置页 + 派单接口 ----------
PAGE = """<!doctype html><meta charset=utf-8><title>后台编号智能体配置</title>
<style>body{font-family:sans-serif;max-width:980px;margin:20px auto;padding:0 16px}table{width:100%;border-collapse:collapse}td,th{border:1px solid #ccc;padding:8px;vertical-align:top}input,select{width:100%}button{padding:7px 16px;margin:6px 4px}.del{background:#c0392b;color:#fff;border:0}.on{color:#1a7f37;font-weight:bold}.off{color:#c0392b;font-weight:bold}.bad{color:#b7791f;font-weight:bold}</style>
<h2>后台编号智能体配置</h2>
<div style="margin:10px 0"><button id=tabbtn_cfg onclick="showTab('cfg')" style="font-weight:bold">配置</button><button id=tabbtn_live onclick="showTab('live')">实时日志</button><button id=tabbtn_inbox onclick="showTab('inbox')">成品收件箱</button><button id=tabbtn_black onclick="showTab('black')" style="color:#c00">黑名单</button></div>
<div id=tab_cfg>
<p>一号一模型单选，挂多个会乱——哪个编号哪个模型、在线不在线、出没出问题一清二楚。编号你自己决定：一号可配到十号、一百号，能添加能删减。模型只列 TRAE / WorkBuddy / 千问「配置模型」里你勾选的，未勾选的不出现。派单必填执行器，写哪个去哪个。</p>
<div><label>总文件夹（你自己选，如 D:\模型）<input id=workroot style="width:320px"></label>
<small>下面自动分 1号/2号/3号/4号… 子文件夹，每号再分 成品/临时，所有数据（含临时）都落本号文件夹。</small></div>
<div><input id=newnum type=number min=1 max=100 placeholder="新编号 1-100" style="width:140px">
<button onclick=addAgent()>添加编号</button><button onclick=load()>刷新状态</button><span id=msg></span></div>
<div id=app>加载中…</div>
<h3>试跑一单</h3><select id=ra></select>
<input id=re value="默认" style="margin:6px 0" title="执行器名字/编号(必填)">
<input id=rt value="打开 https://example.com/ 并置前，回报title和foreground证据" style="margin:6px 0">
<button onclick=run()>跑</button><pre id=out></pre>
</div>
<div id=tab_inbox style="display:none"><h3>成品收件箱（全号聚合，最新置顶，不双击看预览，双击打开，不自动弹窗）</h3>
<div><select id=ib_agent style="width:140px" onchange=renderInbox()><option value="">全部号</option></select>
<select id=ib_type style="width:120px" onchange=renderInbox()><option value="">全部类型</option><option value=image>图片</option><option value=video>视频</option><option value=file>文件</option></select>
<input id=ib_q placeholder="搜名字/任务" style="width:200px" oninput=renderInbox()>
<button onclick=pollInbox()>刷新</button><span id=ib_msg></span></div><div id=inbox>加载中…</div></div>
<div id=tab_black style="display:none"><h3>黑名单（暂停/报错，等Ha通知可用才去掉标记）</h3>
<button onclick=pollBlack()>刷新</button><button style="background:#c00;color:#fff" onclick=clearBlacklist()>清空黑名单</button><span id=bl_msg></span><div id=blacklist>加载中…</div></div>
<div id=tab_live style="display:none"><h3>实时日志（每号在干嘛、执行的命令都能看到，1秒刷新）</h3><div id=livefilter></div><div id=live>加载中…</div></div>
<script>
let cfg,models,flat=[],status={},pausedInfo={blocked:{}};
function showTab(n){tab_cfg.style.display=n=='cfg'?'':'none';tab_live.style.display=n=='live'?'':'none';tab_inbox.style.display=n=='inbox'?'':'none';tab_black.style.display=n=='black'?'':'none';
tabbtn_cfg.style.fontWeight=n=='cfg'?'bold':'normal';tabbtn_live.style.fontWeight=n=='live'?'bold':'normal';tabbtn_inbox.style.fontWeight=n=='inbox'?'bold':'normal';tabbtn_black.style.fontWeight=n=='black'?'bold':'normal';
if(n=='live')pollLive();if(n=='inbox')pollInbox();if(n=='black')pollBlack()}
async function pollBlack(){try{let rl=await(await fetch('/api/rate-limit')).json();let live=await(await fetch('/api/live')).json();
pausedInfo=rl;let blocked=rl.blocked||{};let rows=Object.entries(blocked).map(([id,e])=>`<tr><td><b>${e.name||id}</b><br>${id}</td><td>${e.account||(e.model||'').split('::')[0]}</td><td>${e.model||''}</td><td style="color:#c00"><b>${e.unknown_code||(e.paused_by=='rate-limit-429'?'429':e.paused_by||'')}</b></td><td><small>${e.reason||''}<br>${e.until||'等Ha通知可用'} ${e.marked_at||''}</small></td><td><button style="background:#c00;color:#fff" onclick="releasePaused('${id}','${e.unknown_code||''}')">删除标记</button></td></tr>`).join('');
let errs=Object.entries(live.agents||{}).filter(([id,a])=>a.last_code&&a.last_code!='OK').map(([id,a])=>`<tr><td><b>${a.name}</b><br>${id}</td><td>${a.state} 步${a.step}</td><td style="color:#c00"><b>${a.last_code}</b><br><small>${a.receipt||''}</small></td><td>${blocked[id]?'已在黑名单':'未暂停'}</td></tr>`).join('');
blacklist.innerHTML='<h4>黑名单</h4>'+(rows?'<table><tr><th>编号</th><th>账号</th><th>模型</th><th>故障码</th><th>原因</th><th>操作</th></tr>'+rows+'</table>':'黑名单为空')
+'<h4>报错</h4>'+(errs?'<table><tr><th>编号</th><th>状态</th><th>错误码/回执</th><th>黑名单</th></tr>'+errs+'</table>':'暂无报错');
bl_msg.textContent='更新 '+new Date().toLocaleTimeString()}catch(e){bl_msg.textContent='拉取失败 '+e}}
if(location.hash=='#blacklist')setTimeout(()=>showTab('black'),50);
if(location.hash=='#live')setTimeout(()=>showTab('live'),50);
if(location.hash.startsWith('#inbox'))setTimeout(()=>{showTab('inbox');let m=location.hash.match(/item=([^&]+)/);if(m){let q=decodeURIComponent(m[1]);let el=document.getElementById('ib_q');if(el){el.value=q;setTimeout(()=>{renderInbox();let c=[...document.querySelectorAll('#inbox .card,#inbox>div')].find(e=>e.textContent.includes(q));if(c){c.scrollIntoView();c.style.outline='3px solid #2F6FED'}},600)}}},50);
async function load(){cfg=await(await fetch('/api/config')).json();models=await(await fetch('/api/models')).json();
status=await(await fetch('/api/status')).json();try{pausedInfo=await(await fetch('/api/rate-limit')).json()}catch(e){pausedInfo={blocked:{}}}
flat=Object.entries(models).flatMap(([p,v])=>v.models.map(m=>({v:p+'::'+m,t:v.name+' :: '+m})));
let opts='<option value="">（未配模型）</option>'+flat.map(o=>`<option value="${o.v}">${o.t}</option>`).join('');
let ids=Object.keys(cfg.agents).sort();
workroot.value=cfg.work_root||'';
app.innerHTML='<table><tr><th>编号</th><th>状态</th><th>模型（一号一模型单选）</th><th>做哪件事</th><th>工作文件夹</th><th>操作</th></tr>'+
ids.map(id=>{let a=cfg.agents[id],st=status[id]||{status:'出问题',detail:'没状态'};
let cls=st.status=='在线'?'on':(st.status=='不在线'?'off':'bad');
let wd=(cfg.agent_dirs&&cfg.agent_dirs[id])?cfg.agent_dirs[id].work_dir:'';
return `<tr><td><b>${a.name}</b><br>${id}</td><td class=${cls}>${st.status}<br><small>${st.detail||''}</small></td>
<td><select id=m_${id}>${opts}</select></td>
<td><input id=r_${id} value="${a.role||''}"></td>
<td><small>${wd}<br>成品 / 临时</small></td>
<td><button class=del onclick="delAgent('${id}')">删除${a.name}</button>${(pausedInfo.blocked&&pausedInfo.blocked[id])?`<div style="color:#c00;margin-top:6px"><b>暂停标记</b><br><small>${pausedInfo.blocked[id].paused_by||''} ${pausedInfo.blocked[id].unknown_code||''}<br>${pausedInfo.blocked[id].until||'等Ha通知可用'}</small><br><button style="background:#2e7d32;color:#fff" onclick="releasePaused('${id}','${pausedInfo.blocked[id].unknown_code||''}')">去掉暂停标记</button></div>`:''}</td></tr>`}).join('')+
'</table><button onclick=save()>保存配置</button>';
for(let id of ids)document.getElementById('m_'+id).value=cfg.agents[id].model||'';
ra.innerHTML=ids.map(id=>`<option value=${id}>${cfg.agents[id].name}</option>`).join('')}
function collect(){cfg.work_root=workroot.value.trim();delete cfg.agent_dirs;for(let id of Object.keys(cfg.agents)){cfg.agents[id].model=document.getElementById('m_'+id).value;
delete cfg.agents[id].models;cfg.agents[id].role=document.getElementById('r_'+id).value}}
async function save(){collect();let r=await(await fetch('/api/config',{method:'POST',body:JSON.stringify(cfg)})).json();
msg.textContent=r.ok?'已保存 '+new Date().toLocaleTimeString():('保存失败 '+(r.error||''));if(r.ok)load()}
async function addAgent(){let n=parseInt(newnum.value);if(!(n>=1&&n<=100)){msg.textContent='编号填1-100';return}
collect();let r=await(await fetch('/api/agents/add',{method:'POST',body:JSON.stringify({num:n,config:cfg})})).json();
msg.textContent=r.ok?('已添加'+n+'号，单选一个模型后保存'):('添加失败 '+(r.error||''));if(r.ok)load()}
async function delAgent(id){if(!confirm('删除'+cfg.agents[id].name+'？'))return;collect();
let r=await(await fetch('/api/agents/delete',{method:'POST',body:JSON.stringify({agent:id,config:cfg})})).json();
msg.textContent=r.ok?('已删除'+id):('删除失败 '+(r.error||''));if(r.ok)load()}
async function releasePaused(id,code){if(!confirm('Ha已通知可用，去掉'+cfg.agents[id].name+'的暂停标记？'))return;
let r=await(await fetch('/api/rate-limit/release',{method:'POST',body:JSON.stringify({agent:id,ha_approved:true,code:code||undefined})})).json();
msg.textContent=r.ok?('已去掉暂停标记 '+(r.removed||[]).join(',')):('去掉失败 '+(r.error||''));if(r.ok){load();pollBlack()}}
async function clearBlacklist(){if(!confirm('Ha已通知可用，清空全部黑名单标记？'))return;
let r=await(await fetch('/api/rate-limit/clear',{method:'POST',body:JSON.stringify({ha_approved:true})})).json();
bl_msg.textContent=r.ok?('黑名单已清空 '+(r.cleared||[]).join(',')):('清空失败 '+(r.error||''));if(r.ok){load();pollBlack()}}
async function run(){out.textContent='跑中…';let r=await(await fetch('/api/run',{method:'POST',body:JSON.stringify({agent:ra.value,task:rt.value,executor:re.value,id:'web-'+Date.now()})})).json();
out.textContent=JSON.stringify(r,null,1)}
let ibItems=[];
function zoomImg(url,name){let o=document.getElementById('ib_zoom');if(!o){o=document.createElement('div');o.id='ib_zoom';o.style.cssText='position:fixed;inset:0;background:rgba(0,0,0,.92);z-index:9999;display:flex;align-items:center;justify-content:center;overflow:auto;cursor:zoom-out';o.title='单击关闭，双击切换原尺寸';o.onclick=function(e){if(e.target===o)o.style.display='none'};o.innerHTML='<img id=ib_zoom_img style="max-width:96vw;max-height:96vh;object-fit:contain">';document.body.appendChild(o);let im=o.firstChild;im.ondblclick=function(e){e.stopPropagation();let z=im.dataset.z=='1';im.dataset.z=z?'0':'1';im.style.maxWidth=z?'96vw':'none';im.style.maxHeight=z?'96vh':'none';im.style.cursor=z?'zoom-in':'zoom-out'};document.addEventListener('keydown',function(e){if(e.key=='Escape')o.style.display='none'})}let im=document.getElementById('ib_zoom_img');im.dataset.z='0';im.style.maxWidth='96vw';im.style.maxHeight='96vh';im.style.cursor='zoom-in';im.src=url;im.alt=name||'';o.style.display='flex';ib_msg.textContent='已放大 '+(name||'')}
function dblInbox(e,type,path,url){if(e.target.closest('button'))return;if(type=='image'&&url)zoomImg(url,path);else openInbox(path,'file')}
async function pollInbox(){try{let r=await fetch('/api/inbox?t='+Date.now(),{cache:'no-store'});let j=await r.json();
ibItems=j.items||[];let agents=[...new Set(ibItems.map(x=>x.agent_name))];
let cur=ib_agent.value;ib_agent.innerHTML='<option value="">全部号</option>'+agents.map(a=>`<option>${esc(a)}</option>`).join('');ib_agent.value=cur;
ib_msg.textContent='共'+ibItems.length+'件 更新 '+(j.ts||'');renderInbox()}catch(e){ib_msg.textContent='拉取失败 '+e}}
function renderInbox(){let a=ib_agent.value,t=ib_type.value,q=(ib_q.value||'').toLowerCase();
let list=ibItems.filter(x=>(!a||x.agent_name==a)&&(!t||x.type==t)&&(!q||(x.name+' '+x.task).toLowerCase().includes(q)));
inbox.innerHTML=list.length?('<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:10px">'+list.map(x=>`
<div title="双击打开，图片双击放大" ondblclick="dblInbox(event,'${x.type}',decodeURIComponent('${encodeURIComponent(x.path)}'),'${esc(x.file_url||'')}')" style="border:1px solid #ccc;padding:8px;cursor:pointer;user-select:none">${x.thumb_url?`<img loading=lazy src="${esc(x.thumb_url)}" style="width:100%;height:160px;object-fit:contain;background:#111">`:x.preview_text?`<pre title="文件预览，双击打开" style="height:160px;overflow:auto;margin:0;padding:8px;background:#fafafa;white-space:pre-wrap;word-break:break-all;font-size:12px;user-select:text">${esc(x.preview_text)}</pre>`:x.type=='video'&&x.file_url?`<video preload=metadata muted src="${esc(x.file_url)}" style="width:100%;height:160px;background:#111"></video>`:`<div style="height:160px;display:flex;align-items:center;justify-content:center;background:#f0f0f0">文件</div>`}
<div><b>${esc(x.agent_name)}</b> ${esc(x.executor||'')} <small>${esc(x.time)}</small></div>
<div style="word-break:break-all"><small>${esc(x.name)}</small></div>
<div><small>${x.bytes}字节 ${esc(x.task||'')}</small></div>
<button onclick="openInbox(decodeURIComponent('${encodeURIComponent(x.path)}'),'file')">打开文件</button>
<button onclick="openInbox(decodeURIComponent('${encodeURIComponent(x.path)}'),'folder')">打开所在目录</button>
<button onclick="saveInbox(decodeURIComponent('${encodeURIComponent(x.path)}'))">保存</button>
<button onclick="navigator.clipboard&&navigator.clipboard.writeText(decodeURIComponent('${encodeURIComponent(x.path)}'));ib_msg.textContent='路径已复制'">复制路径</button>
<button style="color:#c00" onclick="deleteInbox(decodeURIComponent('${encodeURIComponent(x.path)}'))">删除</button></div>`).join('')+'</div>'):'暂无成品'}
async function openInbox(path,mode){let r=await(await fetch('/api/inbox/open',{method:'POST',body:JSON.stringify({path:path,mode:mode})})).json();
ib_msg.textContent=r.ok?('已打开 '+path):('打开失败 '+(r.error||''))}
async function deleteInbox(path){let r=await(await fetch('/api/inbox/delete',{method:'POST',body:JSON.stringify({path:path})})).json();
if(r.ok){ibItems=ibItems.filter(x=>x.path!=path);renderInbox();ib_msg.textContent='已删除 '+path+' 共'+ibItems.length+'件'}else ib_msg.textContent='删除失败 '+(r.error||'')}
async function saveInbox(path){let r=await(await fetch('/api/inbox/save',{method:'POST',body:JSON.stringify({path:path})})).json();
ib_msg.textContent=r.ok?('已保存到桌面 '+r.saved_path+' '+r.bytes+'字节'):('保存失败 '+(r.error||''))}
let liveSel='all',liveIds='',liveBusy=false,liveGood=false,liveLastOk=0;
function setLiveSel(x){liveSel=x;pollLive()}
function esc(x){return String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
async function pollLive(){if(liveBusy)return;liveBusy=true;
try{let _ac=new AbortController();let _to=setTimeout(()=>_ac.abort(),3000);
let r=await fetch('/api/live?t='+Date.now(),{cache:'no-store',signal:_ac.signal});clearTimeout(_to);
if(!r.ok)throw new Error('HTTP '+r.status);
let j=await r.json();if(!j.agents)throw new Error('回包没agents');
let ids=Object.keys(j.agents).join(',');
if(ids!=liveIds){liveIds=ids;livefilter.innerHTML='<button data-s="all" onclick="setLiveSel(this.dataset.s)">全部号一起看</button>'+
Object.entries(j.agents).map(([id,d])=>`<button data-s="${esc(id)}" onclick="setLiveSel(this.dataset.s)">${esc(d.name)}单独看</button>`).join('')}
live.innerHTML='<div><small>更新 '+esc(j.ts||'')+'</small></div>'+Object.entries(j.agents).filter(([id])=>liveSel=='all'||liveSel==id).map(([id,d])=>{
let busy=d.state=='忙';let queued=d.state=='排队';
let log=(d.log||[]).map(e=>e.ts+' ['+e.kind+'] '+e.text).join('\\n');
let last=(d.log&&d.log.length)?(d.log[d.log.length-1].ts+' ['+d.log[d.log.length-1].kind+'] '+d.log[d.log.length-1].text):'无';
return `<div style="border:1px solid #ccc;padding:8px;margin:8px 0"><b>${esc(d.name)}</b> ${esc(id)}
<span class=${busy?'off':(queued?'off':'on')}>${esc(d.state)}</span> 模型:${esc(d.model||'未配')} 执行器:${esc(d.executor||'-')} 思考:${esc(d.thinking||'-')}
步:${d.step||0} 已跑:${(busy||queued)?Math.round((d.elapsed_ms||0)/1000)+'秒':'-'} 最近码:${esc(d.last_code||'-')}<br>
<small>状态:${busy?'在干(忙)':(queued?'已下单待派(排队)':'挂住等任务(闲)')} 当前步:${d.step||0} 最近一步:${esc(last)}<br>当前任务:${esc(d.task||'无')}<br>最近命令:${esc(d.last_cmd||'无')}<br>最近回执:${esc(d.receipt||'无')}</small>
<pre style="max-height:220px;overflow:auto;background:#111;color:#ddd;padding:8px;white-space:pre-wrap">${esc(log||'暂无日志')}</pre></div>`}).join('');
liveGood=true;liveLastOk=Date.now();
document.querySelectorAll('#live pre').forEach(e=>e.scrollTop=e.scrollHeight)}
catch(e){if(!liveGood)live.textContent='实时日志拉取失败，自动重试中… '+e;
else{let n=document.getElementById('livenote');if(!n){n=document.createElement('div');n.id='livenote';n.style.cssText='background:#c00;color:#fff;padding:6px;font-weight:bold';live.prepend(n)}n.textContent='⚠ 数据已旧 '+Math.round((Date.now()-liveLastOk)/1000)+' 秒(拉取失败/超时,下面状态可能不对),自动重试中… '+e}}
finally{liveBusy=false}}
setInterval(pollLive,1000);pollLive();
load()</script>"""

class H(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    def log_message(self, *a):
        pass

    def sendj(self, o, code=200):
        b = json.dumps(o, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        _qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        self.path=self.path.split('?')[0]
        if self.path == '/':
            b = PAGE.encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html;charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        elif self.path == '/api/config':
            cfg = load_cfg()
            cfg['agent_dirs'] = {aid: agent_dirs(cfg, aid) for aid in sorted(cfg['agents'])}
            self.sendj(cfg)
        elif self.path == '/api/models':
            self.sendj({k: {'name': v['name'], 'base': v['base'], 'models': v['models']}
                        for k, v in providers().items()})
        elif self.path == '/api/cloud/pending':  # a08 P0-1: 重连后按 since_seq 拉未ACK事件(断线补发)
            _since = 0
            try: _since = int((_qs.get('since_seq') or _qs.get('since') or ['0'])[0])
            except Exception: _since = 0
            _it = outbox_pending(_since)
            self.sendj({'ok': True, 'count': len(_it), 'items': _it, 'acked_upto': OUTBOX['acked_upto'], 'next_seq': OUTBOX['next_seq'], 'ts_ms': int(time.time() * 1000)})
        elif self.path == '/api/cloud/outbox':  # a08 P0-1: outbox现状(未ACK条数/水位)
            self.sendj({'ok': True, 'pending': len(OUTBOX['items']), 'acked_upto': OUTBOX['acked_upto'], 'next_seq': OUTBOX['next_seq'], 'path': OUTBOX_PATH})
        elif self.path == '/api/rate-limit':  # RATE-LIMIT-BREAKER:现查429标记
            _cfg = load_cfg()
            self.sendj({'ok': True, 'path': PAUSED_PATH, 'paused': _load_paused(),
                        'blocked': {aid: _paused_entry(aid, a['model'])
                                    for aid, a in sorted(_cfg['agents'].items())
                                    if _paused_entry(aid, a['model'])}})
        elif self.path == '/api/status':
            self.sendj(agent_status())
        elif self.path == '/api/live':
            cfg=load_cfg(); now=time.time(); out={}
            _st0=load(STATE,{}); _persist=_st0.get('live') or {}
            with LOCK:
                for aid,a in sorted(cfg['agents'].items()):
                    d=_pending_merge(aid, dict(LIVE.get(aid) or _persist.get(aid) or _live_default()))  # PENDING-IDLE-FIX
                    d['name']=a['name']; d['model']=a['model']
                    d['elapsed_ms']=int((now-(d.get('started') or d.get('pending_since') or now))*1000) if d.get('state') in ('忙','排队') and (d.get('started') or d.get('pending_since')) else 0
                    d['log']=list(LOGS.get(aid,[]))[-80:]
                    d['last_errors']=list(LAST_ERRORS.get(aid,[]))
                    out[aid]=d
            self.sendj({'ok':True,'ts':ts_ms(),'ts_unix':now_unix(),'boot_id':BOOT_ID,'boot_seq':_st0.get('boot_seq',0),'interrupted':_st0.get('interrupted') or [],'agents':out})
        elif self.path == '/api/recover':
            _st1=load(STATE,{}); _tsk=[]
            for _sk,_sv in (_st1.get('sessions') or {}).items():
                _t=_sv.get('task_state') or {}
                if _t.get('status') in ('INTERRUPTED_BY_RESTART','NEEDS_RECONCILIATION','RUNNING','VERIFYING'):
                    _tsk.append({'agent':_t.get('agent_id',''),'task_id':_t.get('task_id',''),'status':_t.get('status'),
                                 'task':str(_t.get('goal') or '')[:200],'executor':_t.get('executor_id',''),
                                 'window_id':_t.get('window_id',''),'step':_t.get('current_step',0),
                                 'next_action':_t.get('next_action',''),'interrupted_at':_t.get('interrupted_at',''),
                                 'session_key':_sk})
            self.sendj({'ok':True,'boot_id':BOOT_ID,'boot_seq':_st1.get('boot_seq',0),
                        'boots':_st1.get('boots') or [],'resumable':_tsk,
                        'how_to_resume':'POST /api/run {agent, task原文, executor, id:同task_id, resume:1} 同id重派,不重放已完成步骤'})
        elif self.path == '/api/logs/tail':
            aid=(_qs.get('agent') or ['a01'])[0]
            try: lines=max(1,min(50,int((_qs.get('lines') or ['15'])[0])))
            except Exception: lines=15
            with LOCK:
                tail=list(LOGS.get(aid,[]))[-lines:]
                errs=list(LAST_ERRORS.get(aid,[]))
            self.sendj({'ok':True,'agent':aid,'lines':[f"{e['ts']} [{e['kind']}] {e['text'][:120]}" for e in tail],'last_errors':errs})
        elif self.path == '/api/inbox':
            self.sendj({'ok': True, 'ts': ts_ms(), 'ts_unix': now_unix(), 'items': inbox_items()})
        elif self.path == '/api/thumb':
            data = thumb_bytes((_qs.get('path') or [''])[0], load_cfg())
            if data is None:
                self.sendj({'ok': False, 'code': 'E2006', 'error': '缩略图不存在/路径不在成品目录'}, 404)
            else:
                self.send_response(200)
                self.send_header('Content-Type', 'image/jpeg')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers(); self.wfile.write(data)
        elif self.path == '/api/file':
            # 图片双击放大/视频预览:只许成品目录内图片视频,支持Range
            rp = _under_outputs((_qs.get('path') or [''])[0], load_cfg())
            ext = os.path.splitext(rp)[1].lower() if rp else ''
            if not rp or not os.path.isfile(rp) or (ext not in IMG_EXT and ext not in VID_EXT):
                self.sendj({'ok': False, 'code': 'E2006', 'error': '原图不存在/路径不在成品目录'}, 404)
            else:
                ct = {'.jpg':'image/jpeg','.jpeg':'image/jpeg','.png':'image/png','.gif':'image/gif','.webp':'image/webp','.bmp':'image/bmp','.mp4':'video/mp4','.mov':'video/quicktime','.webm':'video/webm','.mkv':'video/x-matroska','.avi':'video/x-msvideo'}[ext]
                size = os.path.getsize(rp); start, end = 0, size - 1
                rng = self.headers.get('Range') or ''
                m = re.match(r'bytes=(\d*)-(\d*)', rng)
                if m and (m.group(1) or m.group(2)):
                    if m.group(1): start = int(m.group(1))
                    if m.group(2): end = min(int(m.group(2)), size - 1)
                    if not m.group(1) and m.group(2):
                        start = max(0, size - int(m.group(2))); end = size - 1
                with open(rp, 'rb') as fh:
                    fh.seek(start); data = fh.read(end - start + 1)
                self.send_response(206 if rng else 200)
                self.send_header('Content-Type', ct)
                self.send_header('Accept-Ranges', 'bytes')
                if rng: self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Content-Length', str(len(data)))
                self.end_headers(); self.wfile.write(data)
        elif self.path == '/api/events':
            # SSE 长连接: 挂住等推送, 不轮询; 心跳15秒; 支持 Last-Event-ID 续传
            try: _since = int(_qs.get('since', ['0'])[0])
            except Exception: _since = 0
            try:  # a08: 断线重连按 Last-Event-ID 续传
                _leid = str(self.headers.get('Last-Event-ID') or self.headers.get('last-event-id') or '').strip()
                if _leid.isdigit(): _since = max(_since, int(_leid))
            except Exception: pass
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'keep-alive')
            self.send_header('X-Accel-Buffering', 'no')
            self.end_headers()
            # --- sse-opt-20261222 --- 禁Nagle: SSE是大量小帧, 默认Nagle+延迟ACK会造成40~200ms停顿
            try:
                import socket as _ss
                self.connection.setsockopt(_ss.IPPROTO_TCP, _ss.TCP_NODELAY, 1)
            except Exception: pass
            try:
                for _kind, _ev in iter_events(_since, timeout=600):
                    if not self.wfile: break
                    if _kind == 'heartbeat':
                        self.wfile.write(b': keepalive\n\n'); self.wfile.flush()
                    else:
                        self.wfile.write(('id: %s\nevent: state\ndata: %s\n\n' % (_ev.get('seq', 0), json.dumps(_ev, ensure_ascii=False))).encode('utf-8'))  # a08: id=seq可续传
                        self.wfile.flush()
                pass
            except Exception: pass
            return
        elif self.path == '/api/health':
            self.sendj({'ok': True, 'service': 'local-agent', 'version': 5, 'port': 8488})
        else:
            self.sendj({'ok': False}, 404)

    def do_POST(self):
        self.path=self.path.split('?')[0]
        n = int(self.headers.get('Content-Length', 0))
        body = json.loads(self.rfile.read(n) or b'{}')
        if self.path == '/api/pending':  # PENDING-IDLE-FIX-20261223 登记/清除待派单,界面显示排队
            _aid=str(body.get('agent') or ''); _pid=str(body.get('id') or '')
            if not _aid or not _pid:
                return self.sendj({'ok':False,'code':'E1005','error':'need agent+id'})
            with LOCK:
                _pending_prune()
                if body.get('clear'):
                    _old=PENDING.get(_aid) or {}
                    if _old.get('id')==_pid: PENDING.pop(_aid,None)
                    return self.sendj({'ok':True,'code':'OK','cleared':True,'pending':dict(PENDING)})
                PENDING[_aid]={'id':_pid,'task':str(body.get('task') or '')[:300],'ts':time.time()}
            return self.sendj({'ok':True,'code':'OK','agent':_aid,'id':_pid,'state':'排队'})
        if self.path == '/api/inbox/open':
            # 只在Ha点击时打开;路径必须在成品目录内,目录外拒绝
            cfg = load_cfg(); rp = _under_outputs(str(body.get('path') or ''), cfg)
            if not rp or not os.path.isfile(rp):
                return self.sendj({'ok': False, 'code': 'E2006', 'error': '路径不在成品目录或文件不存在,拒绝打开'})
            try:
                if body.get('mode') == 'folder':
                    subprocess.Popen(['explorer', '/select,', rp],
                                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                    _title = os.path.basename(os.path.dirname(rp))
                else:
                    os.startfile(rp)
                    _title = os.path.splitext(os.path.basename(rp))[0][:20]
                time.sleep(0.7)
                _fg = {}
                try:
                    _r = hub({'kind': 'desktop', 'tool': 'focus', 'args': {'titleContains': _title}}, 10)
                    _d = _r.get('data') or _r
                    _fg = {'broughtFront': bool(_d.get('broughtFront')), 'foreground': _d.get('foreground'),
                           'focusedWindow': _d.get('focusedWindow') or _d.get('name')}
                except Exception as e:
                    _fg = {'broughtFront': False, 'error': str(e)[:120]}
                return self.sendj({'ok': True, 'code': 'OK', 'path': rp,
                                   'mode': body.get('mode') or 'file', **_fg})
            except Exception as e:
                return self.sendj({'ok': False, 'code': 'E2002', 'error': str(e)[:200]})
        elif self.path == '/api/inbox/delete':
            # Ha点击直接删除;只许成品目录内文件,目录外/目录本身拒绝,删后清收件箱索引
            cfg = load_cfg(); rp = _under_outputs(str(body.get('path') or ''), cfg)
            if not rp or not os.path.isfile(rp):
                return self.sendj({'ok': False, 'code': 'E2006', 'error': '路径不在成品目录或文件不存在,拒绝删除'})
            try:
                _bytes = os.path.getsize(rp); os.remove(rp)
                try:
                    man = load(MANIFEST, {})
                    if isinstance(man, dict) and man.pop(os.path.abspath(rp), None) is not None:
                        save(MANIFEST, man)
                except Exception:
                    pass
                return self.sendj({'ok': True, 'code': 'OK', 'deleted': rp, 'bytes': _bytes,
                                   'exists_after': os.path.exists(rp)})
            except Exception as e:
                return self.sendj({'ok': False, 'code': 'E2002', 'error': str(e)[:200]})
        elif self.path == '/api/inbox/save':
            # Ha点击保存:成品另存一份到桌面,不覆盖同名(加时间后缀);路径必须在成品目录内
            cfg = load_cfg(); rp = _under_outputs(str(body.get('path') or ''), cfg)
            if not rp or not os.path.isfile(rp):
                return self.sendj({'ok': False, 'code': 'E2006', 'error': '路径不在成品目录或文件不存在,拒绝保存'})
            try:
                desk = os.path.join(os.path.expanduser('~'), 'Desktop'); os.makedirs(desk, exist_ok=True)
                name = os.path.basename(rp); dst = os.path.join(desk, name)
                if os.path.exists(dst):
                    stem, ext = os.path.splitext(name)
                    dst = os.path.join(desk, stem + '_保存' + time.strftime('%H%M%S') + ext)
                shutil.copy2(rp, dst)
                b = open(dst, 'rb').read()
                return self.sendj({'ok': True, 'code': 'OK', 'path': rp, 'saved_path': dst,
                                   'bytes': len(b), 'md5': hashlib.md5(b).hexdigest()})
            except Exception as e:
                return self.sendj({'ok': False, 'code': 'E2002', 'error': str(e)[:200]})
        elif self.path == '/api/config':
            try:
                cfg = validate_cfg(body)
                dirs = ensure_work_dirs(cfg)
            except Exception as e:
                return self.sendj({'ok': False, 'code': 'E1005', 'error': str(e)})
            save(CFG, cfg)
            self.sendj({'ok': True, 'agents': sorted(cfg['agents']),
                        'work_root': cfg['work_root'], 'agent_dirs': dirs})
        elif self.path in ('/api/agents/add', '/api/agents/delete', '/api/agents/renumber'):
            mapping, deleted_aid, aid = {}, None, ''
            try:
                cfg = validate_cfg(body.get('config') or load_cfg())
                if self.path.endswith('/add'):
                    aid = agent_id(body.get('num'))
                    if aid in cfg['agents']:
                        raise ValueError(cfg['agents'][aid]['name'] + '已存在')
                    cfg['agents'][aid] = {'name': f"{int(body['num'])}号",
                                          'model': body.get('model', ''),
                                          'role': body.get('role', '通用执行')}
                    cfg = validate_cfg(cfg)
                elif self.path.endswith('/renumber'):
                    cfg, mapping = renumber_cfg(cfg)
                    bad = _renumber_busy(mapping)
                    if bad:
                        raise ValueError('这些号正忙,等闲了再重排:' + ','.join(bad))
                    cfg = validate_cfg(cfg)
                else:
                    aid = agent_id(int(str(body.get('agent', '')).lstrip('aA')))
                    if aid not in cfg['agents']:
                        raise ValueError('没有这个编号 ' + aid)
                    deleted_aid = aid
                    del cfg['agents'][aid]
                    cfg, mapping = renumber_cfg(cfg)  # 删后自动重排1..N,不留断号
                    bad = _renumber_busy(mapping, deleted_aid)
                    if bad:
                        raise ValueError('这些号正忙,等闲了再删:' + ','.join(bad))
                    cfg = validate_cfg(cfg)
                dirs = ensure_work_dirs(cfg)
            except Exception as e:
                return self.sendj({'ok': False, 'code': 'E1005', 'error': str(e)})
            save(CFG, cfg)
            if mapping:
                apply_renumber(mapping, deleted_aid)
            self.sendj({'ok': True, 'agent': aid, 'agents': sorted(cfg['agents']),
                        'renumber': mapping, 'deleted': deleted_aid,
                        'work_root': cfg['work_root'], 'agent_dirs': dirs, 'config': cfg})
        elif self.path == '/api/cloud/ack':  # a08 P0-1: 云端ACK后outbox删条, 重复ACK无害
            _sq = body.get('seqs') or ([body.get('seq')] if body.get('seq') is not None else [])
            _r = outbox_ack(_sq); _r['ts_ms'] = int(time.time() * 1000)
            self.sendj(_r)
        elif self.path == '/api/rate-limit/release':  # RATE-LIMIT-BREAKER:去掉标记须Ha同意
            if body.get('ha_approved') is not True:
                return self.sendj({'ok': False, 'code': 'E_HA_APPROVAL_REQUIRED',
                    'error': '去掉429标记必须Ha同意:带 ha_approved=true 且确是Ha明说放行才可调用'})
            _removed = _release_paused(body.get('agent') or None, body.get('account') or None)
            _clear_live_rate_rows([body.get('agent')]+[x for x in _removed if not str(x).startswith('_accounts')])
            if body.get('code'): _mark_code_seen(body.get('code'))  # Ha通知可用后该码算已见
            try: push_event(body.get('agent') or 'a01', '', '闲', code='OK', eid='',
                            receipt='Ha已同意去掉429标记:' + ','.join(_removed),
                            landmark='rate_limit_released', err_to_main=True,
                            main_action='标记已去掉,可重新派该号')
            except Exception: pass
            return self.sendj({'ok': True, 'code': 'OK', 'removed': _removed,
                               'paused': _load_paused()})
        elif self.path == '/api/rate-limit/clear':  # 黑名单清空须Ha同意
            if body.get('ha_approved') is not True:
                return self.sendj({'ok': False, 'code': 'E_HA_APPROVAL_REQUIRED',
                    'error': '清空黑名单必须Ha同意:带 ha_approved=true 且确是Ha明说才可调用'})
            with PAUSED_LOCK:
                _old = _load_paused(); save(PAUSED_PATH, {})
                _clear_live_rate_rows()
            try: push_event('a01', '', '闲', code='OK', eid='',
                            receipt='Ha已同意清空黑名单:' + ','.join(k for k in _old if k != '_accounts'),
                            landmark='rate_limit_cleared', err_to_main=True,
                            main_action='黑名单已清空,可重新派号')
            except Exception: pass
            return self.sendj({'ok': True, 'code': 'OK', 'cleared': sorted(_old.keys()), 'paused': {}})
        elif self.path == '/api/session/close':  # SR-20261223 验收通过close(state=done)
            if ROUTER is None: return self.sendj({'ok': False, 'code': 'E_STUCK', 'error': 'session_router没加载'})
            _sid = ROUTER.close(sid=body.get('sid'), dispatch_id=body.get('dispatch_id') or body.get('id'))
            if not _sid: return self.sendj({'ok': False, 'code': 'E2006', 'error': '没这个sid/单号'})
            _sr_log(body.get('agent', ''), "close验收通过 sid=%s dispatch=%s" % (_sid, body.get('dispatch_id') or body.get('id')))
            return self.sendj({'ok': True, 'code': 'OK', 'sid': _sid, 'state': 'done', 'status_table': status_table()})
        elif self.path == '/api/session/status':
            if ROUTER is None: return self.sendj({'ok': False, 'code': 'E_STUCK', 'error': 'session_router没加载'})
            return self.sendj({'ok': True, 'code': 'OK', 'threads': ROUTER.status(body.get('agent') or None),
                               'queue': [{'id': q['rid'], 'agent': q['aid'], 'browser': q['browser'], 'reason': q['reason']} for q in list(QUEUE)],
                               'browser_holder': dict(BROWSER_HOLDER)})
        elif self.path == '/api/run':
            # 本地校验缺参直接拒,不调模型、不耗token;补齐同id可重派(不登记done)
            _t0 = time.time()  # a08 P0-1: 派单立刻回执确认(干没干活), 不等整单跑完
            if not str(body.get('executor') or '').strip():
                body['executor'] = '默认'; _auto_ex = True  # a08 P0-1: executor缺省=默认,不再E1005;点名建总照写建总
            else: _auto_ex = False
            _missing = [k for k in ('agent', 'task') if not str(body.get(k) or '').strip()]
            if _missing:
                return self.sendj({'ok': False, 'code': 'E1005',
                    'error': '缺参' + '/'.join(_missing) + ':本地校验直接拒绝,不调模型不耗token,补齐再派'
                             '(executor平常写默认,点名建总才写建总)'})
            if body.get('agent') not in load_cfg()['agents']:
                return self.sendj({'ok': False, 'code': 'E1005',
                    'error': '缺参agent:没有这个编号' + str(body.get('agent')) + ',本地校验直接拒绝,不调模型'})
            _cf = _ctx_full_reject(body)
            if _cf:
                try: log_event(str(body.get('agent') or ''), '拒单', _cf['code'] + ' ' + str(_cf.get('error') or '')[:180])
                except Exception: pass
                return self.sendj(_cf)
            rid = body.get('id') or hashlib.md5(
                (body.get('agent', '') + body.get('task', '')).encode()).hexdigest()
            _resume = bool(body.get('resume')) or str(body.get('session','')).strip() in ('resume','续派')
            _pe = None if body.get('ratelimit_test') else _paused_entry(body.get('agent',''))  # RATE-LIMIT-BREAKER
            if _pe:
                _rej = {'ok': False, 'code': 'E_AGENT_PAUSED', 'agent': body.get('agent',''),
                        'name': _pe.get('name',''), 'model': _pe.get('model',''), 'paused': _pe,
                        'id': body.get('id') or '', 'err_to_main': True,
                        'error': '429标记拦截:%s(%s)模型%s已被禁,本单没派未调模型;等Ha同意去掉标记再用,活转闲号'
                                 % (_pe.get('name',''), body.get('agent',''), _pe.get('model',''))}
                try: _rej['status_table'] = status_table()
                except Exception: pass
                try: log_event(body.get('agent','a01'), '拒单', 'E_AGENT_PAUSED ' + _rej['error'][:200])
                except Exception: pass
                try: push_event(body.get('agent',''), _pe.get('name','') or '', '报错',
                                code='E_AGENT_PAUSED', eid=str(body.get('id') or ''), step=0,
                                receipt=_rej['error'][:400], landmark='rate_limit_dispatch_blocked',
                                model=_pe.get('model',''), err_to_main=True, paused=_pe,
                                main_action='已先禁,报Ha;等Ha同意去掉标记,不要重试,活转闲号')
                except Exception: pass
                return self.sendj(_rej)
            _aid8 = body.get('agent', 'a01'); _tlen8 = len(str(body.get('task', '')))
            _is_browser = _is_browser_task(body.get('task', ''))  # SR浏览器排队识别
            _parent = body.get('parent_id')
            _rej = None; _queue_reason = ''
            with LOCK:                        # 恰好一次: 同id重投dup不重跑;锁只护登记,跑单并行不串行堵
                st = load(STATE, {'done': {}})
                if _resume and rid in st.get('done', {}):
                    st['done'].pop(rid, None)   # 中断续派: 销旧登记,同id允许重接管
                _iv = st.get('interrupted') or []
                if any(x.get('task_id') == rid for x in _iv):
                    st['interrupted'] = [x for x in _iv if x.get('task_id') != rid]; save(STATE, st)
                _dupq = _ask_dup_check(rid, body, str(body.get('agent') or ''))
                if _dupq:
                    try: log_event(str(body.get('agent') or ''), '拒单', _dupq['code'] + ' ' + str(_dupq.get('error') or '')[:180])
                    except Exception: pass
                    try: _dupq['status_table'] = status_table()
                    except Exception: pass
                    return self.sendj(_dupq)
                if rid in RUNNING or any(q['rid'] == rid for q in QUEUE):
                    _rej = {'ok': False, 'code': 'E_DUP_ID', 'dup': True, 'running': True, 'id': rid,
                            'agent': _aid8, 'task_chars': _tlen8, 'busy_id': rid,
                            'error': '重复派单已拒(E_DUP_ID):同id=' + str(rid) + ' 正在运行/排队中,不重跑不重复排队;等回执或换新id再派'}
                elif st.get('done', {}).get(rid):
                    _dr = st['done'][rid]; _dts = float(_dr.get('ts_unix') or 0)
                    _age = (time.time() - _dts) if _dts else -1
                    if _age < 0 or _age <= DUP_DONE_TTL_S:
                        _rej = {'ok': False, 'code': 'E_DUP_ID', 'dup': True, 'running': False, 'id': rid,
                                'agent': _aid8, 'task_chars': _tlen8, 'age_s': (int(_age) if _age >= 0 else None),
                                'prev_ok': bool(_dr.get('ok')), 'prev_code': _dr.get('code'),
                                'error': '重复派单已拒(E_DUP_ID):同id=' + str(rid) + ' 刚完成(age_s=' + (str(int(_age)) if _age >= 0 else '未知') + ',上次code=' + str(_dr.get('code')) + '),不重跑;确需重做请换新id,中断续做带 resume=1'}
                if _rej is None:
                    _bid8 = _agent_busy_rid(_aid8)
                    _lv8 = LIVE.get(_aid8) or {}
                    if not _bid8 and str(_lv8.get('state') or '') == '忙': _bid8 = str(_lv8.get('id') or 'x')
                    if not _bid8:
                        _q8 = [q for q in QUEUE if q['aid'] == _aid8]
                        if _q8: _bid8 = _q8[0]['rid']   # 本号已有排队单,新单不许插队直跑
                    _explicit = bool(_bid8) and (str(_parent or '') == str(_bid8) or (len(str(_bid8)) >= 6 and str(_bid8) in str(body.get('task', ''))))
                    _link = None
                    if ROUTER:
                        try: _link = ROUTER.explicit_link(_aid8, 'local-default', str(body.get('task', '')), _parent)
                        except Exception: _link = None
                    _link_busy = bool(_link and _link.get('busy_by') and float(_link.get('busy_until') or 0) > time.time())
                    if _link: _explicit = True  # SR4明确续接(parent_id/单号引用)中间续接必须排队,不拒不并行发
                    _browser_busy = _is_browser and bool(BROWSER_HOLDER['rid']) and BROWSER_HOLDER['rid'] != rid
                    if _bid8 and not _resume and not _explicit:
                        _rej = {'ok': False, 'code': 'E_BUSY', 'busy': True, 'agent': _aid8,
                                'task_chars': _tlen8, 'step': int(_lv8.get('step') or 0), 'busy_id': _bid8,
                                'busy_task_chars': len(str(_lv8.get('task') or '')),
                                'error': '号忙已拒(E_BUSY):' + _aid8 + ' 正在跑/排队 id=' + str(_bid8) + ' 已' + str(int(_lv8.get('step') or 0)) + '步,本单(主任务' + str(_tlen8) + '字)没派,不覆盖;明确续接带parent_id=在途单号可排队,等它回执或换闲号派'}
                    elif ((_bid8 or _link_busy) and _explicit and not _resume) or _browser_busy:
                        _wait_rid = str((_link or {}).get('busy_by') or _bid8 or '')
                        _queue_reason = ('同一话题在途排队:等' + _wait_rid + '终态 sid=' + str((_link or {}).get('sid') or '')[:14] if _explicit
                                         else 'AI好帮手只能一个控制,排队等' + str(BROWSER_HOLDER['aid']) + '浏览器单完')
                        with QLOCK:
                            QUEUE.append({'body': dict(body), 'rid': rid, 'aid': _aid8, 'browser': _is_browser, 'reason': _queue_reason, 'ts': time.time(), 'wait_rid': _wait_rid})
                        PENDING[_aid8] = {'id': rid, 'task': str(body.get('task', ''))[:300], 'ts': time.time(), 'reason': _queue_reason}
                    else:
                        RUNNING.add(rid); RUN_AGENT[rid] = _aid8
                        if _is_browser:
                            with QLOCK: BROWSER_HOLDER.update(rid=rid, aid=_aid8)
            if _rej is not None:
                try:  # 拒单带忙碌主任务原文+阶段+步数+状态+全员表,同一快照
                    _owner = RUN_AGENT.get(rid) if (_rej.get('code') == 'E_DUP_ID' and _rej.get('running')) else _aid8
                    _bi = _busy_info(_owner or _aid8)
                    _rej['status_table'] = _bi.pop('status_table')
                    if _rej.get('code') == 'E_BUSY' or (_rej.get('code') == 'E_DUP_ID' and _rej.get('running')):
                        _rej.update({'name': _bi['name'], 'state': _bi['state'], 'step': _bi['step'],
                                     'stage': _bi['stage'], 'busy_agent': _bi['agent'],
                                     'busy_id': _rej.get('busy_id') or _bi['busy_id'],
                                     'busy_task': _bi['busy_task'], 'prev_task': _bi['prev_task'],
                                     'last_code': _bi['last_code']})
                        _rej['error'] += ' 忙碌主任务原文:' + _bi['busy_task'][:160] + ' 阶段:' + (_bi['stage'] or '开工')
                    else:
                        _dr2 = ((load(STATE, {'done': {}}).get('done', {}) or {}).get(rid) or {})
                        _rej.update({'name': _bi['name'], 'state': _bi['state'], 'stage': _bi['stage'],
                                     'busy_agent': _dr2.get('agent') or _aid8,
                                     'busy_task': str(_dr2.get('task') or (_bi['busy_task'] if _bi['busy_id'] == rid else _bi['prev_task']) or ''),
                                     'prev_task': _bi['prev_task'],
                                     'step': len(_dr2.get('steps') or []) if isinstance(_dr2.get('steps'), list) else _bi['step']})
                except Exception: pass
                try: log_event(_aid8, '拒单', _rej['code'] + ' ' + _rej['error'][:200])
                except Exception: pass
                return self.sendj(_rej)
            if _queue_reason:   # SR排队ACK:带原因+全员表,前单完自动跑
                _ack = {'ok': True, 'code': 'OK', 'dispatched': True, 'started': False, 'queued': True, 'state': '排队',
                        'agent': _aid8, 'id': rid, 'task': str(body.get('task', ''))[:120], 'task_chars': _tlen8, 'step': 0,
                        'executor': body.get('executor'), 'auto_executor': bool(_auto_ex), 'browser': _is_browser,
                        'queue_reason': _queue_reason, 'ack_ms': int((time.time() - _t0) * 1000),
                        'msg': '中转已收单排队:' + _queue_reason + ';前单完自动跑,终态经推送/回执'}
                try: _ack['status_table'] = status_table()
                except Exception: pass
                _sr_log(_aid8, "排队ACK id=%s browser=%s 原因=%s" % (rid, _is_browser, _queue_reason))
                try: log_event(_aid8, '派单', '排队ACK id=' + str(rid) + ' ' + _queue_reason)
                except Exception: pass
                return self.sendj(_ack)
            # ACK真回:登记成功立刻回OK,整单后台线程跑,终态走push_event/回执
            threading.Thread(target=_run_dispatch, args=(dict(body), rid, _is_browser), daemon=True, name='run-' + str(rid)[:40]).start()
            _ack = {'ok': True, 'code': 'OK', 'dispatched': True, 'started': True, 'state': '忙', 'agent': _aid8, 'id': rid,
                    'task': str(body.get('task', ''))[:120], 'task_chars': _tlen8, 'step': 0, 'executor': body.get('executor'),
                    'auto_executor': bool(_auto_ex), 'browser': _is_browser, 'ack_ms': int((time.time() - _t0) * 1000),
                    'msg': '中转已收单并派给' + str(_aid8) + ',已开工;终态经推送/回执'}
            try: _ack['status_table'] = status_table()
            except Exception: pass
            try: log_event(_aid8, '派单', 'ACK OK id=' + str(rid) + ' ack_ms=' + str(_ack['ack_ms']))
            except Exception: pass
            return self.sendj(_ack)
        else:
            self.sendj({'ok': False}, 404)

if __name__ == '__main__':
    if not os.path.exists(CFG):
        save(CFG, default_cfg())
    try:
        ensure_work_dirs(load_cfg())
    except Exception as e:
        print('work dirs ensure failed', e, flush=True)
    try:  # P0重启检查点:残留RUNNING标INTERRUPTED_BY_RESTART + live灌回,不误报完成不重放
        _n,_rec = recover_from_restart()
        print('checkpoint recovered',_n,'boot',BOOT_ID,flush=True)
        if _n:
            threading.Thread(target=auto_resume_interrupted, args=(0.5,), daemon=True).start()  # a08:重启后同id自动续派
            print('auto_resume started for',_n,'task(s)',flush=True)
    except Exception as e:
        traceback.print_exc(); print('checkpoint recover failed',e,flush=True)
    print('local-agent v5 http://127.0.0.1:8488 boot', BOOT_ID, flush=True)
    _Srv=type('_Srv',(ThreadingHTTPServer,),{'allow_reuse_address':False})  # SINGLE-8488 防多实例同绑耗套接字
    _Srv(('127.0.0.1',8488),H).serve_forever()
