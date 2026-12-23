# -*- coding: utf-8 -*-
"""网页 AI 专门窗口（渲染窗口）。

Ha 只在这个窗口打字、看回复/任务单/回执；真实 DeepSeek/Gemini 聊天窗口
被本窗口同位置同大小盖住（或在后台），传送走 AI好帮手 ai_chat（后台），
任务单投签到中心 inbox、回执自动发回网页 AI 续跑。

小桥端口说明：AI好帮手小桥 17601-17610 一次全占。若 Cherry 的
ai-browser-helper MCP 正在跑，端口被占，本窗口连不上扩展——状态灯会提示
先在 Cherry 关掉那个 MCP，再点「连接好帮手」。
"""
import ctypes
import json
import os
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
HUB = os.path.dirname(HERE) if os.path.basename(HERE) == "hub" else HERE
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HUB, "hub"))

from PyQt5.QtCore import Qt, QTimer, pyqtSignal, QObject  # noqa: E402
from PyQt5.QtGui import QFont  # noqa: E402
from PyQt5.QtWidgets import (  # noqa: E402
    QApplication, QCheckBox, QComboBox, QHBoxLayout, QLabel, QMessageBox,
    QPlainTextEdit, QPushButton, QTextBrowser, QVBoxLayout, QWidget,
)

import webai_core as core  # noqa: E402

NODE = r"C:\Program Files\nodejs\node.exe"
BRIDGE_JS = r"D:\ai-browser-helper\mcp-bridge\index.js"
PROVIDERS = {"DeepSeek": "deepseek", "Gemini": "gemini"}
TITLE_HINTS = {"deepseek": ("DeepSeek", "deepseek"), "gemini": ("Gemini", "gemini")}

STYLE = """
QWidget { background:#f5f7fa; color:#1c2733; font-family:"Microsoft YaHei UI"; font-size:14px; }
QTextBrowser { background:#ffffff; border:1px solid #d7dee8; border-radius:10px; padding:10px; }
QPlainTextEdit { background:#ffffff; border:1px solid #d7dee8; border-radius:10px; padding:8px; }
QPushButton { background:#2f7cf6; color:#ffffff; border:none; border-radius:8px; padding:8px 18px; }
QPushButton:disabled { background:#b9c6d6; }
QPushButton#stop { background:#e5534b; }
QPushButton#plain { background:#e8eef6; color:#1c2733; }
QComboBox { background:#ffffff; border:1px solid #d7dee8; border-radius:8px; padding:6px; }
"""


class McpClient:
    """极简 MCP stdio 客户端：拉起 AI好帮手小桥，调 ai_chat。"""

    def __init__(self):
        self.proc = None
        self._id = 0
        self._lock = threading.Lock()

    def start(self):
        if self.proc and self.proc.poll() is None:
            return True, "已连接"
        open_ports = core.bridge_ports_open()
        if len(open_ports) >= 10:
            return False, ("小桥端口被占（多半 Cherry 的 ai-browser-helper MCP 在跑）。"
                           "先在 Cherry 设置→MCP 关掉它，再点连接。")
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        self.proc = subprocess.Popen(
            [NODE, BRIDGE_JS], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
            creationflags=(flags) | 0x08000000)
        self._call("initialize", {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "webai-window", "version": "1.0"}})
        self._notify("notifications/initialized", {})
        return True, "小桥已拉起"

    def _send(self, obj):
        self.proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def _notify(self, method, params):
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _call(self, method, params, timeout=300):
        with self._lock:
            self._id += 1
            rid = self._id
            self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
            result = {}

            def reader():
                while True:
                    line = self.proc.stdout.readline()
                    if not line:
                        result["error"] = "小桥进程退出"
                        return
                    try:
                        msg = json.loads(line)
                    except Exception:
                        continue
                    if msg.get("id") == rid:
                        result["msg"] = msg
                        return

            t = threading.Thread(target=reader, daemon=True)
            t.start()
            t.join(timeout)
            if "msg" not in result:
                raise TimeoutError(result.get("error") or "等小桥回复超时")
            msg = result["msg"]
            if "error" in msg:
                raise RuntimeError(str(msg["error"])[:500])
            return msg.get("result") or {}

    def browsers(self):
        res = self._call("tools/call", {"name": "browsers", "arguments": {}})
        return _tool_text(res)

    def ai_chat(self, provider, message):
        res = self._call("tools/call", {
            "name": "ai_chat",
            "arguments": {"provider": provider, "message": message}}, timeout=600)
        return _tool_text(res)

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        self.proc = None


def _tool_text(res):
    parts = []
    for item in (res or {}).get("content") or []:
        if item.get("type") == "text":
            parts.append(item.get("text") or "")
    return "\n".join(parts)


def find_chat_window(provider):
    """找真实聊天窗口（标题含 DeepSeek/Gemini），返回 (x,y,w,h,title)。"""
    hints = TITLE_HINTS.get(provider, ())
    found = []
    user32 = ctypes.windll.user32

    class RECT(ctypes.Structure):
        _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long),
                    ("r", ctypes.c_long), ("b", ctypes.c_long)]

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value
        if any(h in title for h in hints) and "签到中心" not in title \
                and "网页 AI" not in title:
            rect = RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            w, h = rect.r - rect.l, rect.b - rect.t
            if w > 300 and h > 300:
                found.append((rect.l, rect.t, w, h, title))
        return True

    user32.EnumWindows(cb, 0)
    return found[0] if found else None


class Signals(QObject):
    event = pyqtSignal(str, str)
    status = pyqtSignal(str)
    done = pyqtSignal()
    confirm = pyqtSignal(object, object)  # task, result_holder(dict)


KIND_LABEL = {"me": "🧑 我", "ai": "🤖 网页 AI", "task": "📋 任务单",
              "receipt": "🧾 回执", "system": "⚙ 系统"}


class WebAiWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("网页 AI · 专门窗口")
        self.resize(760, 820)
        self.setStyleSheet(STYLE)
        self.mcp = McpClient()
        self.sig = Signals()
        self.sig.event.connect(self._show)
        self.sig.status.connect(self._set_status)
        self.sig.done.connect(self._on_done)
        self.sig.confirm.connect(self._confirm_dangerous)
        self._stop = threading.Event()
        self._manual_sent = set()
        self._build()
        for row in core.load_history(60):
            self._show(row.get("kind", "system"), row.get("text", ""), save=False)
        self._refresh_lights()
        timer = QTimer(self)
        timer.timeout.connect(self._refresh_lights)
        timer.start(5000)

    def _build(self):
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.provider_box = QComboBox()
        self.provider_box.addItems(list(PROVIDERS))
        top.addWidget(QLabel("网页 AI："))
        top.addWidget(self.provider_box)
        self.light_hub = QLabel("签到中心 ●")
        self.light_bridge = QLabel("好帮手 ●")
        top.addWidget(self.light_hub)
        top.addWidget(self.light_bridge)
        self.topmost = QCheckBox("置顶盖住真实窗口")
        self.topmost.setChecked(True)
        self.topmost.toggled.connect(self._apply_topmost)
        top.addWidget(self.topmost)
        top.addStretch(1)
        lay.addLayout(top)

        row2 = QHBoxLayout()
        for text, fn in (("连接好帮手", self._connect),
                         ("盖住真实聊天窗口", self._cover),
                         ("发送说明书", self._send_manual),
                         ("演示假闭环", self._demo)):
            b = QPushButton(text)
            b.setObjectName("plain")
            b.clicked.connect(fn)
            row2.addWidget(b)
        row2.addStretch(1)
        lay.addLayout(row2)

        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(False)
        lay.addWidget(self.view, 1)
        self.status = QLabel("就绪。先打开浏览器里的 DeepSeek/Gemini 聊天页，再点「连接好帮手」。")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

        bottom = QHBoxLayout()
        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("在这里打字，点发送。真实聊天窗口不用碰。")
        self.input.setFixedHeight(72)
        bottom.addWidget(self.input, 1)
        self.send_btn = QPushButton("发送")
        self.send_btn.clicked.connect(self._send)
        bottom.addWidget(self.send_btn)
        self.stop_btn = QPushButton("停止")
        self.stop_btn.setObjectName("stop")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(lambda: self._stop.set())
        bottom.addWidget(self.stop_btn)
        lay.addLayout(bottom)

    # —— 显示 ——
    def _show(self, kind, text, save=True):
        label = KIND_LABEL.get(kind, kind)
        safe = (text or "").replace("&", "&amp;").replace("<", "&lt;") \
            .replace(">", "&gt;").replace("\n", "<br>")
        self.view.append("<p><b>%s</b><br>%s</p>" % (label, safe))
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.maximum())
        if save:
            core.log_event(kind, text)

    def _set_status(self, text):
        self.status.setText(text)

    def _refresh_lights(self):
        green = core.hub_green()
        self.light_hub.setStyleSheet("color:%s" % ("#1a9e54" if green else "#d64545"))
        connected = self.mcp.proc is not None and self.mcp.proc.poll() is None
        self.light_bridge.setStyleSheet("color:%s" % ("#1a9e54" if connected else "#d64545"))

    def _apply_topmost(self, on):
        flags = self.windowFlags()
        if on:
            self.setWindowFlags(flags | Qt.WindowStaysOnTopHint)
        else:
            self.setWindowFlags(flags & ~Qt.WindowStaysOnTopHint)
        self.show()

    def _cover(self):
        provider = PROVIDERS[self.provider_box.currentText()]
        found = find_chat_window(provider)
        if not found:
            self._set_status("没找到真实聊天窗口：先在浏览器打开 %s 聊天页（窗口别最小化）。"
                             % self.provider_box.currentText())
            return
        x, y, w, h, title = found
        self.setGeometry(x, y, w, h)
        self._apply_topmost(self.topmost.isChecked())
        self.raise_()
        self.activateWindow()
        self._set_status("已盖住真实窗口「%s」（同位置同大小）。你只看这个窗口就行。" % title)

    # —— 连接 / 发送 ——
    def _connect(self):
        def work():
            try:
                ok, msg = self.mcp.start()
                if ok:
                    msg += "；浏览器：" + (self.mcp.browsers()[:200] or "（扩展还没连上，等几秒再看）")
                self.sig.status.emit(msg)
            except Exception as ex:
                self.sig.status.emit("连接失败：%s" % ex)
        threading.Thread(target=work, daemon=True).start()

    def _provider(self):
        return PROVIDERS[self.provider_box.currentText()]

    def _send_manual(self):
        try:
            with open(core.MANUAL, encoding="utf-8") as f:
                manual = f.read()
        except Exception as ex:
            self._set_status("说明书读不到：%s" % ex)
            return
        self._manual_sent.add(self._provider())
        self._start_loop("先看说明书，之后按说明书下任务单。\n\n" + manual, show_as_me=False)

    def _send(self):
        text = self.input.toPlainText().strip()
        if not text:
            return
        self.input.clear()
        self._show("me", text)
        self._start_loop(text, show_as_me=False)

    def _demo(self):
        """假闭环演示：假回复带任务单→真投签到中心→回执→假回填。"""
        self._show("me", "（演示）让假 AI 下一张打印任务单")
        replies = iter([
            '好的，我下单。\n```json\n{"id":"webai-demo-%d","type":"python",'
            '"cmd":"打印一句话","accept":"stdout 含 ok","code":"print(\'ok-demo\')"}\n```'
            % int(__import__("time").time()),
            "回执收到了，stdout 里有 ok-demo，演示完成。"])

        def fake_send(_msg):
            return next(replies, "演示结束。")
        self._run_in_thread(fake_send, "演示消息")

    def _start_loop(self, text, show_as_me=True):
        if show_as_me:
            self._show("me", text)
        provider = self._provider()

        def send_to_ai(msg):
            ok, info = self.mcp.start()
            if not ok:
                raise RuntimeError(info)
            return self.mcp.ai_chat(provider, msg)
        self._run_in_thread(send_to_ai, text)

    def _run_in_thread(self, send_to_ai, first_message):
        self._stop.clear()
        self.send_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self._set_status("跑着呢…回复/任务单/回执都会显示在这里。")

        def confirm(task):
            holder = {}
            done = threading.Event()
            holder["event"] = done
            self.sig.confirm.emit(task, holder)
            done.wait(300)
            return bool(holder.get("yes"))

        def work():
            try:
                core.run_loop(
                    first_message, send_to_ai,
                    on_event=lambda k, t: self.sig.event.emit(k, t),
                    confirm_dangerous=confirm,
                    should_stop=self._stop.is_set)
            except Exception as ex:
                self.sig.event.emit("system", "出错了：%s" % ex)
            finally:
                self.sig.done.emit()
        threading.Thread(target=work, daemon=True).start()

    def _confirm_dangerous(self, task, holder):
        ans = QMessageBox.question(
            self, "危险任务单，要执行吗？",
            "网页 AI 下了一张危险任务单：\n\n%s\n\n点 Yes 才执行，No 就跳过。"
            % json.dumps(task, ensure_ascii=False, indent=2)[:800])
        holder["yes"] = ans == QMessageBox.Yes
        holder["event"].set()

    def _on_done(self):
        self.send_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self._set_status("停下了。接着打字发送就行。")
        self._refresh_lights()

    def closeEvent(self, ev):
        self._stop.set()
        self.mcp.stop()
        super().closeEvent(ev)


def main():
    app = QApplication(sys.argv)
    app.setFont(QFont("Microsoft YaHei UI", 10))
    w = WebAiWindow()
    w._apply_topmost(True)
    w.show()
    w.raise_()
    w.activateWindow()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
