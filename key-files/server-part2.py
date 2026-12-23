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
