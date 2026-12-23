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
