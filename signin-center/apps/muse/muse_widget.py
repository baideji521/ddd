# -*- coding: utf-8 -*-
"""Muse 账号切换挂件（PyQt5）——布局对齐千问挂件 qwen_work_widget。

千问同款结构：
  标题行（Muse 账号 + 刷新 + ≫）
  副标题（客户端在没在跑 / 登录状态）
  账号卡片列表（名字=备注，没有备注就显示别名；双击名字改备注）
  底部右侧按钮（登录新账号… / 自动识别并保存）
  底部状态行（更新于 —）

菜单（≫）：刷新当前账号（自动识别）/ 删除账号 / 清除本地凭证（换设备码）
"""
import os
import sys
import threading
import time

from PyQt5.QtCore import QPoint, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMenu, QPushButton,
                             QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

HERE = os.path.dirname(os.path.abspath(__file__))
HUB_ROOT = os.path.dirname(os.path.dirname(HERE))
for _p in (HERE, HUB_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from hub import theme          # noqa: E402
import muse_switch as MS       # noqa: E402

T = theme.T
FONT = theme.FONT


def _bj(fmt="%H:%M:%S"):
    return time.strftime(fmt, time.gmtime(time.time() + 8 * 3600))


class Card(QFrame):
    """千问同款卡片：上行「名字 + 状态 + 切换」，下行「user_id」。"""

    switch_clicked = pyqtSignal(object)
    rename_clicked = pyqtSignal(object)

    def __init__(self, meta: dict, is_current: bool, on_switch, on_rename):
        super().__init__()
        self.setObjectName("card")
        self.meta = meta
        self.alias = meta.get("alias") or "?"
        self.note = (meta.get("note") or "").strip()
        self._on_switch = on_switch
        self._on_rename = on_rename

        outer = QVBoxLayout(self)
        outer.setContentsMargins(11, 8, 9, 8)
        outer.setSpacing(3)

        top = QHBoxLayout()
        top.setSpacing(5)

        # 名字：有备注就显示备注，没有显示别名
        self.lb_name = QLabel(self.note or self.alias)
        self.lb_name.setObjectName("name")
        self.lb_name.setToolTip("双击可改备注名（当前别名：%s）" % self.alias)
        self.lb_name.setCursor(Qt.PointingHandCursor)
        self.lb_name.mouseDoubleClickEvent = self._dblclick
        # 挂件窄，字号比三件套主题小一号，横向拉小也不裁字
        self.lb_name.setStyleSheet(
            "font-size:9pt;font-weight:700;color:%s;background:transparent;border:none;" % T["ink"])
        self.lb_name.setMinimumWidth(0)
        self.lb_name.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.lb_name.setWordWrap(False)
        top.addWidget(self.lb_name, 1)

        self.lb_tag = QLabel("当前" if is_current else "已绑定")
        self.lb_tag.setObjectName("tag_cur" if is_current else "tag_ok")
        # 固定宽度并居中，避免文字被压扁显示不全
        self.lb_tag.setAlignment(Qt.AlignCenter)
        self.lb_tag.setMinimumWidth(52 if is_current else 62)
        self.lb_tag.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        top.addWidget(self.lb_tag)

        if not is_current:
            self.btn_switch = QPushButton("切换")
            self.btn_switch.setObjectName("switch")
            self.btn_switch.setCursor(Qt.PointingHandCursor)
            self.btn_switch.setFixedSize(66, 22)
            self.btn_switch.clicked.connect(lambda: self._on_switch(self.alias))
            top.addWidget(self.btn_switch)
        else:
            self.btn_switch = None
        outer.addLayout(top)

        bottom = QHBoxLayout()
        bottom.setSpacing(5)
        uid = meta.get("user_id") or "—"
        self.lb_detail = QLabel("user_id %s · 别名 %s" % (uid, self.alias))
        self.lb_detail.setObjectName("detail")
        self.lb_detail.setStyleSheet(
            "font-size:8pt;color:%s;background:transparent;border:none;" % T["ink_2"])
        self.lb_detail.setMinimumWidth(0)
        bottom.addWidget(self.lb_detail, 1)
        outer.addLayout(bottom)

    def _dblclick(self, ev):
        if ev.button() == Qt.LeftButton and self._on_rename is not None:
            self._on_rename(self.alias)
        ev.accept()


class MuseWidget(QWidget):
    sig_reload = pyqtSignal()
    sig_done = pyqtSignal(str, bool, str)   # (alias, ok, message)

    def __init__(self):
        super().__init__()
        self.setObjectName("root")
        self._busy = False
        self._card_widgets = []

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        # ---- 标题行（对齐千问：标题 + 刷新 + ≫）
        head = QHBoxLayout()
        head.setSpacing(6)
        self.lb_title = QLabel("Muse 账号")
        self.lb_title.setObjectName("title")
        head.addWidget(self.lb_title)
        head.addStretch(1)
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_refresh.clicked.connect(self.reload)
        head.addWidget(self.btn_refresh)
        root.addLayout(head)

        # ---- 副标题
        self.lb_sub = QLabel("读取本机客户端登录态…")
        self.lb_sub.setObjectName("subtitle")
        root.addWidget(self.lb_sub)

        # ---- 账号卡片列表
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.holder = QWidget()
        self.holder.setObjectName("holder")
        self.hlay = QVBoxLayout(self.holder)
        self.hlay.setContentsMargins(0, 0, 2, 0)
        self.hlay.setSpacing(7)
        self.hlay.addStretch(1)
        self.scroll.setWidget(self.holder)
        self.scroll.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        root.addWidget(self.scroll, 1)

        # ---- 底部右侧：只放 ≫ 菜单（自动识别并保存 / 登录新账号都在菜单里）
        foot_btn = QHBoxLayout()
        foot_btn.setSpacing(6)
        foot_btn.addStretch(1)
        self.btn_more = QPushButton("≫")
        self.btn_more.setFixedWidth(40)
        self.btn_more.setCursor(Qt.PointingHandCursor)
        self.btn_more.setToolTip("账号菜单：自动识别并保存 / 登录新账号 / 删除账号 / 换设备码")
        self.btn_more.clicked.connect(self.show_menu)
        foot_btn.addWidget(self.btn_more)
        root.addLayout(foot_btn)

        # ---- 底部状态行（对齐千问的「更新于 —」）
        self.lb_foot = QLabel("更新于 —")
        self.lb_foot.setObjectName("subtitle")
        root.addWidget(self.lb_foot)

        self.sig_reload.connect(self.reload)
        self.sig_done.connect(self._on_switch_done)
        QTimer.singleShot(50, self.reload)

    # ------------------------------------------------------------------ 刷新
    def reload(self):
        try:
            cur = MS.current_identity()
            running = MS.client_running()
            accs = MS.list_accounts()
        except Exception as e:
            self.lb_sub.setText("读取失败：%s" % e)
            return

        cur_uid = cur.get("user_id", "") if cur.get("ok") else ""
        cur_alias = ""
        for a in accs:
            if cur_uid and a.get("user_id") == cur_uid:
                cur_alias = a.get("alias", "")
                break

        if cur.get("ok"):
            self.lb_sub.setText("客户端%s · 已登录%s" % (
                "在运行" if running else "未运行",
                ("（账号 %s）" % (cur_alias or cur_uid)) if (cur_alias or cur_uid) else ""))
        elif running:
            self.lb_sub.setText("客户端在运行 · 未登录（点「登录新账号…」去登录）")
        else:
            self.lb_sub.setText("客户端未运行")

        self._clear_cards()
        if not accs:
            empty = QLabel("还没有账号快照。登录 Muse 后点右下角「自动识别并保存」。")
            empty.setObjectName("detail")
            empty.setWordWrap(True)
            self.hlay.insertWidget(0, empty)
            self._card_widgets.append(empty)
            self.lb_foot.setText("更新于 %s" % _bj())
            return

        for a in accs:
            c = Card(a, bool(cur_uid) and a.get("user_id") == cur_uid,
                     self._ask_switch, self._ask_note)
            self.hlay.insertWidget(self.hlay.count() - 1, c)
            self._card_widgets.append(c)
        self.lb_foot.setText("更新于 %s" % _bj())

    def _clear_cards(self):
        for w in self._card_widgets:
            w.setParent(None)
            w.deleteLater()
        self._card_widgets = []

    # ------------------------------------------------------------------ 备注
    def _ask_note(self, alias):
        """双击名字：改备注名（备注=显示名，清空就回到别名）。"""
        from PyQt5.QtWidgets import QInputDialog
        try:
            cur_note = MS.get_note(alias) if hasattr(MS, "get_note") else ""
        except Exception:
            cur_note = ""
        text, ok = QInputDialog.getText(
            self, "改备注名",
            "「%s」的备注（显示在卡片上，比如邮箱/用途；留空显示别名 %s）：" % (alias, alias),
            text=cur_note)
        if not ok:
            return
        try:
            MS.set_note(alias, text)
        except Exception as e:
            from PyQt5.QtWidgets import QMessageBox
            QMessageBox.warning(self, "改备注名", str(e))
            return
        self.reload()

    # ------------------------------------------------------------------ 菜单
    def show_menu(self):
        """与千问同款：刷新当前账号（自动识别）/ 删除账号 / 清除本地凭证（换设备码）。"""
        menu = QMenu(self)

        def add(text, fn):
            def _safe(checked=False, _fn=fn, _t=text):
                try:
                    _fn()
                except Exception as e:
                    from PyQt5.QtWidgets import QMessageBox
                    QMessageBox.warning(self, _t, "执行失败：%s: %s" % (type(e).__name__, e))
            menu.addAction(text).triggered.connect(_safe)

        add("自动识别并保存（刷新当前账号）", self.refresh_current)
        add("删除账号", self._ask_remove)
        add("登录新账号（清凭证+换设备码）", self._ask_clear)
        menu.addSeparator()
        add("刷新列表", self.reload)
        btn = self.sender()
        # 从右下角菜单向上弹，避免弹到窗口外面
        if btn:
            menu.exec_(btn.mapToGlobal(btn.rect().topLeft() - QPoint(0, menu.sizeHint().height())))
        else:
            menu.exec_(self.mapToGlobal(self.rect().bottomRight()))

    def refresh_current(self):
        """自动识别当前客户端登录的账号：见过就刷新快照，没见过自动新增。"""
        if self._busy:
            from PyQt5.QtWidgets import QMessageBox
            QMessageBox.information(self, "刷新当前账号", "上一个操作还没完成，请稍等。")
            return
        self._busy = True
        self.lb_foot.setText("正在识别当前账号并保存快照…")

        def work():
            try:
                r = MS.sync_current()
                act = "已新增" if r.get("action") == "added" else "已刷新"
                self.sig_done.emit(r["alias"], True,
                                   "%s账号 %s（user_id %s）" % (act, r["alias"], r["user_id"]))
            except Exception as e:
                self.sig_done.emit("", False, str(e))

        threading.Thread(target=work, name="muse-sync", daemon=True).start()

    def _ask_remove(self):
        from PyQt5.QtWidgets import QInputDialog, QMessageBox
        accs = MS.list_accounts()
        cur = MS.current_identity()
        cur_uid = cur.get("user_id", "") if cur.get("ok") else ""
        cands = [a for a in accs if a.get("user_id") != cur_uid]
        if not cands:
            QMessageBox.information(self, "删除账号", "没有可删除的账号（当前登录的这个不能删）。")
            return
        names = [a.get("alias") for a in cands]
        alias, ok = QInputDialog.getItem(self, "删除账号",
                                         "选一个要删除的快照（只删本地快照，不动客户端）：",
                                         names, 0, False)
        if not ok:
            return
        ans = QMessageBox.question(self, "删除账号", "确定删除账号快照「%s」吗？" % alias,
                                   QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return
        try:
            MS.remove_account(alias)
        except Exception as e:
            QMessageBox.warning(self, "删除账号", str(e))
            return
        self.reload()

    # ------------------------------------------------------------------ 清凭据登录新号
    def _ask_clear(self):
        from PyQt5.QtWidgets import QMessageBox
        if self._busy:
            QMessageBox.information(self, "登录新账号", "上一次操作还没完成，请稍等。")
            return
        cur = MS.current_identity()
        cur_alias = ""
        if cur.get("ok"):
            for a in MS.list_accounts():
                if a.get("user_id") == cur.get("user_id"):
                    cur_alias = a.get("alias", "")
                    break
            if not cur_alias:
                QMessageBox.information(
                    self, "登录新账号",
                    "当前账号（user_id %s）还没保存过快照。\n"
                    "请先点「自动识别并保存」把它存下来，再点这个按钮，否则清掉就找不回来了。"
                    % cur.get("user_id"))
                return
        ans = QMessageBox.question(
            self, "登录新账号",
            "会清掉本地登录态（不吊销已绑定快照）、换一套新的本机设备码，"
            "并重启到登录页。\n然后在 Muse 客户端里用另一个账号登录，再回来点「自动识别并保存」。"
            "\n\n继续吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return
        self._busy = True
        self.lb_foot.setText("正在清本地凭据并重启到登录页…")

        def work():
            try:
                if cur_alias:
                    try:
                        MS.bind_current(cur_alias, force=True, restart_if_needed=False)
                    except Exception:
                        pass
                r = MS.clear_local_credentials()
                msg = "已清本地凭据并重启，请在客户端登录新账号"
                if r.get("device_changed"):
                    msg += "（设备码已换新）"
                self.sig_done.emit("", True, msg)
            except Exception as e:
                self.sig_done.emit("", False, str(e))

        threading.Thread(target=work, name="muse-clear", daemon=True).start()

    # ------------------------------------------------------------------ 切换
    def _ask_switch(self, alias):
        from PyQt5.QtWidgets import QMessageBox
        if self._busy:
            QMessageBox.information(self, "切换账号", "上一次切换还没完成，请稍等。")
            return
        try:
            src = MS.APPDIR / alias
            meta = MS._read_meta(src) if (src / "meta.json").exists() else {"alias": alias}
            show = (meta.get("note") or "").strip() or alias
        except Exception:
            show = alias
        ans = QMessageBox.question(
            self, "切换账号",
            "要切到「%s」吗？\n\n这会关闭当前 Muse 客户端、写入该账号的登录态再重启。" % show,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ans != QMessageBox.Yes:
            return
        self._busy = True
        self.btn_refresh.setEnabled(False)
        self.lb_foot.setText("正在切换到「%s」…（退出 → 写凭据 → 重启 → 校验）" % show)

        def work():
            try:
                r = MS.switch_to(alias)
                if r.get("ok"):
                    msg = "已切到 %s" % show if not r.get("noop") else (r.get("msg") or "已经是这个账号")
                    self.sig_done.emit(alias, True, msg)
                else:
                    msg = r.get("error") or "切换失败"
                    if r.get("rolled_back"):
                        msg += "（已回滚到原来的账号）"
                    self.sig_done.emit(alias, False, msg)
            except Exception as e:
                self.sig_done.emit(alias, False, str(e))

        threading.Thread(target=work, name="muse-switch", daemon=True).start()

    def _on_switch_done(self, alias, ok, msg):
        from PyQt5.QtWidgets import QMessageBox
        self._busy = False
        self.btn_refresh.setEnabled(True)
        self.lb_foot.setText(("✓ " if ok else "✗ ") + msg)
        self.reload()
        self.lb_foot.setText(("✓ " if ok else "✗ ") + msg)
        if not ok:
            QMessageBox.warning(self, "切换账号", msg)


def main():
    from PyQt5.QtGui import QFont
    from PyQt5.QtWidgets import QApplication
    app = QApplication(sys.argv)
    app.setFont(QFont(FONT, 10))
    w = MuseWidget()
    w.setStyleSheet(theme.widget_qss())
    w.resize(380, 520)
    w.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
