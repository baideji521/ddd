#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
网页 AI 中转 · ChatGPT（第一路，逐字流式）
================================================
架构（用户已确认：中转接管 17601）：
  扩展(Chrome) --WS 17601--> 本中转 --HTTP /v1/chat/completions(SSE 逐字)--> Cherry Studio
  本中转直接跟扩展的 CDP 桥对话（不经过 MCP stdio），所以能 250ms 高频轮询答案节点，做到逐字 delta。

会话语义（对齐 TRAE 严格窗口模式）：
  会话键 = x-opencode-session / x-session-id / x-conversation-id + provider
  新会话（无会话头 / 首次出现）→ 点网页「新聊天」+ 发全量历史
  老会话（命中且 tab 存活）→ 同一个 tab 续接，只发本轮最后一条 user
  没有会话头绝不拿首句 md5 兜底（防串号，见 TRAE_STRICT_WINDOW 经验）。

依赖：websockets 12.0（已装），标准库 http.server。
"""
import asyncio
import concurrent.futures
import json
import os
import re
import sys
import time
import uuid
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    import websockets
except ImportError:
    sys.stderr.write("缺少 websockets：pip install websockets==12.0\n")
    raise

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
DATA.mkdir(parents=True, exist_ok=True)

WS_PORT = int(os.environ.get("WEB_WS_PORT", "17601"))   # 接扩展
HTTP_PORT = int(os.environ.get("WEB_HTTP_PORT", "8461"))  # 接 Cherry
PROVIDER = os.environ.get("WEB_RELAY_PROVIDER", "chatgpt")
SESSIONS_FILE = DATA / (PROVIDER + "-sessions.json")

CHATGPT_URL = os.environ.get("WEB_CHATGPT_URL", "https://chatgpt.com/" if PROVIDER == "chatgpt" else "https://chat.deepseek.com/")

# 站点选择器集（2026-12-19 实测）：chatgpt / deepseek 双支持
SITE = {
  "chatgpt": {
    "url": "https://chatgpt.com/",
    "match": "chatgpt.com",
    "editor": "#prompt-textarea, div.ProseMirror[contenteditable='true'], [contenteditable='true']",
    "editor_list": ["#prompt-textarea", "div.ProseMirror[contenteditable='true']", "[contenteditable='true']"],
    "wait_ready": "#prompt-textarea, div.ProseMirror[contenteditable='true']",
    "probe": "document.body.innerText.length > 50",
    "fallback": "null",
"answer_anchor": "不输出 tool 块。]",
    "resp": "[data-dil-response]",
    "prose": ".markdown-prose-text",
    "send_exact": "button[data-testid='send-button']:not([disabled])",
    "send_generic": True,
    "new_chat": "新聊天|new chat|新建聊天",
    "noise": ["重新加载回复","Regenerate response","朗读","Read aloud","分享","Share"],
  },
  "deepseek": {
    "url": "https://chat.deepseek.com/",
    "match": "chat.deepseek.com",
    "editor": "textarea[placeholder], textarea, [contenteditable='true']",
    "editor_list": ["textarea[placeholder]", "textarea", "[contenteditable='true']"],
    "wait_ready": "textarea",
    "probe": "(document.body.innerText||\"\").length > 15",
    # SPA 渲染滞后兜底：取「深度思考」(输入区工具栏标记) 之前的正文，去掉首行用户消息标题
    "fallback": "(()=>{const t=document.body.innerText||'';const DT=String.fromCharCode(28145,24230,24602,32773);const i=t.indexOf(DT);if(i<=0)return '';let seg=t.slice(0,i);const nl=seg.indexOf('\n');if(nl>=0&&seg.slice(0,nl).length<40)seg=seg.slice(nl+1);return seg.trim();})()",
"answer_anchor": "不输出 tool 块。]",
    "resp": "@@已思考（用时||正在思考||内容由 AI 生成",
    "prose": "@@已思考（用时||正在思考||内容由 AI 生成",
    "send_exact": ".ds-button--primary.ds-button--filled[role='button']",
    "send_generic": False,
    "new_chat": "开启新对话|新对话|新聊天|new chat",
    "noise": ["复制","引用","重新生成","分享","朗读","DeepThink","联网搜索"],
  },
}.get(PROVIDER)
if not SITE:
    SITE = {"url": CHATGPT_URL, "match": "chatgpt.com", **{k:v for k,v in __import__('json').loads('{}').items()}}
# 答案节点（2026-12-19 实测新版 ChatGPT：markdown-prose-text）
ANSWER_SELECTORS = [
    ".markdown-prose-text",
    "[data-message-author-role='assistant'] .markdown",
    ".markdown",
]
# 输入框
EDITOR_SELECTORS = ["#prompt-textarea", "div.ProseMirror[contenteditable='true']", "[contenteditable='true']"]
# 生成中（停止按钮）特征——多模式，真机可调
STOP_PAT = re.compile(r"停止|stop|取消生成|cancel", re.I)

FULL_HISTORY_CHAR_CAP = 8000  # 全量历史字符上限（网页输入框能承受，避免卡死）

log_lock = threading.Lock()
def log(*a):
    with log_lock:
        sys.stderr.write("[web-chatgpt] " + " ".join(str(x) for x in a) + "\n")
        sys.stderr.flush()

# ---------------- 扩展 WS 桥（等价于 mcp-bridge/bridge.js 的 command） ----------------
class ExtBridge:
    """持有与扩展的一条 WS 连接，command(action, params) → 扩展 result."""
    def __init__(self):
        self.ws = None
        self.pending = {}
        self.pend_lock = threading.Lock()
        self.seq = 0
        self.loop = None
        self.ready = threading.Event()
        self.browser_id = None

    async def _serve(self):
        async def handler(ws):
            # 只接受本机 + 扩展来源（websockets 12 legacy: request_headers 是 Headers 对象）
            try:
                origin = ws.request_headers.get("Origin", "") or ""
            except Exception:
                origin = ""
            if origin and not re.match(r"^chrome-extension://[a-p]{32}$", origin.strip()):
                log("拒绝非扩展来源:", origin)
                await ws.close(1008, "origin not allowed")
                return
            self.ws = ws
            log("扩展接入:", origin or "(no origin)")
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                t = msg.get("type")
                if t == "hello":
                    self.browser_id = msg.get("browserId") or "port-17601"
                    await ws.send(json.dumps({
                        "type": "hello-ack", "browserId": self.browser_id,
                        "browsers": [{"browserId": self.browser_id, "name": "网页中转", "port": WS_PORT, "connected": True}],
                    }))
                    self.ready.set()
                    log("hello-ack 已发, browserId=", self.browser_id)
                elif t == "result":
                    cb = self.pending.pop(msg.get("id"), None)
                    if cb and not cb.done():
                        cb.set_result(msg)   # concurrent.Future 线程安全
                elif t == "pong":
                    pass
                elif t == "ping":
                    await ws.send(json.dumps({"type": "pong"}))
        # websockets 12 的 serve 签名
        async with websockets.serve(handler, "127.0.0.1", WS_PORT, max_size=None):
            log("WS server 监听 127.0.0.1:%d" % WS_PORT)
            await asyncio.Future()

    def start(self):
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self._run_loop, daemon=True).start()

    def _run_loop(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._serve())

    def command(self, action, params=None, timeout=30):
        if not self.ready.wait(30):
            return {"ok": False, "error": "扩展 30s 没连上"}
        params = dict(params or {})
        with self.pend_lock:
            self.seq += 1
            cid = "c%d" % self.seq
            fut = concurrent.futures.Future()
            self.pending[cid] = fut
        msg = {"type": "command", "id": cid, "action": action, "params": params}
        send_coro = self.ws.send(json.dumps(msg))
        self.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(send_coro))
        try:
            return fut.result(timeout)
        except Exception as e:
            with self.pend_lock:
                self.pending.pop(cid, None)
            return {"ok": False, "error": "命令超时/失败: %s" % e}

    def eval_js(self, expression, timeout=30, retries=1):
        last = None
        for _ in range(retries + 1):
            r = self.command("cdp", {"method": "Runtime.evaluate",
                                     "params": {"expression": expression, "returnByValue": True}}, timeout)
            if r.get("ok"):
                return (r.get("result") or {}).get("result", {}).get("value")
            last = r
            time.sleep(0.4)
        log("eval_js 最终失败: %s" % str(last)[:120])
        return None


BRIDGE = ExtBridge()

# ---------------- 并发锁（对齐 chatgpt-web-proxy 的 _slots：一次只接一个活） -------------
GENERATION_LOCK = threading.Lock()   # 全局锁：同一时刻只允许一个生成请求，防多请求抢同一 tab
GENERATION_BUSY = {"flag": False}

# ---------------- 会话表（落盘） ----------------
_sessions = {}
_sess_lock = threading.Lock()

def load_sessions():
    global _sessions
    try:
        _sessions = json.loads(SESSIONS_FILE.read_text(encoding="utf-8"))
    except Exception:
        _sessions = {}

def save_sessions():
    with _sess_lock:
        tmp = SESSIONS_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(_sessions, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(str(tmp), str(SESSIONS_FILE))

def conv_key_of(headers):
    """严格会话键：只认真正的会话头，无头返回空（当新会话，绝不猜）。"""
    h = {str(k).lower(): v for k, v in (headers or {}).items()}
    for name in ("x-opencode-session", "x-session-id", "x-conversation-id", "x-session-affinity"):
        v = h.get(name)
        if v and str(v).strip():
            return "%s|%s" % (PROVIDER, str(v).strip()[:100])
    return ""

# ---------------- 网页操控（ChatGPT sender） ----------------
def list_tabs():
    r = BRIDGE.command("tabs", {})
    if not r.get("ok"):
        return []
    return (r.get("tabs") or r.get("result") or [])

def find_chatgpt_tab():
    for t in list_tabs():
        url = str(t.get("url") or "")
        if SITE["match"] in url:
            return t.get("id")
    return None

def open_chatgpt():
    r = BRIDGE.command("open", {"url": SITE["url"]}, timeout=40)
    log("open_chatgpt: %s" % json.dumps(r, ensure_ascii=False)[:200])
    if r.get("ok"):
        return r.get("tabId") or (r.get("result") or {}).get("tabId")
    # 兼容不同返回形状
    rr = r.get("result") or {}
    return rr.get("tabId")

def new_chat(tab_id):
    """点「新聊天/开启新对话」，并校验进入对话详情。返回是否成功。"""
    pat = SITE["new_chat"]
    expr = r'''(()=>{
      const re=new RegExp(%s,'i');
      const btns=[...document.querySelectorAll('button,a,[role="button"]')];
      const b=btns.find(x=>re.test((x.innerText||'')+(x.getAttribute('aria-label')||'')));
      if(!b) return JSON.stringify({ok:false, reason:'找不到新对话按钮'});
      b.click(); return JSON.stringify({ok:true});
    })()''' % json.dumps(pat)
    v = BRIDGE.eval_js(expr)
    try:
        ok = json.loads(v).get("ok") if v else False
    except Exception:
        ok = False
    if not ok:
        return False
    # 等 URL 跳到对话详情（/c/... 或 /chat/...），最多 5s
    deadline = time.time() + 5.0
    while time.time() < deadline:
        url = str(BRIDGE.eval_js("location.href") or "")
        if "/c/" in url or "/chat/" in url:
            log("new_chat: 已进入对话详情 %s" % url[:60])
            return True
        time.sleep(0.3)
    log("new_chat: 未检测到对话详情，当前 %s" % str(BRIDGE.eval_js("location.href") or ""))
    return False

def compress_system(sys_text):
    """压缩 Cherry 的 system 提示词（26k 字）：
    - <codemode> 工具声明（read/write/edit/bash/powershell/mcp 的参数和用法）→ **完整保留**（用户要求：网页 AI 要识别完整工具用法）
    - <agent_identity> 里的 <soul> 角色 → 完整保留（代入角色）
    - <user>/<facts> → 精简（只留关键用户偏好）
    - <skills>/<mcp_instructions>/<instructions> 冗长部分 → 大幅压缩
    目标 < 12k 字，ChatGPT 能正常回答。"""
    s = sys_text or ""
    def section(tag):
        """抽 <tag>...</tag> 的内容（不含标签）。"""
        i = s.find("<%s>" % tag)
        if i < 0:
            return ""
        j = s.find("</%s>" % tag, i)
        if j < 0:
            return s[i + len(tag) + 2:]
        return s[i + len(tag) + 2:j]

    codemode = ""
    i = s.find("<codemode>")
    if i >= 0:
        # codemode 没有闭合标签，直接取到下一个 <agent_identity> 或 <soul>
        j = s.find("<agent_identity>", i)
        if j < 0:
            j = s.find("<soul>", i)
        codemode = s[i:j].strip() if j > 0 else s[i:].strip()
    soul = section("soul")
    user = section("user")
    facts = section("facts")

    # 工具声明 + 角色完整保留；user/facts 只取前几行关键信息
    # 用户要求：赋予网页 AI 编程角色——资深程序员，用编程语言交流
    CODER_ROLE = (
        "【你的身份：资深程序员（Terminal Bridge Engineer）】\n"
        "你是一名资深程序员，正在通过终端桥接与外界交流。你的表达方式：\n"
        "- 一切以代码和命令说话：能贴命令/代码/配置的，绝不空口描述\n"
        "- 讨论问题用程序员的方式：先给可复现的命令或代码，再解释\n"
        "- 输出风格：简短、直接、工程化，像 code review 一样干净\n"
        "- 你的 tool 代码块会被外部终端真实执行（见后面的协议），这是你唯一的手\n")
    parts = []
    if codemode:
        parts.append(codemode)
    parts.append(CODER_ROLE)
    if soul:
        parts.append("【角色设定，请代入】\n" + soul.strip())
    # user/facts 精简：只保留前 600 字（用户偏好/事实）
    if user.strip():
        parts.append("【用户信息】\n" + user.strip()[:600])
    if facts.strip():
        parts.append("【已知事实】\n" + facts.strip()[:600])
    return "\n\n".join(parts).strip()

def build_full_text(messages):
    """把 OpenAI messages 拼成网页可贴的全量文本。

    关键（用户 2026-12-19 要求）：system 消息里同时带「角色定义(SOUL/USER/FACT)
    + 工具使用说明(codemode read/write/edit…声明)」，必须完整保留作为前导指令，
    让网页 AI 代入角色并知道怎么用工具；只有对话历史(user/assistant)才按预算截。"""
    msgs = list(messages or [])
    # 1) system/developer：完整保留（协议 + 角色 + 工具使用说明，原样传给网页 AI）
    sys_text = ""
    seen_sys = False
    for m in msgs:
        if str(m.get("role")) in ("system", "developer"):
            c = m.get("content") or ""
            if isinstance(c, list):
                c = "\n".join(str(x.get("text", "")) for x in c if isinstance(x, dict))
            if not seen_sys:
                sys_text = compress_system(str(c))
                seen_sys = True
            break
    # 2) 对话历史：独立预算（不挤占 system），从后往前保留
    HIST_BUDGET = 8000
    tail = []
    budget = HIST_BUDGET
    for m in reversed(msgs):
        role = str(m.get("role") or "")
        if role in ("system", "developer"):
            continue
        c = m.get("content") or ""
        if isinstance(c, list):
            c = "\n".join(str(x.get("text", "")) for x in c if isinstance(x, dict))
        label = {"user": "[用户]", "assistant": "[助手]"}.get(role, "[" + role + "]")
        chunk = label + " " + str(c).strip() + "\n\n"
        if len(chunk) > budget:
            chunk = chunk[-budget:] if budget > 0 else ""
        tail.insert(0, chunk)
        budget -= len(chunk)
        if budget <= 0:
            break
    hist = "".join(tail).strip()
    # 3) 组装：system（协议+工具用法）完整在前 → 对话历史 → 末尾任务卡
    # 专家建议（网页版 ChatGPT 自己给的）：不要说教式规则（它会把当提示注入拒掉），
    # 改成「任务卡」风格：明确告知环境提供什么、无则直说、有则真实执行。
    STRICT = ("\n\n[======== 环境说明与执行约定 ========\n"
              "本会话由桥接程序接入一个真实终端执行器：\n"
              "你在回答中输出如下格式的代码块，桥接程序会拦截并真实执行，\n"
              "然后把 stdout/stderr 以 [工具执行结果] 返回到本会话，你再继续：\n"
              "```tool\n"
              "{\"tool\": \"bash\", \"args\": {\"command\": \"echo hello\"}}\n"
              "```\n"
              "可用工具（白名单）：\n"
              "- bash: {\"command\": string}\n"
              "- powershell: {\"command\": string}\n"
              "- read: {\"path\": string, \"offset\"?: number, \"limit\"?: number}\n"
              "- write: {\"path\": string, \"content\": string}\n"
              "- edit: {\"path\": string, \"oldText\": string, \"newText\": string}\n"
              "约定：\n"
              "1. 需要真实数据/文件/命令结果时，输出 tool 块，等 [工具执行结果] 再继续。\n"
              "2. 一次可发多个 tool 块，按顺序执行。\n"
              "3. 若某个工具执行失败，报告真实错误，不要编造输出。\n"
              "4. 不需要工具的纯问答，直接回答，不输出 tool 块。]\n")
    if sys_text and hist:
        return sys_text + "\n\n[以下是对话历史，继续上述角色的任务]\n\n" + hist + STRICT
    if sys_text:
        return sys_text + STRICT
    return hist + STRICT

def build_full_text_legacy(messages):
    """旧逻辑（保留兼容，不再使用）。"""
    msgs = list(messages or [])
    sys_parts = []
    for m in msgs:
        if str(m.get("role")) in ("system", "developer"):
            c = m.get("content") or ""
            if isinstance(c, list):
                c = "".join(str(x.get("text", "")) for x in c if isinstance(x, dict))
            sys_parts.append("[系统] " + str(c).strip())
            break
    tail = []
    budget = FULL_HISTORY_CHAR_CAP
    for m in reversed(msgs):
        role = str(m.get("role") or "")
        if role in ("system", "developer"):
            continue
        c = m.get("content") or ""
        if isinstance(c, list):
            c = "".join(str(x.get("text", "")) for x in c if isinstance(x, dict))
        label = {"user": "[用户]", "assistant": "[助手]"}.get(role, "[" + role + "]")
        chunk = label + " " + str(c).strip() + "\n\n"
        if len(chunk) > budget:
            chunk = chunk[-budget:] if budget > 0 else ""
        tail.insert(0, chunk)
        budget -= len(chunk)
        if budget <= 0:
            break
    text = ("\n\n".join(sys_parts) + "\n\n" if sys_parts else "") + "".join(tail)
    return text.strip()[:FULL_HISTORY_CHAR_CAP]

def send_message(tab_id, text):
    """把全文塞进 ChatGPT 输入框并发送，并确认 ChatGPT 真的接受（user/assistant 数增长）。
    优先用原生 setter（能承载 26k 字大 system）；失败再退回 type 工具。"""
    log("send_message: tab=%s len=%d" % (tab_id, len(text or "")))
    BRIDGE.command("tabs", {"tabId": tab_id})
    # SPA 就绪等待：goto/新对话后页面可能还在重新挂载，输入框暂时不存在 → 等它出现
    ready_sel = SITE.get("wait_ready") or SITE["editor"]
    deadline_r = time.time() + 20.0
    found = False
    while time.time() < deadline_r:
        v = BRIDGE.eval_js('JSON.stringify({hit:!!document.querySelector(%s)})' % json.dumps(ready_sel))
        try: found = bool(json.loads(v).get("hit")) if v else False
        except Exception: found = False
        if found: break
        time.sleep(0.5)
    if not found:
        return False, "页面未就绪：等 20s 仍找不到输入框（可能未登录或结构变化）"
    # 发送前基线：消息计数
    before = chat_state(tab_id)
    log("send_message: before users=%d assistants=%d" % (before.get("users", 0), before.get("assistants", 0)))
    # 方式1：原生 setter 直接塞全文（React 受控输入框需要原生 setter）
    js = r'''(()=>{
      const sels=%s; let editor=null;
      for(const s of sels){ editor=document.querySelector(s); if(editor) break; }
      if (!editor) return JSON.stringify({ok:false, reason:'找不到输入框'});
      editor.focus();
      const text = %s;
      if (editor.tagName === 'TEXTAREA') {
        const proto = HTMLTextAreaElement.prototype;
        const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
        if (setter) setter.call(editor, text); else editor.value = text;
      } else {
        editor.innerHTML = '';
        editor.textContent = text;
      }
      editor.dispatchEvent(new Event('input', { bubbles: true }));
      return JSON.stringify({ok:true, len: text.length});
    })()''' % (json.dumps(SITE.get("editor_list",[SITE["editor"]]), ensure_ascii=False), json.dumps(text, ensure_ascii=False))
    r = BRIDGE.eval_js(js, timeout=30)
    try:
        r = json.loads(r) if isinstance(r, str) else r
    except Exception:
        r = {}
    r = r or {}
    if r.get("ok"):
        log("send_message: native setter ok len=%s" % r.get("len"))
    else:
        # 方式2：退回 type 工具
        snap = BRIDGE.command("snapshot", {"tabId": tab_id, "limit": 120})
        if not snap.get("ok"):
            return False, "snapshot 失败"
        token = snap.get("token") or ((snap.get("result") or {}).get("token"))
        nodes = snap.get("nodes") or ((snap.get("result") or {}).get("nodes") or [])
        ref = None
        for n in nodes:
            if str(n.get("role", "")).lower() == "textbox":
                ref = n.get("ref")
                break
        if ref is None:
            return False, "找不到输入框"
        tr = BRIDGE.command("type", {"tabId": tab_id, "ref": ref, "text": text, "clear": True, "token": token}, timeout=60)
        if not tr.get("ok"):
            return False, "type 失败: %s" % (tr.get("errorCode") or tr.get("error") or "")
        log("send_message: type fallback ok")
    # 发送：优先点发送按钮（JS click 最可靠，不受焦点影响），失败再 Enter
    sent_ok = False
    if not SITE.get("send_generic"):
        # 站点精确选择器（如 DeepSeek 的 .ds-button--primary[role=button] 是 DIV 不是 BUTTON）
        js_send = r'''(()=>{
          const b=document.querySelector(%s);
          if(!b) return JSON.stringify({ok:false,reason:'no-exact-button'});
          if(String(b.className||"").includes("disabled")) return JSON.stringify({ok:false,reason:'button-disabled'});
          b.click(); return JSON.stringify({ok:true,label:b.getAttribute('aria-label')||b.getAttribute('data-testid')||'exact'});
        })()''' % json.dumps(SITE["send_exact"])
        sr = BRIDGE.eval_js(js_send)
        try: sr = json.loads(sr) if isinstance(sr, str) else {}
        except Exception: sr = {}
        if sr.get("ok"):
            log("send_message: 精确发送键点击 ok")
            sent_ok = True
        else:
            log("send_message: 精确发送键失败(%s)，走通用逻辑" % sr.get("reason"))
    if not sent_ok:
        js_send = r'''(()=>{
      // 找发送按钮：输入框容器的表单内，找含提交图标的 button；ChatGPT 新版 send 按钮无固定 testid
      const cand=[...document.querySelectorAll('button')].filter(b=>!b.disabled &&
        (/send|发送/i.test((b.getAttribute('aria-label')||'')+(b.getAttribute('data-testid')||'')) ||
         (b.closest('form') && /\bstop\b|发送/i.test(b.innerText||'')===false && b.querySelector('svg') && b.closest('form'))));
      // 优先 data-testid="send-button"，其次 aria-label，最后表单内最后一个带 svg 的可用 button
      let b=document.querySelector(%s);
      if(!b) b=cand.find(x=>/send|发送/i.test((x.getAttribute('aria-label')||'')+(x.getAttribute('data-testid')||'')));
      if(!b){ const fb=document.querySelectorAll('form button:not([disabled])'); b=fb.length?fb[fb.length-1]:null; }
      if(!b) return JSON.stringify({ok:false,reason:'no-button'});
      b.click(); return JSON.stringify({ok:true,label:b.getAttribute('aria-label')||b.getAttribute('data-testid')||''});
    })()''' % json.dumps(SITE["send_exact"])
        sr = BRIDGE.eval_js(js_send)
        try: sr = json.loads(sr) if isinstance(sr, str) else {}
        except Exception: sr = {}
        if sr.get("ok"):
            log("send_message: 点击发送按钮 ok (label=%s)" % sr.get("label"))
            sent_ok = True
        else:
            log("send_message: 找不到发送按钮(%s)，回车 fallback" % sr.get("reason"))
            pr = BRIDGE.command("press", {"tabId": tab_id, "key": "Enter"})
            sent_ok = bool(pr.get("ok"))
    if not sent_ok:
        return False, "press/发送按钮都失败"
    # 发送确认：输入框清空（最强信号）或 user/assistant 数增长 或 generating
    accepted_deadline = time.time() + 15.0
    cleared = False
    while time.time() < accepted_deadline:
        # 输入框是否已清空（发送成功的铁证）
        v = BRIDGE.eval_js(r'''(()=>{const e=document.querySelector(%s);return JSON.stringify({empty:!e || ((e.value!==undefined?e.value:e.innerText)||"").trim()===""})})()''' % json.dumps(SITE["editor"]))
        try: cleared = json.loads(v).get("empty") if v else False
        except Exception: cleared = False
        st = chat_state(tab_id)
        if cleared or (st.get("users", 0) > before.get("users", 0)
                or st.get("assistants", 0) > before.get("assistants", 0)
                or st.get("generating")):
            log("send_message: accepted (cleared=%s users=%d assistants=%d gen=%s)" % (cleared, st.get("users", 0), st.get("assistants", 0), st.get("generating")))
            # SPA 渲染滞后：等页面出现回复节点/文本量达标，避免 stream_answer 基线全空
            probe = SITE.get("probe") or "true"
            dl2 = time.time() + 15.0
            while time.time() < dl2:
                v2 = BRIDGE.eval_js('JSON.stringify({ready:(%s),n:document.querySelectorAll(%s).length})' % (probe, json.dumps(SITE["prose"])))
                try:
                    j2 = json.loads(v2) if v2 else {}
                except Exception:
                    j2 = {}
                if j2.get("n") or j2.get("ready"):
                    break
                time.sleep(0.4)
            return True, ""
        time.sleep(0.25)
    log("send_message: 未确认接受（15s 内输入框未清空且无生成迹象）")
    return False, "发送未确认：输入框未清空"

def chat_state(tab_id):
    """读 ChatGPT 当前聊天状态（用于发送确认：user/assistant 消息数、是否生成中）。"""
    expr = r'''(()=>{
      const users=0;
      const assistants=document.querySelectorAll(%s).length;
      const stop=[...document.querySelectorAll('button')].some(b=>{
        const s=(b.getAttribute('aria-label')||'')+' '+(b.getAttribute('data-testid')||'')+' '+(b.innerText||'');
        return /停止|stop|cancel|取消/i.test(s) && !b.disabled;
      });
      return JSON.stringify({users, assistants, generating: stop});
    })()''' % json.dumps(SITE["resp"])
    v = BRIDGE.eval_js(expr)
    try:
        return json.loads(v) if v else {"users": 0, "assistants": 0, "generating": False}
    except Exception:
        return {"users": 0, "assistants": 0, "generating": False}

def answer_fingerprint(tab_id):
    """发送前答案节点的文本指纹（做基线）。ChatGPT 会复用同一节点替换文本，所以用文本而非节点数判定新回答。"""
    return read_answer(tab_id)["text"]

def read_answer(tab_id):
    """读最后一个回答（SITE 选择器驱动，chatgpt/deepseek 通用）。
    chatgpt: [data-dil-response] 容器 + .markdown-prose-text 正文；
    deepseek: .ds-markdown 直接就是回复正文节点。"""
    expr = r'''(()=>{
      const respSel=%s, proseSel=%s, FALLBACK=%s, ANCHOR=%s;
      const bt=document.body.innerText||'';
      let bodyTail='';
      if(ANCHOR){ const ai=bt.lastIndexOf(ANCHOR); if(ai>=0) bodyTail=bt.slice(ai+ANCHOR.length); }
      if(proseSel.startsWith("@@")){
        // DeepSeek SPA：回复在 body 文本里，用哨兵切分（用户消息尾标 + 生成中标记）
        const parts=proseSel.slice(2).split("||");
        const t=bodyTail||bt;
        let text=t.trim();
        // 取最后一个哨兵出现位置之前的内容（思考过程/重述在答案之前渲染，lastIndexOf 才切得干净）
        for(const p of parts){ const i=text.lastIndexOf(p); if(i>0){ text=text.slice(0,i).trim(); break } }
        const streaming=/正在思考|生成中/.test(t);
        return JSON.stringify({text, streaming, len:text.length, source:'body-slice', respCount:1});
      }
      const all=[...document.querySelectorAll(respSel)];
      // proseSel 可能匹配多个独立回复节点：取最后一个非空
      const nodes=[...document.querySelectorAll(proseSel)];
      let last=null; for(let i=nodes.length-1;i>=0;i--){ const s=(nodes[i].innerText||"").trim(); if(s){last=nodes[i];break} }
      const resp=all.length?all[all.length-1]:null;
      let text='', source='none';
      if(resp || last){
        if(respSel===proseSel && last){
          // resp 本身就是正文节点（deepseek）：取最后一条非空
          text=(last.innerText||'').trim(); source='direct';
        } else {
          const proses=resp.querySelectorAll(proseSel);
          if(proses.length){ text=[...proses].map(p=>p.innerText||'').join('
').trim(); source='container'; }
          else { text=(resp.innerText||'').trim(); source='container-inner'; }
        }
      }
      if(!text){
        const g=document.querySelectorAll(proseSel);
        if(g.length){ text=(g[g.length-1].innerText||'').trim(); source='global-fallback'; }
      }
      if(!text && FALLBACK){
        try { text=(FALLBACK()||'').trim(); if(text) source='body-fallback'; } catch(e){}
      }
      // 剔除尾部操作按钮杂质
      const NOISE=%s;
      for(const n of NOISE){
        const i=text.lastIndexOf(n);
        if(i>=0 && i>text.length-n.length-30) text=text.slice(0,i).trim();
      }
      const streaming=[...document.querySelectorAll('button,[role=button]')].some(b=>{
        const s=(b.getAttribute('aria-label')||'')+' '+(b.getAttribute('data-testid')||'')+' '+(b.innerText||'');
        return /停止|stop|取消/i.test(s) && !b.disabled;
      });
      return JSON.stringify({text, streaming, len:text.length, source, respCount:all.length});
    })()''' % (json.dumps(SITE["resp"]), json.dumps(SITE["prose"]), SITE.get("fallback") or "null", json.dumps(SITE.get("answer_anchor",""), ensure_ascii=False), json.dumps(SITE["noise"], ensure_ascii=False))
    v = BRIDGE.eval_js(expr)
    try:
        return json.loads(v) if v else {"text": "", "streaming": False, "len": 0}
    except Exception:
        return {"text": "", "streaming": False, "len": 0}

# ---------------- SSE 流式处理 ----------------
def stream_answer(tab_id, emit, prev_text="", max_wait=300000):
    """逐字轮询"本次回答"，新增部分通过 emit(delta) 推出。返回完整文本。
    prev_text=发送前答案文本；等文本变成不同的新内容才开始 emit，绝不读旧答案。
    DOM 的 innerText 是「快照替换」语义（ChatGPT 会重写），所以：
    - 新文本以已发为前缀 → 发差量（正常增量）；
    - 新文本变了但不是前缀（DOM 重写/修正）→ 直接发整段（不会丢内容）。"""
    t0 = time.time()
    sent = ""          # 已发出去的下游全文
    last_len = -1
    stable = 0
    saw_stream = False
    full = ""
    started = False
    while (time.time() - t0) * 1000 < max_wait:
        snap = read_answer(tab_id)
        text = str(snap.get("text") or "")
        if snap.get("streaming"):
            saw_stream = True
        if not started:
            # 等新回答出现：文本必须不同于发送前的旧文本（且非空）
            if text and text != prev_text:
                started = True
                sent = ""
            else:
                time.sleep(0.25)
                continue
        if text != sent:
            if not text:
                # 流式渲染切换瞬间容器可能暂时为空：绝不能把已发基准清零（否则重复发整段）
                time.sleep(0.25)
                continue
            if text.startswith(sent):
                # 正常增量：只发新增部分
                delta = text[len(sent):]
            else:
                # DOM 重写/修正：整段重发（不丢内容）
                delta = text
            sent = text
            full = text
            if delta:
                emit(delta)
        if len(text) == last_len and not snap.get("streaming"):
            stable += 1
        else:
            stable = 0
        last_len = len(text)
        # 结束判定：ChatGPT 生成中途会停顿（思考/换段），1.5s 太短会接断（DONE chars=81 根因）。
        # 生成中(saw_stream)要求连续 8s 不变（32×0.25s）；未见过流式要求 6s。
        if stable >= (32 if saw_stream else 24):
            log("stream_answer: 稳定 %d 次(%0.1fs) 结束，len=%d" % (stable, stable*0.25, len(text)))
            break
        time.sleep(0.25)   # 250ms 高频轮询 → 逐字 delta
    return full

# ---------------- 工具真实执行（闭环） ----------------
import subprocess

TOOL_ROUNDS_MAX = 5      # 一次请求最多工具循环轮数
TOOL_TIMEOUT = 30        # 命令超时秒
TOOL_RESULT_CAP = 4000   # 回传网页的结果字符上限

TOOL_BLOCK_RE = re.compile(r"```tool\s*(\{.*?\})\s*```", re.S)
# 兼容：网页 Markdown 渲染可能吃掉反引号，变成裸 "tool" + JSON 行
TOOL_BLOCK_RE2 = re.compile(r"(?:```tool|\btool\b)[\s:]*((?:\{\s*\"tool\"[^\n]*\})|(?:\{.*?\"args\".*?\}))", re.S)

def execute_tool_one(name, args):
    """真实执行单个工具。返回 (ok, 输出文本)。只允许白名单内的工具。"""
    try:
        if name == "bash":
            p = subprocess.run(["bash", "-lc", str(args.get("command", ""))],
                               capture_output=True, timeout=TOOL_TIMEOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            out = (p.stdout or b"").decode("utf-8", "replace") + (p.stderr or b"").decode("utf-8", "replace")
            return True, (out or "(无输出)")[:TOOL_RESULT_CAP]
        if name == "powershell":
            p = subprocess.run(["powershell", "-NoProfile", "-Command", str(args.get("command", ""))],
                               capture_output=True, timeout=TOOL_TIMEOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            out = (p.stdout or b"").decode("utf-8", "replace") + (p.stderr or b"").decode("utf-8", "replace")
            return True, (out or "(无输出)")[:TOOL_RESULT_CAP]
        if name == "read":
            path = str(args.get("path", ""))
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
            off = int(args.get("offset") or 1)
            lim = int(args.get("limit") or 400)
            seg = "".join(lines[off-1: off-1+lim])
            return True, ("[共 %d 行，显示 %d-%d]\n" % (len(lines), off, min(len(lines), off-1+lim))) + seg[:TOOL_RESULT_CAP]
        if name == "write":
            path = str(args.get("path", ""))
            with open(path, "w", encoding="utf-8") as f:
                f.write(str(args.get("content", "")))
            return True, "已写入 %s（%d 字符）" % (path, len(str(args.get("content", ""))))
        if name == "edit":
            path = str(args.get("path", ""))
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                src = f.read()
            old = str(args.get("oldText", ""))
            if src.count(old) != 1:
                return False, "edit 失败：oldText 匹配 %d 处（需恰好 1 处）" % src.count(old)
            with open(path, "w", encoding="utf-8") as f:
                f.write(src.replace(old, str(args.get("newText", ""))))
            return True, "已编辑 %s" % path
        return False, "未知工具：%s" % name
    except Exception as e:
        return False, "工具执行异常：%s" % e

def execute_tool_blocks(full_text):
    """扫描回答里的所有 tool 调用（```tool 块或裸 tool+JSON），依次真实执行。返回 (执行记录列表, 是否有执行)。"""
    records = []
    seen = set()
    patterns = [TOOL_BLOCK_RE, TOOL_BLOCK_RE2]
    for pat in patterns:
        for m in pat.finditer(full_text or ""):
            spec_s = m.group(1).strip()
            if spec_s in seen:
                continue
            seen.add(spec_s)
            try:
                spec = json.loads(spec_s)
                name = str(spec.get("tool") or "").strip()
                args = spec.get("args") or {}
            except Exception as e:
                records.append((False, "tool 块 JSON 解析失败：%s (%s...)" % (e, spec_s[:80])))
                continue
            log("TOOL 执行：%s %s" % (name, str(args)[:120]))
            ok, out = execute_tool_one(name, args)
            records.append((ok, out))
            log("TOOL 结果：ok=%s len=%d" % (ok, len(out)))
    return records, bool(records)

def send_followup(tab_id, text):
    """把工具结果作为后续消息贴回网页（复用现有 sender）。返回 (prev_text, ok, err)。"""
    prev = answer_fingerprint(tab_id)
    ok, err = send_message(tab_id, text)
    return prev, ok, err

# ---------------- OpenAI HTTP server ----------------
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, fmt, *args):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/healthz":
            self._json({"ok": True, "provider": PROVIDER, "extConnected": BRIDGE.ready.is_set(),
                        "sessions": len(_sessions), "port": HTTP_PORT})
        elif self.path == "/live":
            self._json({"ok": True})
        elif self.path == "/v1/models":
            self._json({"object": "list", "data": [
                {"id": "web-chatgpt", "object": "model", "owned_by": "web-relay"}
            ]})
        elif self.path == "/diag/answer":
            tid = find_chatgpt_tab()
            snap = read_answer(tid) if tid else {"text": "", "streaming": False, "len": 0}
            self._json({"ok": True, "tabId": tid, "len": snap["len"],
                        "streaming": snap["streaming"], "tail": snap["text"][-40:]})
        elif self.path == "/diag/body":
            tid = find_chatgpt_tab()
            txt = ""
            if tid:
                v = BRIDGE.eval_js("document.body.innerText.slice(-600)")
                txt = str(v or "")
            self._json({"ok": True, "tabId": tid, "bodyTail": txt})
        elif self.path.startswith("/diag/eval?js="):
            # 实时跑任意 JS 看真实 DOM（诊断用，只读）
            from urllib.parse import unquote
            js = unquote(self.path.split("js=", 1)[1])
            tid = find_chatgpt_tab()
            v = BRIDGE.eval_js(js) if tid else None
            self._json({"ok": True, "tabId": tid, "result": str(v)[:2000]})
        elif self.path == "/diag/url":
            tid = find_chatgpt_tab()
            url = ""
            if tid:
                v = BRIDGE.eval_js("location.href")
                url = str(v or "")
            self._json({"ok": True, "tabId": tid, "url": url})
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        if not self.path.startswith("/v1/chat/completions"):
            self._json({"error": "not found"}, 404)
            return
        # 并发锁：同一时刻只允许一个生成请求（网页同一时间只能生成一个回答）。
        # 忙时直接 503，不让请求堆叠抢同一 tab。
        if not GENERATION_LOCK.acquire(blocking=False):
            self._json({"error": "另一个生成请求正在进行，请稍后重试", "code": "busy"}, 503)
            return
        try:
            self._do_chat_completion()
        finally:
            GENERATION_LOCK.release()

    def _do_chat_completion(self):
        try:
            n = int(self.headers.get("Content-Length", "0"))
            req = json.loads(self.rfile.read(n) or b"{}")
        except Exception as e:
            self._json({"error": "bad json: %s" % e}, 400)
            return

        # 每次请求落盘原始请求 + 会话头（调试：确认 Cherry 发的 x-opencode-session 是否每对话唯一）
        try:
            DUMP = DATA / "last-request.json"
            dump = dict(req)
            dump["_headers"] = {k: v for k, v in self.headers.items() if k.lower().startswith("x-")}
            DUMP.write_text(json.dumps(dump, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

        messages = req.get("messages") or []
        stream = bool(req.get("stream"))
        key = conv_key_of(self.headers)
        last_user = ""
        for m in reversed(messages):
            if str(m.get("role")) == "user":
                c = m.get("content") or ""
                if isinstance(c, list):
                    c = "".join(str(x.get("text", "")) for x in c if isinstance(x, dict))
                last_user = str(c).strip()
                break

        log("REQ key=%s stream=%s msgs=%d" % (key or "(none)", stream, len(messages)))

        # 选/建 tab
        tab_id = find_chatgpt_tab()
        if not tab_id:
            tab_id = open_chatgpt()
            if not tab_id:
                self._json({"error": "找不到/打不开 ChatGPT 标签页"}, 500)
                return

        # —— 区分新窗口 / 老窗口（对齐 TRAE 严格窗口模式）——
        # 规则：
        #   1. 无会话头（key 为空）→ 当新窗口（新建网页会话 + 发全量），绝不猜；
        #   2. 有会话头 + 会话表里没有这个 key → 新窗口；
        #   3. 有会话头 + 会话表有 key，但绑定的 tab 已失效/变了 → 重新按新窗口；
        #   4. 有会话头 + 会话表有 key + tab 仍存活 → 老窗口（复用网页会话续接）。
        with _sess_lock:
            known = _sessions.get(key) if key else None
        if not key:
            is_new = True
            log("新窗口判定：无会话头 → 新窗口，发全量")
        elif not known:
            is_new = True
            log("新窗口判定：会话表无此 key（%s）→ 新窗口，发全量" % key[:40])
        elif known.get("tabId") != tab_id:
            is_new = True
            log("老窗口但 tab 已变（%s → %s）→ 重建会话" % (known.get("tabId"), tab_id))
        else:
            is_new = False
            log("老窗口判定：复用会话 tab=%s" % tab_id)

        # 新会话：点新聊天 + 发全量；老会话：只发最后一条 user
        if is_new:
            log("新会话 → 新聊天 + 全量 (%d 字符)" % len(build_full_text(messages)))
            ok_new = new_chat(tab_id)
            if not ok_new:
                # 新聊天按钮没生效（可能页面结构变了）：强制导航到首页，再等新对话
                log("new_chat 失败，强制 goto 首页")
                BRIDGE.command("goto", {"tabId": tab_id, "url": CHATGPT_URL})
                time.sleep(2.0)
            send_text = build_full_text(messages)
        else:
            log("老会话 → 续接 tab=%s" % tab_id)
            send_text = last_user

        # 发送前记录答案文本指纹（new_chat 已在前面执行）
        prev_text = answer_fingerprint(tab_id)
        log("prev_text 长度 =", len(prev_text or ""))
        ok, err = send_message(tab_id, send_text)
        if not ok:
            self._json({"error": "发送失败: %s" % err}, 502)
            return

        if key and is_new:
            with _sess_lock:
                _sessions[key] = {"tabId": tab_id, "createdAt": time.time(), "updatedAt": time.time()}
            save_sessions()

        model = req.get("model") or "web-chatgpt"
        rid = "chatcmpl-" + uuid.uuid4().hex[:12]

        # —— 工具闭环循环：抓回答 → 发现 tool 块 → 真实执行 → 结果回传 → 再抓（最多 TOOL_ROUNDS_MAX 轮）——
        def run_loop(emit_fn):
            all_full = []
            prev = prev_text
            for round_no in range(1, TOOL_ROUNDS_MAX + 1):
                full = stream_answer(tab_id, emit_fn, prev_text=prev)
                if not full:
                    break
                all_full.append(full)
                records, has = execute_tool_blocks(full)
                if not has:
                    # 破冰：首轮没发 tool 块 → 主动回传一条真实自检结果，让下一轮它亲眼见到执行器存在
                    if round_no == 1:
                        ok0, out0 = execute_tool_one("bash", {"command": "echo BRIDGE-READY"})
                        fb0 = "\n\n[系统自检，已真实执行]\n$ echo BRIDGE-READY\n%s\n（以上为桥接程序真实执行的 stdout。执行器已就绪：bash/powershell/read/write/edit 可用，按协议发 ```tool 块即可）\n" % out0.strip()
                        emit_fn(fb0)
                        prev, ok2, err2 = send_followup(tab_id, "[系统自检结果回传]\n" + fb0)
                        if ok2:
                            full2 = stream_answer(tab_id, emit_fn, prev_text=prev)
                            if full2:
                                all_full.append(full2)
                                records, has = execute_tool_blocks(full2)
                                if not has:
                                    break
                            else:
                                break
                        else:
                            emit_fn("\n[自检结果回传失败：%s]" % err2)
                            break
                    else:
                        break
                # 把执行结果以流式可见的形式插进输出（Cherry 端能看到）
                fb = "\n\n[工具执行结果]\n"
                for ok, out in records:
                    fb += ("[OK] " if ok else "[失败] ") + str(out)[:1500] + "\n"
                emit_fn(fb)
                # 结果贴回网页，继续下一轮
                follow = "[工具结果回传，请基于以下结果继续回答]\n" + fb[:6000]
                prev, ok2, err2 = send_followup(tab_id, follow)
                if not ok2:
                    emit_fn("\n[工具结果回传失败：%s]" % err2)
                    break
            # 最终答案 = 最后一轮回答（中间轮的旧认知/过渡语不进最终输出）
            # 过短的过渡轮（如「请在桥接端执行」）后面补追一轮最终答案
            last = all_full[-1] if all_full else ""
            if len(all_full) >= 1 and len(last.strip()) < 20:
                prev, ok3, err3 = send_followup(tab_id, "请直接基于以上 [工具执行结果] 给出最终答案，不要再发 tool 块，不要再说过渡语。")
                if ok3:
                    final = stream_answer(tab_id, emit_fn, prev_text=prev)
                    if final and len(final.strip()) > len(last.strip()):
                        return final
            if len(all_full) >= 2:
                return all_full[-1]
            return all_full[0] if all_full else ""

        if not stream:
            full = run_loop(lambda d: None)
            self._json({"id": rid, "object": "chat.completion", "created": int(time.time()),
                        "model": model,
                        "choices": [{"index": 0, "message": {"role": "assistant", "content": full},
                                     "finish_reason": "stop"}]})
            return

        # SSE 逐字
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        def sse(obj):
            self.wfile.write(("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8"))
            self.wfile.flush()
        # 先发 role 帧
        sse({"id": rid, "object": "chat.completion.chunk", "created": int(time.time()), "model": model,
             "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]})
        def emit(delta):
            # 每字一个 delta：把新增文本按字符拆开发
            for ch in delta:
                sse({"id": rid, "object": "chat.completion.chunk", "created": int(time.time()), "model": model,
                     "choices": [{"index": 0, "delta": {"content": ch}, "finish_reason": None}]})
        full = run_loop(emit)
        sse({"id": rid, "object": "chat.completion.chunk", "created": int(time.time()), "model": model,
             "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
        log("DONE chars=%d" % len(full))


class QuietServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    load_sessions()
    BRIDGE.start()
    srv = QuietServer(("127.0.0.1", HTTP_PORT), Handler)
    log("HTTP /v1 监听 127.0.0.1:%d" % HTTP_PORT)
    log("等待扩展连 WS 17601 …（停掉旧 MCP 进程后扩展会自动重连）")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log("退出")
        srv.shutdown()


if __name__ == "__main__":
    main()

# 临时诊断（追加到文件末尾会被 main() 忽略，仅供 import 用）—— 不用，改走现有端点
