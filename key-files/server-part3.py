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
