#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""签到中心直连网页AI工具：不经1号/Cherry，自己拉起AI好帮手小桥(MCP stdio)，
用 ai_chat 配方发消息给 Gemini/DeepSeek 并取回回答。

用法:
  python ask_gemini.py --file 报告.md [--provider gemini] [--out 回答.txt] [--timeout 600]
  python ask_gemini.py "问题文本"
  echo 问题 | python ask_gemini.py -

前提: Ha的Chrome开着、AI好帮手扩展已装、Gemini已登录。
注意: 小桥端口17601-17610若被Cherry的MCP占着，扩展只连那一个，
      本工具会等不到浏览器并明确报错（先关Cherry里ai-browser-helper MCP再跑）。
ai_chat在小桥层有30秒命令超时：回答慢时会先超时，消息其实已发出，
本工具自动改用 read_answer 轮询抓最后一条回答直到稳定。
"""
import argparse, json, os, subprocess, sys, threading, time, queue

NODE = r"C:\Program Files\nodejs\node.exe"
BRIDGE = r"D:\ai-browser-helper\mcp-bridge\index.js"
HERE = os.path.dirname(os.path.abspath(__file__))

class Mcp:
    def __init__(self):
        env = dict(os.environ, ABH_LEGACY_TOOLS="1")
        self.p = subprocess.Popen([NODE, BRIDGE], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.q = queue.Queue(); self.seq = 0; self.err = []
        threading.Thread(target=self._rd, daemon=True).start()
        threading.Thread(target=self._er, daemon=True).start()
    def _rd(self):
        for line in self.p.stdout:
            try: self.q.put(json.loads(line.decode("utf-8", "replace")))
            except Exception: pass
    def _er(self):
        for line in self.p.stderr:
            self.err.append(line.decode("utf-8", "replace").rstrip())
            del self.err[:-50]
    def _send(self, obj):
        self.p.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
        self.p.stdin.flush()
    def call(self, method, params, timeout):
        self.seq += 1; mid = self.seq
        self._send({"jsonrpc": "2.0", "id": mid, "method": method, "params": params})
        end = time.time() + timeout
        while time.time() < end:
            try: msg = self.q.get(timeout=max(0.1, end - time.time()))
            except queue.Empty: break
            if msg.get("id") == mid:
                if "error" in msg: raise RuntimeError(str(msg["error"]))
                return msg.get("result") or {}
        raise TimeoutError(f"{method} 超时{timeout}s")
    def tool(self, name, args, timeout=60):
        r = self.call("tools/call", {"name": name, "arguments": args}, timeout)
        txt = "\n".join(c.get("text", "") for c in r.get("content", []) if c.get("type") == "text")
        try: return json.loads(txt)
        except Exception: return {"raw": txt}
    def close(self):
        try: self.p.terminate()
        except Exception: pass

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("message", nargs="?", default="")
    ap.add_argument("--file", help="报告文件路径，内容作为消息")
    ap.add_argument("--provider", default="gemini", choices=["gemini", "deepseek"])
    ap.add_argument("--out", default=os.path.join(HERE, "gemini_answer.txt"))
    ap.add_argument("--timeout", type=int, default=600, help="等回答总秒数")
    ap.add_argument("--read-only", action="store_true", help="不发送，只抓最后一条回答")
    ap.add_argument("--snapshot", action="store_true", help="只打快照看输入框/按钮")
    ap.add_argument("--inspect", action="store_true", help="只抓页面全文尾部")
    a = ap.parse_args()
    msg = a.message
    if a.file:
        with open(a.file, encoding="utf-8") as f: msg = f.read()
    elif not a.read_only and not a.snapshot and not a.inspect and (msg == "-" or not msg):
        msg = sys.stdin.read()
    if not a.read_only and not a.snapshot and not a.inspect and not msg.strip():
        print("没消息"); return 2

    m = Mcp()
    try:
        m.call("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "signin-ask-gemini", "version": "1.0"}}, 30)
        m._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        bid = None
        for _ in range(90):
            b = m.tool("browsers", {}, 15)
            lst = b.get("browsers") or []
            if lst: bid = lst[0].get("browserId"); break
            time.sleep(1)
        if not bid:
            print("扩展没连上(90s)。查: Chrome开着没/扩展装了没/端口17601被Cherry MCP占了没")
            print("\n".join(m.err[-10:])); return 1
        print(f"扩展在线 {bid}，发{a.provider}…", flush=True)
        resp = "message-content.model-response-text" if a.provider == "gemini" else ".ds-markdown"
        def junk(t):
            return (not t) or ("发起新对话" in t and "问问 Gemini" in t) or len(t.strip()) < 20
        resp_list = (["message-content.model-response-text", ".model-response-text",
                      "message-content", ".markdown"] if a.provider == "gemini"
                     else [".ds-markdown"])
        tab_id = None; tab_ids = []
        try:
            tabs = m.tool("tabs", {"browserId": bid}, 15).get("tabs") or []
            dom = "gemini.google.com" if a.provider == "gemini" else "chat.deepseek.com"
            hit = [t for t in tabs if dom in (t.get("url") or "")]
            tab_ids = [t.get("id") for t in hit]
            if hit: tab_id = hit[0].get("id")
            print(f"tabs={len(tabs)} 目标tab={tab_id}", flush=True)
            for t in tabs: print("  tab", t.get("id"), t.get("url"), flush=True)
        except Exception as e:
            print("tabs err", e, flush=True)
        def poll(deadline_s):
            end = time.time() + deadline_s; last = ""; stable = 0
            while time.time() < end:
                time.sleep(3)
                t = ""; streaming = None
                for resp in resp_list:
                  for tid in (tab_ids or [None]):
                    try:
                        args = {"browserId": bid, "respSel": resp, "proseSel": resp}
                        if tid is not None: args["tabId"] = tid
                        s = m.tool("read_answer", args, 30)
                    except Exception as e:
                        print("read_answer err", e, flush=True); continue
                    t = (s.get("text") or "").strip(); streaming = s.get("streaming")
                    if t: break
                  if t: break
                print(f"  轮询 len={len(t)} streaming={streaming}", flush=True)
                if not t:
                    # read_answer选择器失效时兜底：页面全文按问题尾锚点切回答
                    try:
                        r = m.tool("inspect", {"browserId": bid, "kind": "text",
                            "tabId": tab_id, "maxLength": 30000}, 60)
                        page = r.get("text") or ""
                        anchor = msg.strip()[-30:] if msg.strip() else ""
                        i = page.rfind(anchor) if anchor else -1
                        if i >= 0:
                            t = page[i + len(anchor):]
                            for mark in ("thumb_up", "Gemini 是一款 AI 工具"):
                                j = t.find(mark)
                                if j > 0: t = t[:j]
                            t = t.strip().strip("keyboard_arrow_down").strip()
                            for pre in ("content_copy", "edit"):
                                if t.startswith(pre): t = t[len(pre):].strip()
                            print(f"  inspect兜底 len={len(t)}", flush=True)
                    except Exception as e:
                        print("inspect err", e, flush=True)
                if t and not junk(t) and t == last and not streaming:
                    stable += 1
                    if stable >= 3: return t
                else:
                    stable = 0; last = t
            return "" if junk(last) else last
        if a.inspect:
            r = m.tool("inspect", {"browserId": bid, "kind": "text", "tabId": tab_id, "maxLength": 20000}, 60)
            print("inspect keys", list(r.keys()) if isinstance(r, dict) else type(r))
            t = r.get("text") or r.get("raw") or json.dumps(r, ensure_ascii=False)
            print(t[-8000:])
            return 0
        if a.snapshot:
            s = m.tool("snapshot", {"browserId": bid, "tabId": tab_id, "limit": 400, "onlyVisible": False}, 60)
            print("snapshot keys", list(s.keys()))
            for n in s.get("nodes") or []:
                if n.get("role") in ("textbox", "button", "searchbox"):
                    print(n)
            return 0
        if a.read_only:
            ans = poll(60)
            if not ans:
                print("只读没抓到回答"); return 1
            with open(a.out, "w", encoding="utf-8") as f: f.write(ans)
            print(ans); print(f"\n[回答已存 {a.out}，{len(ans)}字]"); return 0
        # 发送：真实输入(snapshot编号+type+Enter)，ai_chat配方假成功过，只作兜底
        sent = False
        try:
            s = m.tool("snapshot", {"browserId": bid, "tabId": tab_id, "limit": 400, "onlyVisible": False}, 60)
            tb = [n for n in (s.get("nodes") or []) if n.get("role") == "textbox"]
            tb.sort(key=lambda n: 0 if ("Gemini" in (n.get("name") or "") or "问问" in (n.get("name") or "")) else 1)
            print(f"textbox候选={[(n.get('ref'), n.get('name')) for n in tb]}", flush=True)
            if tb:
                r = m.tool("type", {"browserId": bid, "ref": tb[0]["ref"], "text": msg, "clear": True}, 60)
                print(f"type返回 ok={r.get('ok')} {str(r)[:200]}", flush=True)
                if r.get("ok"):
                    time.sleep(1)
                    r2 = m.tool("press", {"browserId": bid, "key": "Enter", "tabId": tab_id}, 30)
                    print(f"press Enter ok={r2.get('ok')}", flush=True)
                    sent = bool(r2.get("ok"))
        except Exception as e:
            print("真实输入发送异常", e, flush=True)
        ans = ""
        if not sent:
            r = m.tool("ai_chat", {"browserId": bid, "provider": a.provider, "message": msg}, 120)
            if r.get("needPick"):
                r = m.tool("ai_chat", {"browserId": bid, "provider": a.provider,
                    "message": msg, "pickIndex": 0}, 120)
            print(f"ai_chat兜底 ok={r.get('ok') if isinstance(r,dict) else ''}", flush=True)
            if isinstance(r, dict):
                ans = r.get("answer") or r.get("text") or ""
        if junk(ans):
            print("轮询read_answer等回答…", flush=True)
            ans = poll(a.timeout)
        if not ans:
            print("没拿到回答"); print("\n".join(m.err[-10:])); return 1
        with open(a.out, "w", encoding="utf-8") as f: f.write(ans)
        print(ans)
        print(f"\n[回答已存 {a.out}，{len(ans)}字]")
        return 0
    finally:
        m.close()

if __name__ == "__main__":
    sys.exit(main())
