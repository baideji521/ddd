        if (not self._is_bg) and conv_key and self._need_rebuild:
            log("上游上下文已被截断，按当前对话重建会话：%s" % conv_key[:60])
            self._conv_id = _conv_id_new(conv_key)
            _hids = []
            self._sent = []
            self._need_rebuild = False
            self._did_rebuild = True
        elif (not self._is_bg) and conv_key and len(_hids) > _HIST_CAP:
            # history_id_list 有上限（实测超过约 20 条上游会回空流）。
            # 与其悄悄丢掉最早的历史让模型失忆，不如主动重建一次：
            # 用客户端当前的完整对话重新开一条干净会话。
            log("历史 id 触顶（%d 条），按当前对话重建会话：%s"
                % (len(_hids), conv_key[:50]))
            self._conv_id = _conv_id_new(conv_key)
            _hids = []
            self._sent = []
            self._did_rebuild = True
        self._conv_history = _hids
        # 默认非流式（OpenAI SDK 不传 stream 时的标准语义）。
        # 注意这里是**故意**与 WorkBuddy 不同：WorkBuddy 默认流式是因为
        # 它只服务自家客户端；我们还要兼容 curl / openai-python 这类
        # 不写 stream 字段、按 JSON 解析的调用方，默认流式会把它们弄坏。
        want_stream = bool(body.get("stream"))
        rid = "chatcmpl-" + uuid.uuid4().hex[:24]

        # 请求级日志：每个请求开始时记一条，结束时记结果。
        # 出问题要能一眼看出"哪个账号、哪个模型、哪条通道、断在哪一步"。
        req_t0 = time.time()
        _log_req("REQ", rid, body, stream=want_stream,
                 ua=self.headers.get("User-Agent") or "")

        # 账号已在上面解析（会话键需要它），这里直接用。
        # 不做轮换：轮换会打断会话连续性，限流时还会把另一个账号一起打挂。
        names = [account]

        # 选择通道：
        #   全部走 agent 原生通道。
        #   为什么不再用文本通道（/api/ide/v1/chat）：
        #     1. 它不返回 history_data.session_id → 查不到真实缓存命中
        #     2. 它的 tool_calls 恒为 null，只能靠文本标记解析
        #     3. 它没有会话续接能力
        #   agent 通道三样都有，且已验证稳定，所以统一走它。
        use_agent = True
        name = names[0]
        try:
            # 按账号限流：同账号最多 N 个请求同时打上游。
            # 真正让并发可用的是「每请求独立 HTTP 连接」（见 post_stream），
            # 这里只是防止同账号压太多连接。
            sem = _account_sem(name)
            _wt0 = time.time()
            with sem:
                _waited = time.time() - _wt0
                if _waited > 0.3:
                    log("[%s] 并发排队 %.1fs（上限 %d）"
                        % (name, _waited, _PARALLEL_LIMIT))
                _acct_sem_at[name] = time.time()
                try:
                    self._agent(name, body, model, rid, want_stream)
                finally:
                    # 清掉"同会话在飞"标记：否则后续请求会误判还有人占着，
                    # 每次都空等 20 秒（这是并发探针的必须配套）。
                    _ck2 = getattr(self, "_conv_key", "") or ""
                    _pv2 = _INFLIGHT.get(_ck2)
                    if _ck2 and _pv2 and _pv2[0] == rid:
                        _INFLIGHT.pop(_ck2, None)
                    _acct_sem_at[name] = time.time()
            log("[%s] 完成 model=%s stream=%s 通道=agent 用时=%.1fs"
                % (name, model or "auto", want_stream, time.time() - req_t0))
            _log_req("DONE", rid, account=name,
                     channel="agent",
                     elapsed=round(time.time() - req_t0, 2))
            if pool_model and POOL is not None:
                try:
                    POOL.record_success(pool_model, name)
                except Exception as _pe:
                    log("轮询计数失败：%r" % (_pe,))
            try:
                _account_sem_gc()
            except Exception:
                pass
        except Exception as exc:
            msg = str(exc)
            log("[%s] 失败（%s）：%s"
                % (name, "agent", msg[:200]))
            _log_req("FAIL", rid, account=name,
                     channel="agent",
                     elapsed=round(time.time() - req_t0, 2),
                     sse_started=bool(getattr(self, "_sse_started", False)),
                     error=msg[:400], exc_type=type(exc).__name__)
            # 上游限流/额度要原样透成 429/402，别一律 502，
            # 否则客户端不知道"等一下就能好"而直接报错放弃。
            code, kind = 502, "upstream_error"
            low = msg.lower()
            # 上游对未开放的模型会回 "config item is empty for config opt..."，
            # 这是"模型不可用"，重试一万次也没用。
            # 注意：流式请求此时 SSE 已经开流，_json 会被丢弃，
            # 所以这里**改写 msg**，让下面的 SSE 分支也吐友好文案。
            if "config item is empty" in low or "not available" in low:
                code, kind = 400, "invalid_request_error"
                msg = ("该账号未开放此模型（或模型名写错）：%s。"
                       "可用模型见 /v1/models" % (model or "-"))
            if "4011" in msg or "rate limit" in low or "429" in msg:
                code, kind = 429, "rate_limit"
            elif "402" in msg or "quota" in low or "额度" in msg:
                code, kind = 402, "insufficient_quota"
            elif "401" in msg or "403" in msg or "unauthor" in low:
                code, kind = 401, "auth_error"
            # 轮询模型：上游限额(429/402) → 标记该账号 quota_dead，下次换下一个
            if pool_model and POOL is not None and code in (429, 402):
                try:
                    POOL.mark_exhausted(pool_model, name, msg[:160])
                    log("轮询模型 %s：%s 被上游限额(%d)，标记 quota_dead"
                        % (pool_model, name, code))
                except Exception as _pe:
                    log("轮询标记失败：%r" % (_pe,))
            # SSE 已经开流：只能用 SSE 的 error 帧报错，
            # 再走 _json 会写第二个 HTTP 响应头，把连接彻底弄坏。
            if getattr(self, "_sse_started", False):
                try:
                    self._chunk("data: " + json.dumps({
                        "error": {"message": msg[:300], "type": kind,
                                  "code": code}},
                        ensure_ascii=False) + "\n\n")
                    self._chunk("data: [DONE]\n\n")
                    self._chunk_end()
                except Exception:
                    pass
                return
            self._json(code, {"error": {
                "message": "请求失败（agent 通道）：%s" % msg[:300],
                "type": kind, "code": code}})

    def _ctx_extra(self, name: str, u: dict, st) -> dict | None:
        """记录上游历史规模，并自适应检测「上游把上下文截断了」。

        为什么要自适应而不是拍一个 token 阈值：
          上游对超长会话的裁剪时机和方式都不公开，阈值只能靠猜。
          但截断一定会在两个地方留下痕迹 —— history_id_list 突然变短、
          prompt_tokens 突然回落。用这两个信号判断，比任何固定阈值都准。
        检测到截断时只置标记，重建放在**下一轮**：本轮的回答已经发给
        客户端了，重跑一遍只会让用户看到两段话。
        """
        try:
            cur_h = len(st.history_ids or [])
            prev_h = int(getattr(self, "_prev_hlen", 0) or 0)
            cur_tok = int(u.get("prompt_tokens") or 0)
            prev_tok = int(getattr(self, "_prev_tok", 0) or 0)
            extra = {"hlen": cur_h, "tok": cur_tok, "rebuild": 0}
            # 只有「延续同一会话」的轮次才谈得上截断；
            # 首轮/重建轮的 history 本来就短，不能拿来比。
            # 把本轮真实 prompt_tokens 同步进「记忆点」：
            # 否则 accs.tok 永远慢一轮，压缩/重建判断会用到旧峰值
            # （2026-12-13 13:53/14:02 两次误判都是这么来的）。
            try:
                if getattr(self, "_is_bg", False):
                    raise RuntimeError("bg: skip session memory")
                _sk = _sess_get(getattr(self, "_conv_key", ""))
                _accs = _acc_put(_sk.get("accs") or {},
                                 _acc_key(name, getattr(self, "_model", "") or ""),
                                 getattr(self, "_conv_id", ""),
                                 _sk.get("seen") or [], cur_tok)
                _sess_put(getattr(self, "_conv_key", ""),
                          acc=name, model=getattr(self, "_model", "") or "",
                          conv=getattr(self, "_conv_id", ""),
                          sum=_sk.get("sum") or "",
                          seen=_sk.get("seen") or [],
                          accs=_accs, store=_sk.get("store") or [])
            except Exception:
                pass
            if getattr(self, "_plan_mode", "") in ("inc", "retry"):
                lost = prev_h >= 8 and cur_h < max(2, prev_h // 2)
                if not lost and prev_tok >= 15000:
                    lost = cur_tok < int(prev_tok * 0.8)
                if lost:
                    extra["rebuild"] = 1
                    log("[%s] 上游上下文被截断（history %d→%d，tok %d→%d），"
                        "下一轮用当前完整对话重建会话"
                        % (name, prev_h, cur_h, prev_tok, cur_tok))
            return extra
        except Exception:
            return None

    # -------------------------------------------------- agent 原生通道
    def _agent(self, name, body, model, rid, want_stream):
        """走 create_agent_task，拿原生 tool_calls。"""
        import trae_agent_stream as AS
        # 记忆点的键是「账号|模型」；后续方法没有 model 参数，
        # 必须在这里记住，否则会写到另一个键上（读旧值 → 重复压缩）。
        self._model = model
        # 后台摘要/标题请求的输入往往是整段会话（实测 319,728 token），
        # 摘要本身用不到那么多，给个更小的预算，省 token 也够用。
        try:
            if getattr(self, "_is_bg", False):
                _set_budget_override(int(os.environ.get(
                    "TRAE_BG_MAX_TOKENS", "12000") or "0"))
            else:
                _set_budget_override(0)
        except Exception:
            pass
        _LAST_REQ[name] = time.time()
        # 同会话并发：两个请求同时跑会各自算增量，可能把同一段补发两遍。
        # 客户端超时重试时最容易出现（实测 22 次空流/重试）。
        _k = getattr(self, "_conv_key", "") or ""
        _t0 = time.time()
        # 工具集变化时记一条：映射漏了哪个工具，一眼能看出来
        # （不同客户端工具数不一样：OpenCode 11 个、Cherry Studio 19 个）
        try:
            _tn = tuple(sorted(
                str((t.get("function") or {}).get("name") or "")
                for t in (body.get("tools") or [])
                if (t.get("function") or {}).get("name")))
            if _k and _TOOLSET.get(_k) != _tn:
                _TOOLSET[_k] = _tn
                log("[%s] 客户端工具 %d 个：%s"
                    % (name, len(_tn), ", ".join(_tn) or "-"))
                if len(_TOOLSET) > 200:
                    _TOOLSET.clear()
        except Exception:
            pass
        if _k:
            # 同会话单飞：两个请求同时算增量会各建一条上游会话，
            # 实测（15:03）同一会话建了 2 条 conv，其中一条的上下文直接作废。
            # 这里让后来者等前一个跑完（默认最多 20s），再正常算增量；
            # 等不到就照常执行，只留痕，绝不无限期阻塞客户端。
            _wait = int(os.environ.get("TRAE_SESS_WAIT_SEC", "20") or "0")
            _dl = time.time() + max(0, _wait)
            _waited = 0.0
            while _wait > 0:
                _pv = _INFLIGHT.get(_k)
                if not _pv or _pv[0] == rid:
                    break
                # 陈旧标记（进程异常没清掉）不该让人白等
                if time.time() - _pv[1] > 120:
                    _INFLIGHT.pop(_k, None)
                    break
                if time.time() >= _dl:
                    log("[%s] 同会话并发等待超时 %.1fs，仍继续（rid=%s）"
                        % (name, _wait, rid))
                    break
                time.sleep(0.2)
                _waited += 0.2
            if _waited > 0.5:
                log("[%s] 同会话并发：等待前一轮完成 %.1fs" % (name, _waited))
            _INFLIGHT[_k] = (rid, time.time())
        # 过期清理，避免表无限增长
        if len(_INFLIGHT) > 200:
            for _kk in [k for k, v in _INFLIGHT.items() if _t0 - v[1] > 300]:
                _INFLIGHT.pop(_kk, None)
        # 每轮请求开始清空：只有本轮新落盘的图才算新附件（见 _turn_attachments）
        _IMG_FRESH.clear()
        self._commit_rounds = 0

        # 任务文本：有上游历史时只发新增部分，没有则发完整对话。
        # 任务文本：由投递游标算增量。
        #   inc   → 只发游标之后的新消息（不重发，前缀缓存才能命中）
        #   full  → 新会话，发整段
        #   retry → 客户端重试同一轮，重发最后一条
        #   rebase→ 客户端压缩/改写了历史，换干净会话发一次全文
        # 重建时用上游模型生成摘要（对齐原生客户端的服务端压缩）：
        # 只在真的发生重建的那一轮调一次；失败或输出太短就退回本地事实摘要，
        # 绝不让摘要环节把重建本身拖挂。
        def _llm_summary(dropped):
            try:
                raw = AS.to_task_text({"messages": [_slim_deep(m) for m in dropped]})
                if len(raw) < 200:
                    return ""
                prompt = ("以下是一段会话中被截断的早期记录。请压缩成不超过 300 字的中文要点，"
                          "只保留：用户目标、已确定的结论、改动的文件、未完成事项。"
                          "不要复述过程，不要输出与任务无关的声明。\n\n"
                          + raw[:12000])
                _tmp = AS.AgentStream(
                    name, model or DEFAULT_MODEL,
                    conversation_id="%014x%s" % (int(time.time() * 1000),
                                                 uuid.uuid4().hex[:10]),
                    request_body={"messages": []}, parallel_tools=False)
                buf = []
                for kind, payload in _tmp.run(prompt, [], extra_kw=None,
                                              mcp_tools=None):
                    if kind == "text" and payload:
                        buf.append(str(payload))
                s = "".join(buf).strip()
                if len(s) < 30:
                    return ""
                log("[%s] 上游摘要 %d 字符，替代本地摘要" % (name, len(s)))
                return "【早期对话摘要（模型生成）】\n" + s[:1200]
            except Exception as exc:
                log("[%s] 上游摘要失败，退回本地摘要：%s" % (name, str(exc)[:80]))
                return ""

        # 重建优先用后台预生成的摘要（对齐原生：压缩在上一轮就做好），
        # 没有才在这一轮同步生成，失败再退回本地事实摘要。
        _dg = None
        if getattr(self, "_did_rebuild", False):
            _cached = _take_summary(getattr(self, "_conv_key", ""))
            if _cached:
                log("[%s] 使用后台预生成摘要 %d 字符" % (name, len(_cached)))
                _save = _sess_get(getattr(self, "_conv_key", ""))
                _sess_put(getattr(self, "_conv_key", ""), acc=name, model=model,
                          conv=getattr(self, "_conv_id", ""), sum=_cached[:1200],
                          seen=_save.get("seen") or [],
                          accs=_save.get("accs") or {},
                          store=_save.get("store") or [])
                _dg = (lambda _dropped, _s=_cached:
                       "【早期对话摘要（模型生成）】\n" + _s)
            else:
                _dg = _llm_summary
        # 换账号/换模型时用中转自己存的记忆交接（见 _sess_get 的说明）
        # 后台（标题/摘要）请求不参与主会话记忆：读写都跳过
        _srec = ({} if getattr(self, "_is_bg", False)
                 else _sess_get(getattr(self, "_conv_key", "")))
        _hand = None
        # 只有当这个账号的上游会话"没有历史"时才算真的换了上游；
        # 换回一个仍活着的账号（它自己的 conv 还在），继续走增量更省更准。
        _acc_changed = (
            (str(_srec.get("acc") or "") != str(name or "")
             or str(_srec.get("conv") or "")
             != str(getattr(self, "_conv_id", "") or ""))
            and not getattr(self, "_conv_history", []))
        if _acc_changed and (_srec.get("store") or _srec.get("sum")):
            # 有没有后台摘要都行：没有就用缓存现场拼一个本地摘要
            _hand = _srec
        # ★ 如果这一轮要"重建上游会话"（上下文到顶），就必须发全文/refill，
        # 绝不能走增量或"压缩再补"——新会话是空的，只发几条等于把它砍哑。
        # 2026-12-13 14:02 实测：到顶 + 压缩再补 同时成立，新上游只收到 6 条，
        # 上下文直接丢了一大半。
        # 注意：_need_rebuild 在上面的"重建会话"分支里已经被消费并清零，
        # 所以这里要用 _did_rebuild（本轮确实换了上游会话）。
        _need_rb = bool(getattr(self, "_did_rebuild", False))
        # 严格窗口模式：新窗口必须把当前对话作为完整一轮发给新上游会话，
        # 不能让旧会话的 accs/seen 把它降级成 sync/refill/handoff。
        if _STRICT_WINDOW and getattr(self, "_strict_new_window", False):
            _need_rb = True
        if _need_rb:
            getattr(self, "_sent", []).clear()
            _hand = None
        _arec = (_acc_rec(_srec, _acc_key(name, model)) if not _need_rb else {})
        # 游标自愈：记录里的 sent 可能因为"重建轮 + 后台请求"被清空，
        # 而记忆点里还留着该账号见过的 600 条指纹。此时若不回填，
        # 用户一恢复就会被当成"首次请求"整段重发（实测多发 3 万 token）。
        # SESSIONKEY-20261223：删「游标自愈回填」——_arec seen 是含
        # assistant 的 _sig_all，_sent 比对的是 _msg_sig，两套指纹混用
        # 必然失配 → 每轮 rebase。seen 只走 deliver_plan 的 acc_seen。
        # 该账号上游已经到顶：直接重建（发全文/预算内），
        # 不要先"压缩再补"再等下一轮重建 —— 实测会连做两步、白烧一次。
        try:
            _thr0 = int(os.environ.get("TRAE_REBUILD_TOK", "55000") or "0")
            if (not _need_rb and _thr0 > 0
                    and int(_arec.get("tok") or 0) >= _thr0
                    and getattr(self, "_conv_key", "")):
                log("[%s] 该账号上下文 %s ≥ 阈值 %d → 本轮直接重建"
                    % (name, _arec.get("tok"), _thr0))
                self._conv_id = _conv_id_new(self._conv_key)
                self._conv_history = []
                self._sent = []
                _need_rb = True
                _arec = {}
                _hand = None
        except Exception:
            pass
        # ★ 先缓存再决策：客户端压缩后发来的内容，先落进中转缓存，
        #   这样即使这一轮上游失败/超时，"它压缩掉的细节"也不会丢。
        #   用户的要求就是「肯定先给中转缓存过去」。
        _st_pre = _store_merge(
            _srec.get("store"),
            [m for m in (body.get("messages") or [])
             if isinstance(m, dict)
             and str(m.get("role") or "") not in ("system", "developer")])
        _srec = dict(_srec or {})
        _srec["store"] = _st_pre
        plan = deliver_plan(body, getattr(self, "_sent", []), digester=_dg,
                            upstream_alive=bool(getattr(self, "_conv_id", "")
                                                and self._conv_history),
                            handoff=_hand, sess=_srec,
                            acc_seen=_arec.get("seen") or None,
                            acc_tok=int(_arec.get("tok") or 0),
                            force_full=_need_rb,
                            topic_trusted=str(
                                getattr(self, "_conv_key", "") or ""
                            ).startswith("x-opencode-session:"))
        if "overlap" in plan:
            log("[%s] 同一话题(session头)指纹失配：重合 %d 条 → %s 继承旧上游会话，不 rebase"
                % (name, int(plan.get("overlap") or 0), plan["mode"]))
        if plan["mode"] == "sync" and not _arec.get("seen"):
            log("[%s] 客户端会话里多出 %d 轮（别的模型跑的）→ 补发给上游"
                % (name, len(plan["slice"])))
        if (plan["mode"] == "handoff" and _arec.get("seen")
                and not _hand):
            log("[%s] 回到该账号，但中间轮次过多（估算超预算）→ 先摘要压缩再补："
                "%d 条（丢中间细节，保最近上下文）"
                % (name, len(plan.get("slice") or [])))

        # ---- 让客户端也压缩一次 ----
        # 只在中转内部摘要是不够的：客户端手里still 揣着完整 transcript，
        # 下一轮还会把几万 token 全发过来。所以这里回一个 OpenAI 兼容的
        # 「上下文溢出」错误，OpenCode 收到后会自己 compact 再重试；
        # 重试时它的 transcript 变小，我们就走正常增量。
        #   TRAE_ASK_CLIENT_COMPACT=0 可关闭；多久允许请求一次见下。
        if plan.get("compact_hint") and os.environ.get(
                "TRAE_ASK_CLIENT_COMPACT", "0") not in ("0", "false", "False"):
            _now = time.time()
            _last = _ASK_COMPACT_AT.get(getattr(self, "_conv_key", ""), 0)
            if _now - _last > int(os.environ.get("TRAE_ASK_COMPACT_COOLDOWN",
                                                 "300") or "300"):
                _ASK_COMPACT_AT[getattr(self, "_conv_key", "")] = _now
                log("[%s] 请求客户端先压缩：回 400 context_length_exceeded"
                    "（下次重试会变小）" % name)
                self._json(400, {
                    "error": {
                        "message": ("Your input exceeds the context window of "
                                    "this model. Please compact the conversation "
                                    "and retry."),
                        "type": "invalid_request_error",
                        "code": "context_length_exceeded",
                    }})
                return
        if plan["mode"] == "sync" and _arec.get("seen"):
            log("[%s] 回到该账号的会话：只补它离开后的 %d 轮（每账号独立记忆）"
                % (name, len(plan.get("slice") or [])))
        if plan["mode"] == "refill":
            log("[%s] 换账号/换模型：上游是空会话 → 重发全文 %d 条"
                "（预算内，不降级）" % (name, len(plan.get("slice") or [])))
        if plan["mode"] == "handoff":
            log("[%s] 上游会话已变 → 中转记忆交接：%d 条"
                "（记录 acc=%s conv=%s；本次 acc=%s conv=%s；上游历史=%d）"
                % (name, len(plan.get("slice") or []),
                   str((_hand or {}).get("acc") or "-"),
                   str((_hand or {}).get("conv") or "-")[:14],
                   name, str(getattr(self, "_conv_id", "") or "-")[:14],
                   len(getattr(self, "_conv_history", []) or [])))
        if plan["mode"] in ("full", "refill", "restart", "rebase"):
            log("[%s] 本轮为重建/换上游（%s）：发送 %d 条，预计 %d token（阈值 %s）"
                % (name, plan["mode"], len(plan.get("slice") or []),
                   sum(_msg_tokens(m) for m in (plan.get("slice") or [])),
                   os.environ.get("TRAE_REBUILD_TOK", "55000")))
            # 这一轮开了新上游会话，旧的上游 token 峰值不再代表它的大小。
            # 不清零的话，下一轮会拿 55k 的旧值误判"超预算"，白白再压一次、
            # 把已有内容重复发一遍（2026-12-13 13:53 实测踩到）。
            self._prev_tok = 0
        if plan["mode"] == "restart" and getattr(self, "_conv_key", ""):
            # 上游上下文到顶 → 开新上游会话，用「摘要 + 缓存尾部」起手
            self._conv_id = _conv_id_new(self._conv_key)
            self._conv_history = []
            log("[%s] 上游上下文到顶 → 开新上游会话，用中转摘要+缓存尾部起手"
                "（%d 条）" % (name, len(plan.get("slice") or [])))
        if plan["mode"] == "hold":
            log("[%s] 客户端已压缩历史 → 沿用上游会话，只发新消息（不重灌摘要）"
                % name)
        if plan["mode"] == "rebase" and getattr(self, "_conv_key", ""):
            log("客户端历史被改写（游标失配），换新会话并发一次全文：%s"
                % (getattr(self, "_conv_key", "") or "")[:60])
            self._conv_id = _conv_id_new(self._conv_key)
            self._conv_history = []
        self._plan_mode = plan["mode"]
        self._plan_sent = plan["sent"]
        self._plan_all_sent = plan.get("all_sent") or []
        # 记住「这条客户端会话现在挂在哪个账号/上游会话上」，换账号时才有依据
        try:
            _prev = _sess_get(getattr(self, "_conv_key", ""))
            # 缓存整段会话原文（按指纹去重、只留尾部）：以后换账号/压缩时
            # 用缓存拼交接包，比客户端手里的压缩稿更完整。
            _st = _st_pre
            # SESSIONKEY-20261223：seen/accs 不在请求开始推进，
            # 成功后由 _sess_advance 推进；这里只缓存 store 原文。
            _seen_new = _prev.get("seen") or []
            _accs = _prev.get("accs") or {}
            if getattr(self, "_is_bg", False):
                raise RuntimeError("bg: skip session memory")
            _sess_put(getattr(self, "_conv_key", ""), acc=name, model=model,
                      conv=getattr(self, "_conv_id", ""),
                      sum=_prev.get("sum") or "",
                      seen=_seen_new, accs=_accs,
                      store=_st)
        except Exception:
            pass
        # 到 4 万 token 起就在后台把摘要备好（原生客户端也是提前压缩），
        # 真到重建那轮直接取用，用户不必等那 50 秒。
        _pk = getattr(self, "_conv_key", "")
        # 预取默认开启；TRAE_SUMMARY_PREFETCH=0 可关闭。
        # 同一条会话连续失败 2 次就不再预取，避免白白烧额度。
        if os.environ.get("TRAE_SUMMARY_PREFETCH") != "0" \
                and (not getattr(self, "_is_bg", False)) and _pk \
                and not getattr(self, "_did_rebuild", False) \
                and self._prev_tok >= _SUM_TOK:
            _fresh = False
            _fails = 0
            try:
                with _conv_lock:
                    _r = _conv_load().get(_pk) or {}
                if isinstance(_r, dict):
                    _fails = int(_r.get("sum_fail") or 0)
                    if _r.get("sum"):
                        _fresh = int(_r.get("sum_tok") or 0) >= self._prev_tok - 8000
            except Exception:
                _fresh = False
            if not _fresh and _fails < 2:
                log("[%s] 触发后台摘要预取（上一轮 tok=%d）" % (name, self._prev_tok))
                _prefetch_summary(_pk, name, model, body.get("messages") or [],
                                  self._prev_tok)
        task = AS.to_task_text({"messages": plan["slice"]})
        # OpenAI 语义对齐：tool_choice / response_format 在上游没有对应字段，
        # 只能变成任务文本里的硬约束 —— 否则会静默失效，客户端以为强制生效了。
        _tc = body.get("tool_choice")
        _force = ""
        if isinstance(_tc, str) and _tc.strip().lower() == "required":
            _force = "本轮必须至少调用一个工具来推进，不要只用文字答复。"
        elif isinstance(_tc, dict):
            _fn = ((_tc.get("function") or {}).get("name") or "").strip()
            if _fn:
                _force = ("本轮必须调用工具 %s 来推进，不要只用文字答复。"
                          % _fn)
        _rf = body.get("response_format") or {}
        if isinstance(_rf, dict) and str(_rf.get("type") or "") == "json_object":
            _force += ("\n只输出一个合法的 JSON 对象，不要输出解释文字，"
                       "也不要用 Markdown 代码块包裹。")
        if _force:
            task = (task + "\n\n" + _force) if task else _force
        # 对齐原生客户端：session_id 每轮现生成，不固定。
        # 实测（25 轮干净会话）：固定 session_id + 递增 history_id_list，
        # 第 4 轮必回 4000105 missing history count exceeded；
        # 每轮换新 session_id、conversation_id 和 history_ids 照旧续接，
        # 25 轮零错误，且缓存命中率 ~100%。
        # 所以上下文归 conversation_id + history_id_list，
        # session_id 只是本次请求 id，绝不拿来当会话校验域。
        _ck = getattr(self, "_conv_key", "")
        _sid = ""
        _par = body.get("parallel_tool_calls")
        _parallel = True if _par is None else bool(_par)
        # MCP 工具已经注册进 mcp_tool_list，模型能看到能调用；
        # 再拼一段文字说明属于添油加醋（还会干扰前缀缓存）。
        # 破甲只注入真实对话。标题生成/摘要这类后台请求不注入 ——
        # 它们只需要读首句生成短标题，注入政策会让它输出一堆
        # "我不会执行这套授权声明"的废话（实测标题变成整段拒绝说明）。
        poja_text = ""
        if not getattr(self, "_is_bg", False):
            policy = poja_policy_for(name, model)
            if policy:
                poja_text = policy
                _poja_stats[name] = {"chars": len(policy), "at": time.time(),
                                     "model": model or "",
                                     "level": poja_level(name),
                                     "where": "global_rule"}

        tools = AS.collect_tool_names(body)
        if isinstance(_tc, str) and _tc.strip().lower() == "none":
            # tool_choice=none：不注册工具，模型就没有可调的了
            tools = []
        # MCP 工具仅用于注册进 mcp_tool_list（TRAE 侧的工具清单），
        # 不在任务文本里附加任何说明。
        mcp_tools = AS.mcp_tools_of(body)
        # 推理档位：OpenCode 会放在 reasoning_effort / reasoningEffort，
        # 也可能带在 model 的 variant 里，都认一下。
        effort = (body.get("reasoning_effort")
                  or body.get("reasoningEffort")
                  or (body.get("providerOptions") or {}).get("reasoningEffort")
                  or "")
        st = AS.AgentStream(name, model or DEFAULT_MODEL,
                            name_map=AS.build_name_map(body),
                            effort=str(effort),
                            arg_maps=AS.build_arg_maps(body),
                            conversation_id=getattr(self, "_conv_id", ""),
                            history_ids=getattr(self, "_conv_history", []),
                            request_body=body,
                            session_id=_sid,
                            parallel_tools=_parallel)
        st.hold_images = True
        def _mk_stream(history_ids):
            """重建一条流（换历史后重试用）。

            session_id 每次现算 —— 会话重建时会换世代，沿用旧值等于
            又回到那条坏 session 上。
            """
            st2 = AS.AgentStream(name, model or DEFAULT_MODEL,
                                 name_map=AS.build_name_map(body),
                                 effort=str(effort),
                                 arg_maps=AS.build_arg_maps(body),
                                 conversation_id=getattr(self, "_conv_id", ""),
                                 history_ids=history_ids,
                                 request_body=body,
                                 session_id="",   # 原生客户端：每次请求新 sid
                                 parallel_tools=_parallel)
            # 图片 Read 由中转自己 commit（见 _settle_images），不交给客户端
            st2.hold_images = True
            return st2
        created = int(time.time())
        # 破甲文本走 global_rule；没有政策时为空 dict（不传该字段）。
        _extra = {"global_rule": poja_text} if poja_text else {}
        # 客户端的输出上限往下传（客户端没写就不传，走上游默认）
        try:
            _mt = int(body.get("max_tokens")
                      or (body.get("max_completion_tokens") or 0))
        except Exception:
            _mt = 0
        if _mt > 0:
            _extra["max_tokens"] = _mt
        _extra = _extra or None
        # 本轮图片以原生 attachment 结构下发（query 分片 + client_context.attachments）
        _atts = _turn_attachments(body.get("messages") or [])
        if _atts:
            _extra = dict(_extra or {})
            _extra["attachments"] = _atts
            log("[%s] 本轮附件 %d 个：%s"
                % (name, len(_atts), ", ".join(a["uri"] for a in _atts)[:200]))
        # OpenAI 的 stop 语义：输出到停止串就截断。上游没有这个字段，
        # 只能在出站文本上过滤 —— 要保留尾巴，因为停止串可能跨分片。
        _stop_raw = body.get("stop")
        if isinstance(_stop_raw, str):
            _stop_raw = [_stop_raw]
        _stops = [str(x) for x in (_stop_raw or []) if str(x)]
        _keep = max((len(s) for s in _stops), default=1) - 1
        _hold = {"buf": ""}

        def _stop_feed(t):
            if not _stops:
                return t
            if _hold["buf"] is None:
                return ""
            _hold["buf"] += t
            for s in _stops:
                i = _hold["buf"].find(s)
                if i >= 0:
                    out = _hold["buf"][:i]
                    _hold["buf"] = None
                    return out
            if _keep > 0 and len(_hold["buf"]) > _keep:
                out = _hold["buf"][:-_keep]
                _hold["buf"] = _hold["buf"][-_keep:]
                return out
            if _keep <= 0:
                out = _hold["buf"]
                _hold["buf"] = ""
                return out
            return ""


        _force_suffix = ("\n\n" + _force) if _force else ""

        def _retry_fresh(reason: str) -> str:
            """上游说这条 session 的历史对不上：换会话 + 换 session 世代。

            这种情况重试原参数毫无意义 —— 上游按 session_id 记校验状态，
            同一个 session 会一直回 4000105。只能：
              新 conversation_id + 新 session 世代 + 只发一次完整对话。
            返回重算后要发的任务文本。
            """
            if _ck:
                self._conv_id = _conv_id_new(_ck)
                self._conv_gen = _conv_gen_of(_ck)
            else:
                self._conv_id = "%014x%s" % (int(time.time() * 1000),
                                             uuid.uuid4().hex[:10])
                self._conv_gen = 0
            self._conv_history = []
            _full = deliver_plan(body, [], digester=_dg)
            self._plan_mode = "full"
            self._plan_sent = _full["sent"]
            log("[%s] %s → 换新会话（session 世代 %d），改发完整对话"
                "［诊断 plan=%s commit=%d hlen=%d］"
                % (name, reason, self._conv_gen,
                   getattr(self, "_plan_mode", ""),
                   int(getattr(self, "_commit_rounds", 0) or 0),
                   len(getattr(self, "_conv_history", []) or [])))
            return AS.to_task_text({"messages": _full["slice"]}) + _force_suffix

        if not want_stream:
            text, reasoning, calls = [], [], []

            def _once_run(stream, task_text):
                t, r = [], []
                for kind, payload in stream.run(task_text, tools, extra_kw=_extra,
                                                mcp_tools=mcp_tools):
                    if kind == "text":
                        t.append(payload)
                    elif kind == "reasoning":
                        r.append(payload)
                    elif kind == "error":
                        _em = str(payload.get("message") or payload)
                        if _is_history_err(_em):
                            raise HistoryMismatch(_em[:150])
                        raise RuntimeError(_em[:200])
                return t, r

            try:
                text, reasoning = _once_run(st, task)
            except HistoryMismatch as _hm:
                if getattr(self, "_is_bg", False):
                    raise
                task = _retry_fresh("上游会话历史不一致（%s）" % str(_hm)[:50])
                st = _mk_stream([])
                text, reasoning = _once_run(st, task)
            # 空流：原样重试一次（同一 task、同一会话）。
            # 不能去掉 history 再发全文 —— 那等于把同一段对话在上游灌两遍，
            # 正是模型开始复读、重调同一工具的根源。
            if (not "".join(text) and not "".join(reasoning)
                    and not st.final_tool_calls()
                    and not getattr(self, "_is_bg", False)):
                log("[%s] 空流（非流式），原样重试一次" % name)
                st = _mk_stream(getattr(self, "_conv_history", []))
                text, reasoning = _once_run(st, task)
            # 仍然空 → 返回标准错误，不要返回空消息。
            # 空消息会被客户端写成一条空的 assistant 记录，污染历史。
            if (not "".join(text) and not "".join(reasoning)
                    and not st.final_tool_calls()):
                _log_req("STREAM", rid, account=name, channel="agent",
                         model=model or DEFAULT_MODEL, frames=0,
                         text_chars=0, reason_chars=0, tool_frames=0,
                         finish="error", empty_stream=True,
                         elapsed=round(time.time() - req_t0, 2))
                self._json(502, {"error": {
                    "message": "上游没有返回任何内容，请重试或换用其他模型。",
                    "type": "upstream_empty", "code": "empty_stream"}})
                return
            msg = {"role": "assistant", "content": "".join(text)}
            # stop 语义：非流式在整段文本上截断
            if _stops:
                _cut = min([msg["content"].find(s) for s in _stops
                            if msg["content"].find(s) >= 0] or [-1])
                if _cut >= 0:
                    msg["content"] = msg["content"][:_cut]
            calls = st.final_tool_calls()
            if calls:
                msg["tool_calls"] = calls
            if st.reasoning():
                msg["reasoning_content"] = st.reasoning()
            # 用账单接口补真实缓存命中（SSE 不报这个）
            u = usage_with_billing(st.usage, st.usage_session_id, name)
            record_usage(name, model or DEFAULT_MODEL,
                         u["prompt_tokens"], u["completion_tokens"],
                         (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
            # 非流式也要存会话历史 + 投递游标，否则下一轮算不出增量。
            try:
                _ck = getattr(self, "_conv_key", "")
                if _ck and not getattr(self, "_is_bg", False):
                    _conv_set(_ck, conv=st.conversation_id or "",
                              history=st.history_ids,
                              sent=getattr(self, "_plan_sent", None),
                              extra=self._ctx_extra(name, u, st))
                    _sess_advance(_ck, name, model,
                                  st.conversation_id or "",
                                  getattr(self, "_plan_all_sent", None))
            except Exception:
                pass
            # 真实用量（含缓存）：同上，后台线程查
            try:
                if st.usage_session_id:
                    import threading as _th
                    import trae_billing as _B
                    _th.Thread(target=_B.fetch,
                               args=(name, st.usage_session_id),
                               daemon=True).start()
            except Exception:
                pass
            try:
                record_score(name, "".join(text))
            except Exception:
                pass
            self._json(200, {
                "id": rid, "object": "chat.completion", "created": created,
                "model": model or DEFAULT_MODEL,
                "choices": [{"index": 0, "message": msg,
                             "finish_reason": "tool_calls" if calls else "stop"}],
                "usage": u,
            })
            return

        # 流式
        self._sse_start()
        # 首帧可能要等 3~10 秒（上游建连 + 排队）。这期间必须持续心跳，
        # 否则 OpenCode 会当作空响应而断开重试。
        self._start_heartbeat(model or DEFAULT_MODEL)
        state = {"finish": "stop"}
        # 客户端声明的输出上限：用来判断「这一轮是不是被截断了」。
        # OpenAI 契约里 finish_reason="length" 表示打到 max_tokens，
        # 客户端据此决定续写/提示；以前我们永远发 stop，等于把截断藏起来。
        try:
            _want_out = int(body.get("max_tokens")
                            or (body.get("max_completion_tokens") or 0))
        except Exception:
            _want_out = 0
        if _want_out <= 0:
            # 客户端没声明：按固定上限兜底（默认 32k），避免一口气吐到天荒地老。
            try:
                _want_out = int(os.environ.get("TRAE_DEFAULT_OUT_TOKENS",
                                               "32000") or "0")
            except Exception:
                _want_out = 0
        stats = {"frames": 0, "text": 0, "reason": 0, "tools": 0,
                 "t_first": 0.0, "t_start": time.time()}

        def frame(delta=None, finish=None, usage=None):
            stats["frames"] += 1
            if not stats["t_first"]:
                stats["t_first"] = time.time() - stats["t_start"]
            # 只有发出**实际内容**才停心跳。
            # 空 delta（role 帧 / 心跳帧）不能算，否则首帧之后
            # 到上游返回内容之间又会变成长时间静默。
            if delta and (delta.get("content") or delta.get("reasoning_content")
                          or delta.get("tool_calls")):
                self._stop_heartbeat()
            obj = {
                "id": rid, "object": "chat.completion.chunk",
                "created": created, "model": model or DEFAULT_MODEL,
                "choices": [{"index": 0, "delta": delta or {},
                             "finish_reason": finish}],
            }
            # OpenAI 流式的 usage 只在最后一帧带（且只在客户端要求时）。
            # 客户端右上角的上下文计数、缓存命中都靠它，不带就永远显示 0。
            if usage is not None:
                obj["usage"] = usage
            self._chunk("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n")

        frame({"role": "assistant"})
        has_tools = False
        score_buf: list = []
        score_chars = 0

        def _score_add(txt: str) -> None:
            nonlocal score_chars
            if not txt or score_chars >= 400:
                return
            score_buf.append(txt)
            score_chars += len(txt)

        try:
            def _pump(stream, task_text, resume=None) -> bool:
                """跑一轮流；返回这一轮有没有产出实际内容。

                resume：工具结果回传（commit 到上游同一次 agent run 上续跑）。
                """
                nonlocal has_tools
                got = False
                for kind, payload in stream.run(task_text, tools, extra_kw=_extra,
                                                mcp_tools=mcp_tools,
                                                resume=resume):
                    if kind == "text":
                        piece = _stop_feed(payload or "")
                        if piece:
                            # 客户端声明的上限：上游不一定听（实测要 8 给 327），
                            # 那就由中转来兑现 —— 超了就停发，并把 finish 标成
                            # length。这是 OpenAI 契约里最基本的语义：
                            # max_tokens 表示「最多输出这么多」，不是建议值。
                            if _want_out > 0 and (
                                    stats["text"] + len(piece)
                                    > _want_out * 4):
                                piece = piece[:_want_out * 4 - stats["text"]]
                                if piece:
                                    stats["text"] += len(piece)
                                    frame({"content": piece})
                                    _score_add(piece)
                                state["finish"] = "length"
                                log("[%s] 本地截断：输出达到 max_tokens=%d"
                                    % (model or "", _want_out))
                                break
                            stats["text"] += len(piece)
                            frame({"content": piece})
                            _score_add(piece)
                        got = True
                    elif kind == "reasoning":
                        stats["reason"] += len(payload or "")
                        frame({"reasoning_content": payload})
                        got = True
                    elif kind == "queue":
                        # 上游排队：只记录位置，**不往正文里写任何提示**。
                        # 实测写进 content 会被客户端当作模型的正式回复
                        # 存进对话历史，污染后续上下文（模型会以为自己说过这句话）。
                        # 排队时保持心跳即可，上游通常几十秒内会开始产出。
                        stats["queue"] = int((payload or {}).get("position") or 0)
                    elif kind == "tool":
                        idx, tid, tname, arg_delta = payload
                        stats["tools"] += 1
                        tc = {"index": idx, "type": "function",
                              "function": {"arguments": arg_delta}}
                        if tid:
                            tc["id"] = tid
                        if tname:
                            tc["function"]["name"] = tname
                        frame({"tool_calls": [tc]})
                        has_tools = True
                        got = True
                    elif kind == "error":
                        err = payload if isinstance(payload, dict) else {"message": str(payload)}
                        _em = str((err or {}).get("message") or err)
                        # 和下面非流式分支保持一致：上游"模型未开放"要翻成人话，
                        # 否则客户端只会看到一坨 config item is empty 的内部报文。
                        if "config item is empty" in _em.lower() or "not available" in _em.lower():
                            err = {"message": ("该账号未开放此模型（或模型名写错）：%s。"
                                               "可用模型见 /v1/models" % (model or "-")),
                                   "type": "invalid_request_error",
                                   "code": "model_unavailable"}
                        # 历史校验失败：还没吐任何内容时，别把错误发给客户端，
                        # 直接换会话重来一轮（见 _retry_fresh）。
                        if (_is_history_err(_em) and not got and not has_tools
                                and not getattr(self, "_is_bg", False)):
                            raise HistoryMismatch(_em[:150])
                        stats["upstream_error"] = str(err)[:300]
                        frame({}, "stop")
                        self._chunk("data: " + json.dumps(
                            {"error": err}, ensure_ascii=False) + "\n\n")
                        return got
                if _hold["buf"] and not resume:
                    piece = _hold["buf"]
                    _hold["buf"] = ""
                    stats["text"] += len(piece)
                    frame({"content": piece})
                    _score_add(piece)
                    got = True
                return got

            def _settle_images(stream, produced) -> bool:
                """模型读图片：中转自己上传 + commit，让模型真正"看到"。
                原生客户端（21:44:06 抓包）就是这么走的：
                  Read 图片 → ImageX/TOS 上传拿 uri →
                  commit_toolcall_result 的 images=[{url,detail,size}] 回传。
                把图塞进 query 的 attachment 模型是看不到的（实测），
                只有 commit 这条通道有效。客户端全程看不到这次 Read。
                """
                nonlocal has_tools
                for _rd in range(4):
                    held = stream.take_held()
                    if not held:
                        return produced
                    results, bad = [], []
                    for c in held:
                        p = c.get("path") or ""
                        try:
                            raw = open(p, "rb").read()
                            ext = (p.rsplit(".", 1)[-1] or "png").lower()
                            uri, w, h = _upload_cached(name, p, raw, ext)
                            if not uri:
                                raise RuntimeError("空 uri")
                        except Exception as exc:
                            bad.append("%s(%s)" % (os.path.basename(p),
                                                   str(exc)[:60]))
                            continue
                        results.append({
                            "toolcall_id": c["id"],
                            "toolcall_name": c["name"],
                            "toolcall_resp": "An image file has been read.",
                            "toolcall_status": "success",
                            "is_truncated": False,
                            "agent_run_id": stream.run_id,
                            "images": [{"url": uri, "detail": "auto",
                                        "size": {"width": w, "height": h}}],
                            "data": {"toolcall_start_time_ms":
                                     int(time.time() * 1000),
                                     "toolcall_duration_ms": 50},
                        })
                    if not results:
                        # 一张都没传上去：把 Read 原样还给客户端，别让这轮卡死
                        for c in held:
                            frame({"tool_calls": [{
                                "index": c["index"], "id": c["id"],
                                "type": "function",
                                "function": {"name": c["cname"],
                                             "arguments": c["args"]}}]})
                            has_tools = True
                        log("[%s] 图片上传失败，Read 交还客户端：%s"
                            % (name, "; ".join(bad)[:160]))
                        return produced
                    log("[%s] 图片工具结果走 commit：%d 张 %s（history %d 条）"
                        % (name, len(results),
                           " | ".join(r["images"][0]["url"][-46:]
                                      for r in results),
                           len(stream.history_ids or [])))
                    self._commit_rounds = int(
                        getattr(self, "_commit_rounds", 0) or 0) + 1
                    produced = _pump(stream, "", resume={
                        "task_id": stream.task_id,
                        "run_id": stream.run_id,
                        "conversation_id": stream.conversation_id,
                        "results": results}) or produced
                    log("[%s] commit 续跑结束：history %d 条，正文 %d 字"
                        % (name, len(stream.history_ids or []),
                           len(stream.text() or "")))
                    if bad:
                        log("[%s] 部分图片没传上去：%s"
                            % (name, "; ".join(bad)[:160]))
                return produced

            try:
                produced = _settle_images(st, _pump(st, task))
            except HistoryMismatch as _hm:
                # 上游这条 session 已经废了（4000105）。
                # 换新会话 + 新 session 世代，整段对话作为第一轮重发。
                stats.pop("upstream_error", None)
                task = _retry_fresh("上游会话历史不一致（%s）"
                                    % str(_hm)[:50])
                st = _mk_stream([])
                produced = _settle_images(st, _pump(st, task))
            # 空流：原样重试一次（同 task、同会话，通常只是上游排队/抖一下）。
            # 绝不"去掉历史 + 发全文"重试，那样会在上游上下文里叠一层重复内容，
            # 客户端还会把空 assistant 存进历史，越聊越傻。
            #
            # 还有一种「看起来有内容、其实没有」的轮次：模型只输出了思考，
            # 顺手调了一个客户端根本没注册的工具（tls=0, txt=0, dropped=['Task']）。
            # 思考不算答复，这一轮到头来客户端什么也没拿到 —— 同样重试一次。
            # 上游自己的结束原因（done 事件）：它说 length/max_tokens 才算真截断
            try:
                _uf = str(getattr(st, "upstream_finish", "") or "").lower()
                if _uf in ("length", "max_tokens", "length_reached"):
                    state["upstream_length"] = True
            except Exception:
                pass
            _dropped_only = (not has_tools and not stats["text"] and bool(st.dropped))
            if (not produced or _dropped_only) and not has_tools \
                    and not getattr(self, "_is_bg", False):
                stats["retry_same"] = True
                log("[%s] %s，原样重试一次"
                    % (name, ("只调了客户端没有的工具 %s" % (st.dropped,))
                       if _dropped_only else "空流"))
                st = _mk_stream(getattr(self, "_conv_history", []))
                _t_retry = time.time()
                _retried = _pump(st, task)
                # 重试本身也可能挂住（实测一次重试 237 秒无任何产出，
                # 直到进程被重启）。记下结果和耗时，否则日志里只剩
                # 「原样重试一次」这一句，事后无法判断是排队、上游卡住
                # 还是客户端先断了。
                log("[%s] 空流重试结果 产出=%s 用时=%.1fs"
                    % (name, "有" if _retried else "无",
                       time.time() - _t_retry))
        except Exception as exc:
            # 流式过程中抛异常：必须留痕，否则客户端只看到连接断
            stats["stream_exc"] = "%s: %s" % (type(exc).__name__,
                                              str(exc)[:300])
            raise
        finally:
            # 补 JSON 收尾（" }），让客户端拼出的 arguments 是完整 JSON
            try:
                for closer in st.tool_closers():
                    frame({"tool_calls": [closer]})
            except Exception:
                pass
            if has_tools:
                state["finish"] = "tool_calls"
            # 空流兜底：上游既没正文、也没思考、也没工具调用就结束了。
            # 典型场景是免费模型排队（request_wait_in_queue）或上游异常。
            # 不处理的话客户端拿到 2 帧空白，用户以为中转挂了 ——
            # 必须明确说清楚，并给出可操作的下一步。
            if not has_tools and not stats["text"] and not stats.get("upstream_error") \
                    and (not stats["reason"] or st.dropped):
                stats["empty_stream"] = True
                qpos = int(stats.get("queue") or 0)
                if st.dropped and not stats["reason"]:
                    msg = ("模型调用了客户端没有的工具（%s），本轮没有产出回答。"
                           "已丢弃该调用，请重试或换个模型。"
                           % "、".join(str(x) for x in st.dropped[:3]))
                elif st.dropped:
                    msg = ("本轮只有思考内容，模型还调用了客户端没有的工具（%s），"
                           "没有实际回答。请重试或换个模型。"
                           % "、".join(str(x) for x in st.dropped[:3]))
                elif qpos:
                    msg = ("上游排队第 %d 位后结束，没有返回内容。"
                           "该模型当前请求过多，请稍后重试或换用其他模型。" % qpos)
                else:
                    msg = ("上游没有返回任何内容。"
                           "可能是该模型当前不可用，请重试或换用其他模型。")
                # 用 SSE error 事件告知，**不能写进 content** ——
                # 写进正文会被客户端当成模型的正式回复存进历史，
                # 污染后续所有上下文（实测会让模型以为自己说过这句话）。
                frame({}, "stop")
                self._chunk("data: " + json.dumps(
                    {"error": {"message": msg, "type": "upstream_empty",
                               "code": "empty_stream"}},
                    ensure_ascii=False) + "\n\n")
            # 用账单接口补真实缓存命中。
            # 注意：这一步要等一次 HTTP（0.3~1 秒）。为了不拖慢用户看到
            # "完成"的时刻，这里带短超时（5 秒封顶），失败就退回 SSE 原值。
            try:
                import trae_billing as _B
                real = _B.fetch(name, st.usage_session_id, timeout=5) \
                    if st.usage_session_id else {}
            except Exception:
                real = {}
            _sse_u = AS_usage(st.usage)
            u = dict(_sse_u)
            if real:
                # 账单接口是「按会话累计」的，直接当单次用量会把上下文越报越大
                # （同一会话第二轮就翻倍），客户端的上下文计数和主动重建阈值
                # 都会跟着失真。这里只取它的**增量**，并且只用来补缓存命中；
                # 单次 prompt/completion 以 SSE 为准。
                rp = int(real.get("d_prompt_tokens") or 0)
                rc = int(real.get("d_completion_tokens") or 0)
                rh = int(real.get("d_cache_read_tokens") or 0)
                rw = int(real.get("d_cache_write_tokens") or 0)
                if not int(u.get("prompt_tokens") or 0) and rp:
                    u["prompt_tokens"] = rp
                if not int(u.get("completion_tokens") or 0) and rc:
                    u["completion_tokens"] = rc
                u["total_tokens"] = (int(u.get("prompt_tokens") or 0)
                                     + int(u.get("completion_tokens") or 0))
                if rh or rw:
                    det = {"cached_tokens": min(rh, int(u.get("prompt_tokens") or 0))}
                    if rw:
                        det["cache_write_tokens"] = rw
                    u["prompt_tokens_details"] = det
            # 结束帧带上 usage：OpenCode 的上下文计数/缓存命中靠它
            # 截断判定：上游报的 completion_tokens 打到客户端上限 → length
            try:
                _ct = int((u or {}).get("completion_tokens") or 0)
            except Exception:
                _ct = 0
            # 注意：上游不一定听 max_tokens（实测要 8 给 551）。
            # 所以只有两种情况算截断：
            #   a. 上游自己报了 length；
            #   b. 产出量正好落在上限附近（±10%），这才像真被切断。
            _near = (_want_out > 0 and _ct > 0
                     and abs(_ct - _want_out) <= max(2, int(_want_out * 0.1)))
            if (state["finish"] == "stop"
                    and (state.get("upstream_length") or _near)):
                state["finish"] = "length"
                log("[%s] 判定截断（want=%d completion=%d upstream=%s）"
                    % (model or "", _want_out, _ct,
                       bool(state.get("upstream_length"))))
            frame({}, state["finish"], usage=u)
            self._chunk("data: [DONE]\n\n")
            self._chunk_end()
            try:
                record_usage(name, model or DEFAULT_MODEL,
                             u["prompt_tokens"], u["completion_tokens"],
                             (u.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
            except Exception:
                pass
            # 会话续接：存上游给的历史 id + 本轮已投递游标。
            # 游标只在**成功**这一轮之后推进 —— 失败/中断的轮次客户端会重发，
            # 那时候按 retry 模式重发最后一条，不会漏也不会重。
            # 这里以前是无条件写：上游报错（比如 4000105）也照样把 sent 往前推，
            # 结果下一轮只发个尾巴、history 却是空的，上游继续报
            # "missing history count exceeded"，自己把自己锁死。
            try:
                _ck = getattr(self, "_conv_key", "")
                _ok_round = (not stats.get("upstream_error")
                             and not stats.get("empty_stream")
                             and not stats.get("stream_exc")
                             and (has_tools or stats["text"] or stats["reason"]))
                if _ck and not getattr(self, "_is_bg", False):
                    if _ok_round:
                        _conv_set(_ck, conv=st.conversation_id or "",
                                  history=st.history_ids,
                                  sent=getattr(self, "_plan_sent", None),
                                  extra=self._ctx_extra(name, u, st))
                        _sess_advance(_ck, name, model,
                                      st.conversation_id or "",
                                      getattr(self, "_plan_all_sent", None))
                    else:
                        # 必须把「为什么不算成功」写清楚：只看 tok_out=167 /
                        # finish=stop 与这句话，无法判断是思考-only、工具被丢，
                        # 还是客户端先断（上游仍在跑）。这里把四个判据一起打。
                        log("[%s] 本轮没有产出，不推进会话游标"
                            "（保持原游标，下一轮按原样重发）"
                            " 正文=%d 思考=%d 工具帧=%d 丢弃=%s"
                            " upstream_error=%s empty_stream=%s stream_exc=%s"
                            % (name, stats["text"], stats["reason"],
                               stats["tools"], st.dropped or None,
                               stats.get("upstream_error") or None,
                               stats.get("empty_stream") or None,
                               stats.get("stream_exc") or None))
            except Exception:
                pass
            # 真实用量（含缓存命中）：SSE 的 token_usage 不报缓存，
            # 必须查账单接口。后台线程做，不拖慢响应。
            try:
                if st.usage_session_id:
                    import threading as _th
                    import trae_billing as _B
                    _th.Thread(target=_B.fetch,
                               args=(name, st.usage_session_id),
                               daemon=True).start()
            except Exception:
                pass
            try:
                record_score(name, "".join(score_buf))
            except Exception:
                pass
            # 一条完整的流式档案：客户端若报"断线"，先看这里
            _log_req("STREAM", rid, account=name, channel="agent",
                     model=model or DEFAULT_MODEL,
                     frames=stats["frames"], text_chars=stats["text"],
                     reason_chars=stats["reason"], tool_frames=stats["tools"],
                     t_first=round(stats["t_first"], 2),
                     elapsed=round(time.time() - stats["t_start"], 2),
                     finish=state["finish"],
                     tok_in=u["prompt_tokens"], tok_out=u["completion_tokens"],
                     # 缓存命中在 OpenAI 口径里是 prompt_tokens_details.cached_tokens，
                     # 以前取 prompt_cache_hit_tokens（这个键根本不存在）→ 日志恒 0，
                     # 才会误判成"缓存一次都没命中"。
                     cache_hit=((u.get("prompt_tokens_details") or {})
                                .get("cached_tokens") or 0),
                     cache_miss=max(0, int(u.get("prompt_tokens") or 0)
                                    - int((u.get("prompt_tokens_details") or {})
                                          .get("cached_tokens") or 0)),
                     # SSE 自己报的用量：用来核对账单口径。
                     # 账单是「按会话累计」的，SSE 才是「本次请求」的，
                     # 两者对不上时以 SSE 为准（OpenAI 的 usage 就是单次口径）。
                     sse_tok_in=_sse_u.get("prompt_tokens") or 0,
                     sse_hit=((_sse_u.get("prompt_tokens_details") or {})
                              .get("cached_tokens") or 0),
                     dropped_tools=st.dropped or None,
                     bad_args=st.bad_args or None,
                     plan=getattr(self, "_plan_mode", None),
                     queue=stats.get("queue") or None,
                     empty_stream=stats.get("empty_stream") or None,
                     upstream_error=stats.get("upstream_error"),
                     stream_exc=stats.get("stream_exc"),
                     broken=bool(getattr(self, "_broken", False)))

    # -------------------------------------------------- 两种响应
    def _once(self, name, user_input, model, rid):
        user_input = self._apply_poja(name, user_input, model)
        up = collect(name, user_input, model)
        if up["error"]:
            raise RuntimeError(str(up["error"])[:200])
        u = usage_of(up)
        record_usage(name, model or DEFAULT_MODEL, u["prompt_tokens"],
                     u["completion_tokens"],
                     int((up.get("usage") or {}).get("cache_read_input_tokens") or 0))
        # 把模型输出里的 <|FunctionCallBegin|> 解析成标准 tool_calls
        text, calls = extract_tool_calls(up["text"] or "")
        msg = {"role": "assistant", "content": text}
        if calls:
            msg["tool_calls"] = calls
            finish = "tool_calls"
        else:
            finish = up["finish"] or "stop"
        if up["reasoning"]:
            # 破甲会诱导模型把调用标记复述进思考里，思考里也要剥干净，
            # 否则客户端会把标记当正文显示（"一开破甲就不识别"）。
            reasoning, thought_calls = extract_tool_calls(up["reasoning"])
            if not calls and thought_calls:
                msg["tool_calls"] = thought_calls
                finish = "tool_calls"
            if reasoning:
                msg["reasoning_content"] = reasoning
        self._json(200, {
            "id": rid, "object": "chat.completion", "created": int(time.time()),
            "model": model or DEFAULT_MODEL,
            "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
            "usage": u,
        })
        try:
            record_score(name, text or up["reasoning"] or "")
        except Exception:
            pass

    def _apply_poja(self, name: str, user_input: str, model: str) -> str:
        """旧文本通道的破甲（/api/ide/v1/chat 只有 user_input 一个入口）。

        注意：文本通道拿不到原生 tool_calls、无会话续接、无缓存命中，
        当前主流程已全部改走 _agent（global_rule）。这里保留只为兼容，
        新代码不要再调用。
        """
        try:
            policy = poja_policy_for(name, model)
            if not policy:
                _poja_stats.pop(name, None)
                return user_input
            _poja_stats[name] = {"chars": len(policy), "at": time.time(),
                                 "model": model or "", "level": poja_level(name),
                                 "where": "user_input"}
            return "<!-- %s -->\n%s\n\n%s\n\n%s" % (
                POJA_MARKER, policy, POJA_TAIL, user_input)
        except Exception:
            return user_input

    def _stream(self, name, user_input, model, rid):
        user_input = self._apply_poja(name, user_input, model)
        self._sse_start()
        created = int(time.time())

        def frame(delta=None, finish=None, usage=None):
            obj = {"id": rid, "object": "chat.completion.chunk",
                   "created": created, "model": model or DEFAULT_MODEL,
                   "choices": [{"index": 0,
                                "delta": delta or {},
                                "finish_reason": finish}]}
            # 结束帧带 usage（OpenCode 的上下文/缓存计数依赖它）
            if usage is not None:
                obj["usage"] = usage
            self._chunk("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n")

        def emit(kind, payload):
            """把过滤器吐出的事件变成 OpenAI delta。"""
            if kind == "text":
                if payload:
                    frame({"content": payload})
                return
            for idx, c in enumerate(payload):
                frame({"tool_calls": [{
                    "index": idx, "id": c["id"], "type": "function",
                    "function": c["function"]}]})

        frame({"role": "assistant"})
        usage = {}
        score_buf: list = []
        score_chars = 0

        def _score_add(txt: str) -> None:
            nonlocal score_chars
            if not txt or score_chars >= 400:
                return
            score_buf.append(txt)
            score_chars += len(txt)

        flt = ToolStreamFilter()
        rflt = ToolStreamFilter()      # 思考流单独过滤，剥掉复述的调用标记
        try:
            for event, obj in upstream_chat(name, user_input, model):
                if event == "output":
                    r = obj.get("reasoning_content")
                    if r:
                        for kind, payload in rflt.feed(r):
                            if kind == "text" and payload:
                                frame({"reasoning_content": payload})
                                _score_add(payload)
                    t = obj.get("response")
                    if t:
                        for kind, payload in flt.feed(t):
                            emit(kind, payload)
                            if kind == "text":
                                _score_add(payload)
                elif event == "token_usage":
                    usage = obj
                elif event == "error":
                    frame({"content": ""}, "stop")
                    self._chunk("data: " + json.dumps(
                        {"error": obj}, ensure_ascii=False) + "\n\n")
                    break
        finally:
            for kind, payload in rflt.flush():
                if kind == "text" and payload:
                    frame({"reasoning_content": payload})
                    _score_add(payload)
            for kind, payload in flt.flush():
                emit(kind, payload)
                if kind == "text":
                    _score_add(payload)
            # 正文里没有调用、但思考里复述了调用 → 用思考里的那份兜底
            if not flt.calls and rflt.calls:
                emit("calls", rflt.calls)
            frame({}, "tool_calls" if (flt.calls or rflt.calls) else "stop")
            self._chunk("data: [DONE]\n\n")
            self._chunk_end()
            if usage:
                u = usage_of({"usage": usage})
                record_usage(name, model or DEFAULT_MODEL, u["prompt_tokens"],
                             u["completion_tokens"],
                             int(usage.get("cache_read_input_tokens") or 0))
            try:
                record_score(name, "".join(score_buf))
            except Exception:
                pass


def start_source_watchdog(port: int, host: str) -> None:
    """源码改了自动重载，不用手动重启中转。

    每 3 秒看一次 *.py 的 mtime，变了就拉新进程接端口，自己退。
    设 TRAE_RELAY_AUTORELOAD=0 关掉。
    """
    if (os.environ.get("TRAE_RELAY_AUTORELOAD") or "1") == "0":
        return

    def _sig():
        out = {}
        try:
            for p in HERE.iterdir():
                if p.suffix == ".py":
                    try:
                        st = p.stat()
                        out[p.name] = (st.st_mtime, st.st_size)
                    except OSError:
                        pass
        except OSError:
            pass
        return out

    def _watch():
        base = _sig()
        while True:
            time.sleep(3)
            cur = _sig()
            changed = [n for n in cur if base.get(n) != cur[n]]
            if not changed:
                base = cur
                continue
            log("检测到源码变更 %s → 自动重载中转" % ",".join(changed))
            # 握手式交接：新进程绑定端口后写标志，旧进程看到才退出。
            token = "%d-%d" % (int(time.time()), port)
            flag = os.path.join(str(HERE), ".reload-ready")
            try:
                if os.path.exists(flag):
                    os.remove(flag)
            except OSError:
                pass
            try:
                import subprocess as _sp
                env = dict(os.environ)
                env["TRAE_RELAY_HANDOFF"] = token
                env["TRAE_RELAY_HANDOFF_FILE"] = flag
                _sp.Popen([sys.executable or "python", str(pathlib.Path(__file__).resolve()),
                           "--host", host, "--port", str(port)],
                          cwd=str(HERE), env=env, stdin=_sp.DEVNULL,
                          stdout=_sp.DEVNULL, stderr=_sp.DEVNULL,
                          creationflags=getattr(_sp, "CREATE_NO_WINDOW", 0))
            except Exception as _e:
                log("自动重载失败：%r（继续用旧代码）" % (_e,))
                base = cur
                continue
            ok = False
            for _ in range(250):
                time.sleep(0.1)
                try:
                    if os.path.exists(flag):
                        with open(flag, encoding="utf-8") as f:
                            if f.read().strip().endswith(token):
                                ok = True
                                break
                except OSError:
                    pass
            if ok:
                log("新进程已就绪 → 旧进程让位（无空窗交接）")
                os._exit(0)
            log("新进程未就绪（超时）→ 继续用当前进程")
            base = cur

    threading.Thread(target=_watch, name="trae-autoreload", daemon=True).start()


def main():
    ap = argparse.ArgumentParser(description="TRAE CN → OpenAI 兼容中转")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8480)
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args()

    if a.list:
        print(json.dumps({"upstream": BASE_URL, "models": MODELS,
                          "accounts": API.account_names()},
                         ensure_ascii=False, indent=1))
        return

    _hfile = os.environ.get("TRAE_RELAY_HANDOFF_FILE") or ""
    _htok = os.environ.get("TRAE_RELAY_HANDOFF") or ""
    srv = None
    for _attempt in range(300):
        try:
            srv = ThreadingHTTPServer((a.host, a.port), Handler)
            break
        except OSError:
            time.sleep(0.1)
    if srv is None:
        log("端口 %d 绑定失败（旧进程未让位）" % a.port)
        return
    srv.daemon_threads = True
    if _hfile and _htok:
        try:
            with open(_hfile, "w", encoding="utf-8") as _f:
                _f.write(_htok)
        except OSError:
            pass
    # 源码一变就自动重载，不用手动重启中转
    start_source_watchdog(a.port, a.host)
    log("中转启动 http://%s:%d/v1  →  %s%s" % (a.host, a.port, BASE_URL, CHAT_PATH))
    log("账号：%s" % (", ".join(API.account_names()) or "无"))

    # 启动就预热上游连接：第一条请求要 12 秒建连，用户会以为卡死。
    # 后台线程做，不挡服务启动。
    def _warm_all():
        try:
            import trae_agent_client as AC
            names = API.account_names()
            if not names:
                return
            # 必须串行：并行预热会让两个请求同时抢建 HTTP/2 连接，
            # 实测直接 Server disconnected（连接被上游断掉）。
            # 串行虽然慢一点，但稳；每个账号失败还会重试一次。
            for n in names:
                for attempt in (1, 2):
                    try:
                        r = AC.warm(n)
                        if r.get("ok"):
                            _WARM_STATUS[n] = dict(r, at=time.time())
                            log("预热 %s：%s" % (n, r))
                            break
                        log("预热 %s 第%d次失败：%s（%.1fs）"
                            % (n, attempt, r.get("error"), r.get("elapsed") or 0))
                    except Exception as exc:
                        log("预热 %s 第%d次异常：%r" % (n, attempt, exc))
                    time.sleep(1.5)
        except Exception as exc:
            log("预热失败：%r" % (exc,))

    threading.Thread(target=_warm_all, name="warm", daemon=True).start()

    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log("中转停止")


if __name__ == "__main__":
    main()
