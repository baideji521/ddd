# -*- coding: utf-8 -*-
# 由 _tests/sync_widget_qss.py 从 hub/theme.py 生成，别手改；
# 要调样式请改 hub/theme.py 再跑一次同步。
"""WorkBuddy 挂件样式表副本（源：hub/theme.py）。

WorkBuddy 的界面代码是 widget_qt_orig.bin（Python 3.13 字节码），
合集在 panels/work.py 里用运行时覆盖的方式换掉它的 QSS，
本文件只是同一份样式的可读副本，便于单独调试。
"""
QSS = """
/* ---------- 基底 ---------- */
QWidget { font-family: '%s'; font-size: 10pt; color: #161B22; }
#root {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #F7F9FC, stop:0.55 #EFF3F8,
                stop:1 #EBF0F7);
}
#header { background: transparent; }

/* ---------- 标题区：字号收回一点，靠字重和字距拉开层级 ---------- */
#title {
    font-size: 14pt; font-weight: 700; color: #161B22;
    letter-spacing: 0.3px;
    border-left: 3px solid #2F6FED;   /* 品牌强调竖条：默认态即可见 */
    padding-left: 9px;
}
#subtitle { color: #8892A0; font-size: 9pt; }

/* ---------- 卡片：白面 + 1px 描边 + 极浅纵向渐变，hover 提描边 ---------- */
#card {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #FFFFFF, stop:1 #FAFBFD);
    border: 1px solid #D3DBE6;
    border-radius: 11px;
    padding: 10px 12px;
}
#card:hover { border-color: #C3D6FA; background: #F3F7FD; }
#name { font-weight: 700; font-size: 10.5pt; color: #161B22;
        letter-spacing: 0.2px; background: transparent; border: none; }
#detail { color: #4A5460; font-size: 9pt;
          background: transparent; border: none; }

/* ---------- 状态胶囊：整张挂件的视觉重点，一眼分清签没签 ---------- */
#tag_ok  { color: #12A150; background: #E6F6EC; border: 1px solid #BCE3CC; border-radius: 999px; padding: 2px 9px; font-size: 8.5pt; font-weight: 600; }
#tag_no  { color: #D9860B; background: #FCF2DE; border: 1px solid #F2DCAB; border-radius: 999px; padding: 2px 9px; font-size: 8.5pt; font-weight: 600; }
#tag_err { color: #D6455D; background: #FCEBEE; border: 1px solid #F5C8D0; border-radius: 999px; padding: 2px 9px; font-size: 8.5pt; font-weight: 600; }
#tag_cur { color: #FFFFFF; background: #2F6FED; border: 1px solid #2F6FED; border-radius: 999px; padding: 2px 9px; font-size: 8.5pt; font-weight: 600; }

/* ---------- 次级按钮（刷新 / ··· / ≫） ---------- */
QPushButton {
    background: #FFFFFF; border: 1px solid #D3DBE6;
    border-radius: 8px;
    padding: 6px 13px; color: #4A5460; font-size: 9.5pt;
}
QPushButton:hover { background: #E9F0FE; border-color: #C3D6FA;
                    color: #2F6FED; }
QPushButton:pressed { background: #D8E5FD; }
QPushButton:disabled { color: #AAB3BF; background: #F4F6F9;
                       border-color: #EAEEF3; }

/* 主操作：唯一的实心强调块，配 1px 深描边做「厚度」 */
QPushButton#primary {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #2F6FED, stop:1 #1B57CF);
    color: #ffffff; border: 1px solid #154AB4;
    border-radius: 8px;
    padding: 6px 15px; font-weight: 700; font-size: 9.5pt;
}
QPushButton#primary:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #3F7CF5, stop:1 #1B57CF);
    border-color: #154AB4; color: #ffffff; }
QPushButton#primary:pressed { background: #154AB4; border-color: #154AB4; }
QPushButton#primary:disabled { background: #DCE3EC; color: #98A2AE; border-color: #D3DBE4; }

/* 完成态：不再是一坨灰，改成绿色描边胶囊，读作「今天齐了」 */
QPushButton#done {
    background: #E6F6EC; color: #12A150;
    border: 1px solid #BCE3CC; border-radius: 8px;
    padding: 6px 15px; font-weight: 600; font-size: 9.5pt; }
QPushButton#done:hover { background: #DAF0E3; border-color: #12A150; color: #12A150; }
QPushButton#done:disabled { background: #E6F6EC; color: #12A150;
                            border-color: #BCE3CC; }

/* 卡片内的小动作：软蓝胶囊 */
QPushButton#switch {
    background: #E9F0FE; color: #2F6FED; border: 1px solid transparent;
    border-radius: 999px; padding: 2px 10px; font-size: 8.5pt;
    font-weight: 600; }
QPushButton#switch:hover { background: #D8E5FD; border-color: #C3D6FA;
                           color: #1B57CF; }
QPushButton#switch:pressed { background: #D8E5FD; }
QPushButton#switch:disabled { color: #AAB3BF; background: #F4F6F9;
                              border-color: #E3E9F1; }

/* ---------- 工具按钮（置顶）：做成描边胶囊，选中态填主色 ---------- */
QToolButton {
    background: #FFFFFF; border: 1px solid #D3DBE6;
    border-radius: 999px; padding: 4px 11px;
    color: #4A5460; font-size: 9pt; }
QToolButton:hover { background: #E9F0FE; border-color: #C3D6FA;
                    color: #2F6FED; }
QToolButton:pressed { background: #D8E5FD; }
QToolButton#top { padding: 3px 11px; font-size: 9pt; color: #4A5460; }
QToolButton#top:checked { background: #2F6FED; color: #ffffff;
                          border-color: #1B57CF; font-weight: 600; }
QToolButton#top:checked:hover { background: #1B57CF; }

/* ---------- 勾选框 ---------- */
QCheckBox { font-size: 9pt; color: #4A5460; spacing: 6px; }
QCheckBox::indicator {
    width: 14px; height: 14px; border-radius: 4px;
    border: 1px solid #D3DBE6; background: #FFFFFF;
}
QCheckBox::indicator:hover { border-color: #2F6FED; background: #E9F0FE; }
QCheckBox::indicator:checked {
    border-color: #2F6FED; background: #2F6FED;
}
QCheckBox::indicator:checked:hover { background: #1B57CF; }
QCheckBox::indicator:disabled { border-color: #E3E9F1; background: #F4F6F9; }
QCheckBox:disabled { color: #AAB3BF; }

/* ---------- 滚动区 / 滚动条：8px 细条，滑过才变深 ---------- */
QScrollArea { border: none; background: transparent; }
/* 滚动区内容容器：若在容器上单独写裸的 transparent 背景规则，
   它会被 Qt 当作通配规则应用到所有后代，盖掉状态胶囊的实心底。
   统一在这里声明，容器只挂 objectName。 */
#holder { background: transparent; }
QScrollBar:vertical { width: 9px; background: transparent; margin: 3px 2px 3px 1px; }
QScrollBar::handle:vertical { background: #CFD8E4; border-radius: 3px; min-height: 26px; }
QScrollBar::handle:vertical:hover { background: #C3D6FA; }
QScrollBar:horizontal { height: 9px; background: transparent; margin: 1px 3px 1px 2px; }
QScrollBar::handle:horizontal { background: #CFD8E4; border-radius: 3px; min-width: 26px; }
QScrollBar::handle:horizontal:hover { background: #C3D6FA; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

/* ---------- 菜单：更宽的留白 + 圆角胶囊选中 ---------- */
QMenu {
    background: #FFFFFF; border: 1px solid #E3E9F1;
    border-radius: 10px; padding: 6px;
}
QMenu::item { padding: 7px 22px 7px 14px; border-radius: 6px; color: #4A5460;
              font-size: 9.5pt; }
QMenu::item:selected { background: #E9F0FE; color: #2F6FED; }
QMenu::item:disabled { color: #AAB3BF; }
QMenu::separator { height: 1px; background: #E3E9F1; margin: 5px 8px; }

/* ---------- 文本框 / 提示 ---------- */
QTextBrowser, QPlainTextEdit, QPlainText, QTextEdit {
    background: #FFFFFF; border: 1px solid #E3E9F1;
    border-radius: 11px; font-size: 9pt; color: #4A5460;
    padding: 6px; }
QLineEdit {
    background: #FFFFFF; border: 1px solid #D3DBE6;
    border-radius: 8px; padding: 5px 9px; color: #161B22;
    selection-background-color: #D8E5FD; selection-color: #161B22; }
QLineEdit:focus { border-color: #2F6FED; background: #FFFFFF; }
QToolTip {
    background: #2B333D; color: #F2F5F8; border: none;
    padding: 5px 8px; border-radius: 6px; font-size: 8.5pt; }
"""
