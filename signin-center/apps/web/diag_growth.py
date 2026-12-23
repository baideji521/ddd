# -*- coding: utf-8 -*-
"""诊断：ChatGPT 答案节点在生成时是否逐字增长（判断能否真·实时流式）。"""
import sys, time, json
sys.path.insert(0, __file__.rsplit("\\", 1)[0])
import web_relay as w

w.BRIDGE.start()
if not w.BRIDGE.ready.wait(20):
    print("扩展没连上"); sys.exit(1)

msg = "请写一段至少120字的中文短文介绍人工智能，不要换行。"
tid = w.find_chatgpt_tab()
print("tab:", tid)
# 发消息
prev = w.answer_fingerprint(tid) if hasattr(w, "answer_fingerprint") else ""
# 用其类型的 read_answer 取指纹
prev_text = w.read_answer(tid)["text"]
print("prev len:", len(prev_text))
w.send_message(tid, msg)
# 高频读答案长度序列
t0 = time.time()
seq = []
for i in range(80):
    snap = w.read_answer(tid)
    el = time.time() - t0
    seq.append((round(el, 2), snap["len"], snap["streaming"]))
    if i < 20 or i % 10 == 0:
        print("[%.2fs] len=%d stream=%s" % (el, snap["len"], snap["streaming"]))
    time.sleep(0.25)
print("SEQ:", seq[:30])
