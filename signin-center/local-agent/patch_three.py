import hashlib, os, shutil, sys
P=r'D:\签到中心\local-agent\server.py'
s=open(P,encoding='utf-8').read()
orig=s
def rep(old,new,cnt=1):
    global s
    assert old in s, 'anchor missing: '+old[:120]
    s=s.replace(old,new,cnt)

# 1) serial browser lock + owner registry (memory only)
rep("RUNNING=set()\n",
"""RUNNING=set()
# 串行浏览器锁(三方案2026-12-22):同一执行器浏览器操作原子串行,防多号抢标签/串页;等待工具只在每次探针时短持锁,不堵并行问不同站
BROWSER_LOCK=threading.RLock()
BROWSER_OWNER={}  # (executor,tabId/host) -> {aid,tool,ts}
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
""")

# 2) skill: event wait rule
rep('"snapshot单步<=1次,同页连2次无变化就停。单任务<=20步。"',
    '"问网页AI:发送一次后只调wait_for_ai_response等回复(后端事件/静默等待,等待期模型不轮询),禁连环snapshot、禁sleep/ping睡觉等;snapshot总<=2次(发前1+完成后验1),wait回COMPLETED才读正文,TIMEOUT/STOPPED不算完成。"'
    '"snapshot单步<=1次,同页连2次无变化就停。单任务<=20步。"')

# 3) tool definition
rep('''    {"type": "function", "function": {"name": "sysinfo", "description": "目标执行器系统信息",''',
'''    {"type": "function", "function": {"name": "wait_for_ai_response",
        "description": "等网页AI回复完成(事件/静默等待,后端自己探针,等待期不回调模型):发送后调一次,回status=COMPLETED/TIMEOUT/GENERATING+waited_ms/polls/text_len/tabId/title/url;禁连环snapshot/sleep等回复。tabId或url二选一,不填用当前标签",
        "parameters": {"type": "object", "properties": {"tabId": {"type": "integer"}, "url": {"type": "string"},
                        "timeout_ms": {"type": "integer"}, "quiet_ms": {"type": "integer"}, "baseline_len": {"type": "integer"}}}}},
    {"type": "function", "function": {"name": "sysinfo", "description": "目标执行器系统信息",''')

# 4) wait implementation + serial lock in run_tool: insert helpers before run_tool
helpers = '''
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
    quiet_ms=max(500,min(int(args.get('quiet_ms') or 2000),10000))
    baseline=int(args.get('baseline_len') or 0)
    tab_id=args.get('tabId') or args.get('tab_id')
    url=args.get('url') or ''
    with BROWSER_LOCK:
        tr=route_tool({'kind':'browser','tool':'tabs','args':{}},executor,timeout=30)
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
          "const gen=btns.some(x=>/^(Stop|Stop generating|停止|停止生成|Stop response)$/i.test(x));"
          "const copy=btns.filter(x=>/copy|复制/i.test(x)).length;"
          "return JSON.stringify({text_len:t.length,generating:gen,copy_buttons:copy,title:document.title,url:location.href,tail:t.slice(-160)});})()")
    t0=time.time(); polls=0; last_len=-1; stable_since=None; seen_gen=False; last={}
    while True:
        with BROWSER_LOCK:  # 探针短持锁串行,等待间隔放锁给别的号并行
            BROWSER_OWNER[(str(executor),str(tab_id))]={'aid':aid,'tool':'wait_for_ai_response','ts':time.strftime('%H:%M:%S')}
            try: last=_eval_page(executor,tab_id,expr) or {}
            except Exception as e: last={'error':str(e)[:200]}
        polls+=1
        now=time.time(); waited=int((now-t0)*1000)
        ln=int(last.get('text_len') or 0); gen=bool(last.get('generating'))
        if gen: seen_gen=True
        if ln!=last_len:
            last_len=ln; stable_since=now
        quiet_for=int((now-(stable_since or now))*1000)
        done=(not gen) and ln>max(200,baseline) and quiet_for>=quiet_ms and (seen_gen or polls>=2)
        if done:
            return {'ok':True,'code':'OK','status':'COMPLETED','tabId':tab_id,'title':last.get('title') or tab.get('title'),
                    'url':last.get('url') or tab.get('url'),'waited_ms':waited,'polls':polls,'snapshot_calls':0,
                    'model_calls_during_wait':0,'text_len':ln,'quiet_ms':quiet_for,'seen_generating':seen_gen,
                    'copy_buttons':last.get('copy_buttons'),'browser_owner':aid}
        if waited>=timeout_ms:
            return {'ok':False,'code':'E2001','status':'TIMEOUT' if not gen else 'GENERATING','tabId':tab_id,
                    'title':last.get('title') or tab.get('title'),'url':last.get('url') or tab.get('url'),
                    'waited_ms':waited,'polls':polls,'snapshot_calls':0,'model_calls_during_wait':0,
                    'text_len':ln,'generating':gen,'error':'wait timeout, not completed'}
        time.sleep(1)

'''
rep("\ndef run_tool(name, args, aid, executor):\n", "\n"+helpers+"def run_tool(name, args, aid, executor):\n")

# run_tool: wait tool + serial lock around browser ops
rep("""    if name == 'pull_file':
        return pull_file(args if isinstance(args, dict) else {}, aid, executor)""",
"""    if name == 'pull_file':
        return pull_file(args if isinstance(args, dict) else {}, aid, executor)
    if name == 'wait_for_ai_response':
        return wait_for_ai_response(args if isinstance(args, dict) else {}, aid, executor)""")

rep("""        r = route_tool(TOOL_CMD[name](args), _ex, timeout=180)""",
"""        _is_browser = name.startswith('browser_') or (name=='hub_cmd' and args.get('kind')=='browser')
        if _is_browser:
            _lw=time.time()
            with BROWSER_LOCK:
                _wait_ms=int((time.time()-_lw)*1000)
                BROWSER_OWNER[_browser_key(_ex,args,name)]={'aid':aid,'tool':name,'ts':time.strftime('%H:%M:%S')}
                r = route_tool(TOOL_CMD[name](args), _ex, timeout=180)
            if isinstance(r,dict):
                r['browser_lock_wait_ms']=_wait_ms; r['browser_owner']=aid
        else:
            r = route_tool(TOOL_CMD[name](args), _ex, timeout=180)""")
# goto reuse path also serial + owner
rep("""                    r = route_tool({'kind':'browser','tool':'goto','args':{'url':_url,'tabId':_pick['id']}}, _ex, timeout=180)
                    if isinstance(r, dict):
                        r['reused_tab'] = True; r['tab_count_before'] = len(_tabs)""",
"""                    with BROWSER_LOCK:
                        BROWSER_OWNER[(str(_ex),str(_pick['id']))]={'aid':aid,'tool':name,'ts':time.strftime('%H:%M:%S')}
                        r = route_tool({'kind':'browser','tool':'goto','args':{'url':_url,'tabId':_pick['id']}}, _ex, timeout=180)
                    if isinstance(r, dict):
                        r['reused_tab'] = True; r['tab_count_before'] = len(_tabs); r['browser_owner']=aid""")

# 5) window/session/task separation
rep("""        _sess = str(session or '').strip()
        eff_session = rid if _sess in ('new','新窗口','new_window') else (_sess or 'default')
        skey = aid + ':' + executor + ':' + eff_session
        is_new = skey not in sess or not sess[skey].get('history')
        if skey not in sess:
            sess[skey] = {'conv': str(uuid.uuid4()), 'history': [], 'skills_hash': SKILLS_HASH}
            save(STATE, st)
        conv, history = sess[skey]['conv'], sess[skey]['history']""",
"""        _sess = str(session or '').strip()
        eff_session = rid if _sess in ('new','新窗口','new_window') else (_sess or 'default')
        # 窗口与会话分离(三方案2026-12-22):window_key=号+执行器+provider+model(长期窗口,复用);
        # conversation_key=window+session(聊天会话,污染/新任务只换会话不换窗口);task_key=conversation+rid(任务记忆不混)
        agent_key = aid + ':' + executor + ':' + pid + ':' + mid
        window_key = agent_key
        windows = st.setdefault('windows', {})
        if window_key not in windows:
            windows[window_key] = {'window_id': str(uuid.uuid4()), 'agent_key': agent_key,
                                   'aid': aid, 'executor': executor, 'provider': pid, 'model': mid}
        window_id = windows[window_key]['window_id']
        conversation_key = window_key + ':' + eff_session
        task_key = conversation_key + ':' + str(rid)
        skey = aid + ':' + executor + ':' + eff_session  # 兼容旧state键
        is_new = skey not in sess or not sess[skey].get('history')
        if skey not in sess:
            sess[skey] = {'conv': str(uuid.uuid4()), 'history': [], 'skills_hash': SKILLS_HASH}
        sess[skey].update({'window_key':window_key,'window_id':window_id,'conversation_key':conversation_key,
                           'agent_key':agent_key,'provider':pid,'model':mid,'executor':executor,
                           'task_state':{'task_id':rid,'task_key':task_key,'goal':str(task)[:300],'agent_id':aid,
                                         'executor_id':executor,'window_id':window_id,'status':'RUNNING',
                                         'current_step':0,'next_action':'run'}})
        save(STATE, st)
        conv, history = sess[skey]['conv'], sess[skey]['history']""")

rep("""            'history_msgs': len(msgs), 'est_tokens': est_tokens(msgs),""",
"""            'history_msgs': len(msgs), 'est_tokens': est_tokens(msgs),
            'window_key': window_key, 'window_id': window_id, 'conversation_key': conversation_key, 'task_key': task_key,""")

# task_state completed on success
rep("""                st['sessions'][skey]['history'] = msgs
                st['sessions'][skey]['skills_hash'] = SKILLS_HASH
                save(STATE, st)""",
"""                st['sessions'][skey]['history'] = msgs
                st['sessions'][skey]['skills_hash'] = SKILLS_HASH
                _ts=st['sessions'][skey].setdefault('task_state',{})
                _ts.update({'status':'COMPLETED','current_step':len(steps),'next_action':'none'})
                save(STATE, st)""")

assert 'agent.log' not in s or s.count('agent.log')==orig.count('agent.log'), 'agent.log refs changed'
compile(s,P,'exec')
bak=P+'.bak-three-20261222'
if not os.path.exists(bak): shutil.copy2(P,bak)
open(P,'w',encoding='utf-8').write(s)
print('patched',len(s.encode()),hashlib.md5(s.encode()).hexdigest(),'bak',bak)
print('agent.log refs',s.count('agent.log'),'wait_tool',s.count('wait_for_ai_response'),'browser_lock',s.count('BROWSER_LOCK'))
