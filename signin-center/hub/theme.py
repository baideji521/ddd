# -*- coding: utf-8 -*-
"""签到中心 · 视觉设计系统（Design Tokens + QSS 生成器）。

这个文件只描述「长什么样」，不含任何业务逻辑：
  TOKENS  —— 颜色 / 圆角 / 间距 / 字号 的唯一取值来源
  WIDGET_QSS —— 三个挂件（TRAE / WorkBuddy / 千问）共用的样式表
  HUB_QSS   —— 合集窗口（标题 / 分段 Tab / 分割线 / 占位框）
  DIALOG_QSS—— 额度、账号池、破甲、模型、日志等子窗口
  APP_QSS   —— 进程级兜底（没写自己的样式表的对话框/菜单继承它）

设计取向：「值班台」。每天看好几次，只为了三件事——
哪个号是当前、哪个还没签、还剩多少。所以层级靠描边和留白建立，
强调色只花在「状态胶囊」和「主操作按钮」两处，不用投影（Qt QSS 不支持
box-shadow，也不做花哨渐变）。

注意：所有样式表里的字体宽度都用 '%s' 占位，调用方写成 QSS % FONT，
和三个挂件原来的用法保持一致。
"""

FONT = "Microsoft YaHei UI"
MONO = "Consolas"

# ---------------------------------------------------------------- 设计令牌
T = {
    # 面
    "canvas":     "#EFF3F8",   # 窗口底（冷调浅灰，比纯白更衬卡片）
    "canvas_top": "#F7F9FC",   # 顶部渐变起点
    "surface":    "#FFFFFF",   # 卡片
    "surface_2":  "#FAFBFD",   # 次级面 / 渐变终点
    "surface_hl": "#F3F7FD",   # hover 面
    # 线
    "line":       "#E3E9F1",   # 常规描边
    "line_2":     "#D3DBE6",   # 强调描边 / 控件描边
    "line_3":     "#C2CCDA",   # hover 描边
    # 字
    "ink":        "#161B22",   # 主文字
    "ink_2":      "#4A5460",   # 次文字
    "ink_3":      "#8892A0",   # 时间戳 / meta
    "ink_4":      "#AAB3BF",   # 禁用
    # 品牌
    "acc":        "#2F6FED",
    "acc_dk":     "#1B57CF",
    "acc_press":  "#154AB4",
    "acc_soft":   "#E9F0FE",
    "acc_soft_2": "#D8E5FD",
    "acc_line":   "#C3D6FA",
    # 状态（沿用三件套语义：ok 已签 / no 未签 / err 失败 / cur 当前）
    "ok":      "#12A150", "ok_soft": "#E6F6EC", "ok_line": "#BCE3CC",
    "warn":    "#D9860B", "warn_soft": "#FCF2DE", "warn_line": "#F2DCAB",
    "err":     "#D6455D", "err_soft": "#FCEBEE", "err_line": "#F5C8D0",
    # 圆角：窗口级 14 / 卡片 11 / 控件 8 / 胶囊 999
    "r_lg": 14, "r_md": 11, "r_sm": 8, "r_pill": 999,
    # 间距
    "s1": 4, "s2": 8, "s3": 12, "s4": 16, "s5": 20,
}

# 三件套共用的挂件样式。覆盖到的 objectName：
#   root header title subtitle card name detail
#   tag_ok tag_no tag_err tag_cur
#   QPushButton#primary #done #switch   QToolButton#top
#   QCheckBox QScrollArea QScrollBar QMenu QTextBrowser QToolTip


def _pill(fg, bg, bd):
    return ("color: %s; background: %s; border: 1px solid %s;"
            " border-radius: %dpx; padding: 2px 9px; font-size: 8.5pt;"
            " font-weight: 600;" % (fg, bg, bd, T["r_pill"]))


WIDGET_QSS = """
/* ---------- 基底 ---------- */
QWidget { font-family: '%s'; font-size: 10pt; color: """ + T["ink"] + """; }
#root {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 """ + T["canvas_top"] + """, stop:0.55 """ + T["canvas"] + """,
                stop:1 #EBF0F7);
}
#header { background: transparent; }

/* ---------- 标题区：字号收回一点，靠字重和字距拉开层级 ---------- */
#title {
    font-size: 14pt; font-weight: 700; color: """ + T["ink"] + """;
    letter-spacing: 0.3px;
    border-left: 3px solid """ + T["acc"] + """;   /* 品牌强调竖条：默认态即可见 */
    padding-left: 9px;
}
#subtitle { color: """ + T["ink_3"] + """; font-size: 9pt; }

/* ---------- 卡片：白面 + 1px 描边 + 极浅纵向渐变，hover 提描边 ---------- */
#card {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 """ + T["surface"] + """, stop:1 """ + T["surface_2"] + """);
    border: 1px solid """ + T["line_2"] + """;
    border-radius: """ + str(T["r_md"]) + """px;
    padding: 10px 12px;
}
#card:hover { border-color: """ + T["acc_line"] + """; background: """ + T["surface_hl"] + """; }
#name { font-weight: 700; font-size: 10.5pt; color: """ + T["ink"] + """;
        letter-spacing: 0.2px; background: transparent; border: none; }
#detail { color: """ + T["ink_2"] + """; font-size: 9pt;
          background: transparent; border: none; }

/* ---------- 状态胶囊：整张挂件的视觉重点，一眼分清签没签 ---------- */
#tag_ok  { """ + _pill(T["ok"], T["ok_soft"], T["ok_line"]) + """ }
#tag_no  { """ + _pill(T["warn"], T["warn_soft"], T["warn_line"]) + """ }
#tag_err { """ + _pill(T["err"], T["err_soft"], T["err_line"]) + """ }
#tag_cur { """ + _pill("#FFFFFF", T["acc"], T["acc"]) + """ }

/* ---------- 次级按钮（刷新 / ··· / ≫） ---------- */
QPushButton {
    background: """ + T["surface"] + """; border: 1px solid """ + T["line_2"] + """;
    border-radius: """ + str(T["r_sm"]) + """px;
    padding: 6px 13px; color: """ + T["ink_2"] + """; font-size: 9.5pt;
}
QPushButton:hover { background: """ + T["acc_soft"] + """; border-color: """ + T["acc_line"] + """;
                    color: """ + T["acc"] + """; }
QPushButton:pressed { background: """ + T["acc_soft_2"] + """; }
QPushButton:disabled { color: """ + T["ink_4"] + """; background: #F4F6F9;
                       border-color: #EAEEF3; }

/* 主操作：唯一的实心强调块，配 1px 深描边做「厚度」 */
QPushButton#primary {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 """ + T["acc"] + """, stop:1 """ + T["acc_dk"] + """);
    color: #ffffff; border: 1px solid """ + T["acc_press"] + """;
    border-radius: """ + str(T["r_sm"]) + """px;
    padding: 6px 15px; font-weight: 700; font-size: 9.5pt;
}
QPushButton#primary:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 #3F7CF5, stop:1 """ + T["acc_dk"] + """);
    border-color: """ + T["acc_press"] + """; color: #ffffff; }
QPushButton#primary:pressed { background: """ + T["acc_press"] + """; border-color: """ + T["acc_press"] + """; }
QPushButton#primary:disabled { background: #DCE3EC; color: #98A2AE; border-color: #D3DBE4; }

/* 完成态：不再是一坨灰，改成绿色描边胶囊，读作「今天齐了」 */
QPushButton#done {
    background: """ + T["ok_soft"] + """; color: """ + T["ok"] + """;
    border: 1px solid """ + T["ok_line"] + """; border-radius: """ + str(T["r_sm"]) + """px;
    padding: 6px 15px; font-weight: 600; font-size: 9.5pt; }
QPushButton#done:hover { background: #DAF0E3; border-color: """ + T["ok"] + """; color: """ + T["ok"] + """; }
QPushButton#done:disabled { background: """ + T["ok_soft"] + """; color: """ + T["ok"] + """;
                            border-color: """ + T["ok_line"] + """; }

/* 卡片内的小动作：软蓝胶囊 */
QPushButton#switch {
    background: """ + T["acc_soft"] + """; color: """ + T["acc"] + """; border: 1px solid transparent;
    border-radius: """ + str(T["r_pill"]) + """px; padding: 2px 10px; font-size: 8.5pt;
    font-weight: 600; }
QPushButton#switch:hover { background: """ + T["acc_soft_2"] + """; border-color: """ + T["acc_line"] + """;
                           color: """ + T["acc_dk"] + """; }
QPushButton#switch:pressed { background: """ + T["acc_soft_2"] + """; }
QPushButton#switch:disabled { color: """ + T["ink_4"] + """; background: #F4F6F9;
                              border-color: """ + T["line"] + """; }

/* ---------- 工具按钮（置顶）：做成描边胶囊，选中态填主色 ---------- */
QToolButton {
    background: """ + T["surface"] + """; border: 1px solid """ + T["line_2"] + """;
    border-radius: """ + str(T["r_pill"]) + """px; padding: 4px 11px;
    color: """ + T["ink_2"] + """; font-size: 9pt; }
QToolButton:hover { background: """ + T["acc_soft"] + """; border-color: """ + T["acc_line"] + """;
                    color: """ + T["acc"] + """; }
QToolButton:pressed { background: """ + T["acc_soft_2"] + """; }
QToolButton#top { padding: 3px 11px; font-size: 9pt; color: """ + T["ink_2"] + """; }
QToolButton#top:checked { background: """ + T["acc"] + """; color: #ffffff;
                          border-color: """ + T["acc_dk"] + """; font-weight: 600; }
QToolButton#top:checked:hover { background: """ + T["acc_dk"] + """; }

/* ---------- 勾选框 ---------- */
QCheckBox { font-size: 9pt; color: """ + T["ink_2"] + """; spacing: 6px; }
QCheckBox::indicator {
    width: 14px; height: 14px; border-radius: 4px;
    border: 1px solid """ + T["line_2"] + """; background: """ + T["surface"] + """;
}
QCheckBox::indicator:hover { border-color: """ + T["acc"] + """; background: """ + T["acc_soft"] + """; }
QCheckBox::indicator:checked {
    border-color: """ + T["acc"] + """; background: """ + T["acc"] + """;
}
QCheckBox::indicator:checked:hover { background: """ + T["acc_dk"] + """; }
QCheckBox::indicator:disabled { border-color: """ + T["line"] + """; background: #F4F6F9; }
QCheckBox:disabled { color: """ + T["ink_4"] + """; }

/* ---------- 滚动区 / 滚动条：8px 细条，滑过才变深 ---------- */
QScrollArea { border: none; background: transparent; }
/* 滚动区内容容器：若在容器上单独写裸的 transparent 背景规则，
   它会被 Qt 当作通配规则应用到所有后代，盖掉状态胶囊的实心底。
   统一在这里声明，容器只挂 objectName。 */
#holder { background: transparent; }
QScrollBar:vertical { width: 9px; background: transparent; margin: 3px 2px 3px 1px; }
QScrollBar::handle:vertical { background: #CFD8E4; border-radius: 3px; min-height: 26px; }
QScrollBar::handle:vertical:hover { background: """ + T["acc_line"] + """; }
QScrollBar:horizontal { height: 9px; background: transparent; margin: 1px 3px 1px 2px; }
QScrollBar::handle:horizontal { background: #CFD8E4; border-radius: 3px; min-width: 26px; }
QScrollBar::handle:horizontal:hover { background: """ + T["acc_line"] + """; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

/* ---------- 菜单：更宽的留白 + 圆角胶囊选中 ---------- */
QMenu {
    background: """ + T["surface"] + """; border: 1px solid """ + T["line"] + """;
    border-radius: 10px; padding: 6px;
}
QMenu::item { padding: 7px 22px 7px 14px; border-radius: 6px; color: """ + T["ink_2"] + """;
              font-size: 9.5pt; }
QMenu::item:selected { background: """ + T["acc_soft"] + """; color: """ + T["acc"] + """; }
QMenu::item:disabled { color: """ + T["ink_4"] + """; }
QMenu::separator { height: 1px; background: """ + T["line"] + """; margin: 5px 8px; }

/* ---------- 文本框 / 提示 ---------- */
QTextBrowser, QPlainTextEdit, QPlainText, QTextEdit {
    background: """ + T["surface"] + """; border: 1px solid """ + T["line"] + """;
    border-radius: """ + str(T["r_md"]) + """px; font-size: 9pt; color: """ + T["ink_2"] + """;
    padding: 6px; }
QLineEdit {
    background: """ + T["surface"] + """; border: 1px solid """ + T["line_2"] + """;
    border-radius: """ + str(T["r_sm"]) + """px; padding: 5px 9px; color: """ + T["ink"] + """;
    selection-background-color: """ + T["acc_soft_2"] + """; selection-color: """ + T["ink"] + """; }
QLineEdit:focus { border-color: """ + T["acc"] + """; background: #FFFFFF; }
QToolTip {
    background: #2B333D; color: #F2F5F8; border: none;
    padding: 5px 8px; border-radius: 6px; font-size: 8.5pt; }
"""


def widget_qss(font=FONT):
    return WIDGET_QSS % font


# ---------------------------------------------------------------- 合集窗口
# objectName：hub / tabbar / placeholder / tab + QSplitter::handle
HUB_QSS = """
QWidget#hub {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 """ + T["canvas_top"] + """, stop:1 """ + T["canvas"] + """);
}

/* 标题：合集里只做一枚安静的小标题，靠它压住整行 */
QLabel#hub_title {
    color: """ + T["ink"] + """; font-size: 13pt; font-weight: 700;
    letter-spacing: 0.4px; padding: 0 4px 0 2px; }

/* 分段控件式 Tab：容器是浅槽，选中项抬起成白底描边，不再整块刷蓝 */
QFrame#tabbar {
    background: #E7ECF4; border: 1px solid """ + T["line"] + """;
    border-radius: 12px; padding: 3px;
}
QPushButton#tab {
    border: 1px solid transparent; background: transparent; color: """ + T["ink_2"] + """;
    font-size: 10pt; font-weight: 600; padding: 5px 16px; border-radius: 9px;
}
QPushButton#tab:hover { color: """ + T["acc"] + """; background: #F1F5FB; }
QPushButton#tab:checked {
    background: """ + T["surface"] + """; color: """ + T["acc"] + """;
    border: 1px solid """ + T["acc_line"] + """; font-weight: 700; }

/* 三列分割线：平时几乎隐形，指上去才现身 */
QSplitter::handle { background: transparent; margin: 14px 3px; border-radius: 2px; }
QSplitter::handle:hover { background: """ + T["acc_line"] + """; }

/* 占位框（WorkBuddy 启动中 / 启动失败） */
QFrame#placeholder {
    background: """ + T["surface"] + """; border: 1px dashed """ + T["line_2"] + """;
    border-radius: """ + str(T["r_md"]) + """px;
}
QLabel#placeholder_text { color: """ + T["ink_3"] + """; font-size: 9.5pt; }

QMenu { background: """ + T["surface"] + """; border: 1px solid """ + T["line"] + """;
        border-radius: 10px; padding: 6px; }
QMenu::item { padding: 7px 22px 7px 14px; border-radius: 6px; color: """ + T["ink_2"] + """; }
QMenu::item:selected { background: """ + T["acc_soft"] + """; color: """ + T["acc"] + """; }
QMenu::separator { height: 1px; background: """ + T["line"] + """; margin: 5px 8px; }
QToolTip { background: #2B333D; color: #F2F5F8; border: none;
           padding: 5px 8px; border-radius: 6px; font-size: 8.5pt; }
"""


# ---------------------------------------------------------------- 子窗口通用
DIALOG_QSS = """
QWidget { font-family: '%s'; font-size: 10pt; color: """ + T["ink"] + """; }
QDialog, QWizard, QWidget#dlg {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 """ + T["canvas_top"] + """, stop:1 """ + T["canvas"] + """); }
QLabel { background: transparent; border: none; }
QLabel#dlgTitle { font-size: 12pt; font-weight: 700; color: """ + T["ink"] + """; }
QLabel#dlgHint { color: """ + T["ink_3"] + """; font-size: 9pt; }
QGroupBox {
    background: """ + T["surface"] + """; border: 1px solid """ + T["line"] + """;
    border-radius: """ + str(T["r_md"]) + """px; margin-top: 12px; padding: 12px 10px 10px 10px;
    font-weight: 600; color: """ + T["ink_2"] + """; }
QGroupBox::title { subcontrol-origin: margin; left: 12px; top: 2px; padding: 0 4px;
                   color: """ + T["ink_3"] + """; font-size: 9pt; font-weight: 600; }

QPushButton {
    background: """ + T["surface"] + """; border: 1px solid """ + T["line_2"] + """;
    border-radius: """ + str(T["r_sm"]) + """px; padding: 6px 14px; color: """ + T["ink_2"] + """;
    font-size: 9.5pt; }
QPushButton:hover { background: """ + T["acc_soft"] + """; border-color: """ + T["acc_line"] + """;
                    color: """ + T["acc"] + """; }
QPushButton:pressed { background: """ + T["acc_soft_2"] + """; }
QPushButton:disabled { color: """ + T["ink_4"] + """; background: #F4F6F9; border-color: #EAEEF3; }
QPushButton#primary {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                stop:0 """ + T["acc"] + """, stop:1 """ + T["acc_dk"] + """);
    color: #ffffff; border: 1px solid """ + T["acc_press"] + """; font-weight: 700; }
QPushButton#primary:hover { background: """ + T["acc_dk"] + """; color: #ffffff; }
QPushButton#danger { background: """ + T["err_soft"] + """; color: """ + T["err"] + """;
                     border: 1px solid """ + T["err_line"] + """; }
QPushButton#danger:hover { background: #F8DCE1; border-color: """ + T["err"] + """; }
QPushButton#acc { background: """ + T["warn_soft"] + """; border: 1px solid """ + T["warn_line"] + """;
                  color: #9A5E06; }

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background: """ + T["surface"] + """; border: 1px solid """ + T["line_2"] + """;
    border-radius: """ + str(T["r_sm"]) + """px; padding: 5px 9px; color: """ + T["ink"] + """;
    selection-background-color: """ + T["acc_soft_2"] + """; }
QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border-color: """ + T["acc"] + """; }
QComboBox::drop-down { border: none; width: 20px; }
QComboBox QAbstractItemView {
    background: """ + T["surface"] + """; border: 1px solid """ + T["line"] + """;
    border-radius: 8px; padding: 4px;
    selection-background-color: """ + T["acc_soft"] + """; selection-color: """ + T["acc"] + """; }

QCheckBox, QRadioButton { font-size: 9.5pt; color: """ + T["ink_2"] + """; spacing: 6px; }
QCheckBox::indicator, QRadioButton::indicator { width: 14px; height: 14px; }

/* 表格 / 树：表头安静，行线极细，选中淡蓝 */
QTreeWidget, QTreeView, QTableWidget, QTableView, QListWidget, ListView, TreeView {
    background: """ + T["surface"] + """; border: 1px solid """ + T["line"] + """;
    border-radius: """ + str(T["r_md"]) + """px;
    alternate-background-color: #FBFCFE;
    outline: none; }
QTreeWidget::item, QTableWidget::item, QListWidget::item {
    height: 30px; border-bottom: 1px solid #F2F5F8; color: """ + T["ink_2"] + """; }
QTreeWidget::item:hover, QTableWidget::item:hover, QListWidget::item:hover {
    background: """ + T["surface_hl"] + """; }
QTreeWidget::item:selected, QTableWidget::item:selected, QListWidget::item:selected {
    background: """ + T["acc_soft"] + """; color: """ + T["ink"] + """; }
QHeaderView { background: transparent; border: none; }
QHeaderView::section {
    background: """ + T["surface"] + """; color: """ + T["ink_3"] + """;
    font-weight: 600; font-size: 9pt; border: none;
    border-bottom: 1px solid """ + T["line"] + """; padding: 8px 10px; }
QHeaderView::section:hover { color: """ + T["acc"] + """; }
QTableCornerButton::section { background: """ + T["surface"] + """; border: none;
    border-bottom: 1px solid """ + T["line"] + """; }

QTabWidget::pane { border: 1px solid """ + T["line"] + """; border-radius: """ + str(T["r_md"]) + """px;
    background: """ + T["surface"] + """; top: -1px; }
QTabBar::tab { background: transparent; color: """ + T["ink_2"] + """; border: 1px solid transparent;
    border-radius: 8px; padding: 6px 14px; margin: 3px 2px; font-weight: 600; }
QTabBar::tab:selected { background: """ + T["acc_soft"] + """; color: """ + T["acc"] + """;
    border-color: """ + T["acc_line"] + """; }
QTabBar::tab:hover:!selected { background: """ + T["surface_hl"] + """; }

QProgressBar { background: #E7ECF3; border: none; border-radius: 4px;
    max-height: 8px; text-align: center; color: transparent; }
QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
    stop:0 """ + T["acc"] + """, stop:1 #5B93F7); border-radius: 4px; }

QScrollBar:vertical { width: 10px; background: transparent; margin: 3px 2px 3px 1px; }
QScrollBar::handle:vertical { background: #CFD8E4; border-radius: 3px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: """ + T["acc_line"] + """; }
QScrollBar:horizontal { height: 10px; background: transparent; margin: 1px 3px 1px 2px; }
QScrollBar::handle:horizontal { background: #CFD8E4; border-radius: 3px; min-width: 28px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

QTextEdit, QPlainTextEdit {
    background: """ + T["surface"] + """; border: 1px solid """ + T["line"] + """;
    border-radius: """ + str(T["r_md"]) + """px; padding: 6px; color: """ + T["ink_2"] + """; }
QStatusBar { background: transparent; color: """ + T["ink_3"] + """; }
QMenu { background: """ + T["surface"] + """; border: 1px solid """ + T["line"] + """;
        border-radius: 10px; padding: 6px; }
QMenu::item { padding: 7px 22px 7px 14px; border-radius: 6px; color: """ + T["ink_2"] + """; }
QMenu::item:selected { background: """ + T["acc_soft"] + """; color: """ + T["acc"] + """; }
QMenu::separator { height: 1px; background: """ + T["line"] + """; margin: 5px 8px; }
QToolTip { background: #2B333D; color: #F2F5F8; border: none;
           padding: 5px 8px; border-radius: 6px; font-size: 8.5pt; }
"""


def dialog_qss(font=FONT):
    return DIALOG_QSS % font


# 进程级兜底：只放最通用的控件，避免影响挂件自己的规则
APP_QSS = """
QToolTip { background: #2B333D; color: #F2F5F8; border: none;
           padding: 5px 8px; border-radius: 6px; font-size: 8.5pt; }
QMenu { background: """ + T["surface"] + """; border: 1px solid """ + T["line"] + """;
        border-radius: 10px; padding: 6px; }
QMenu::item { padding: 7px 22px 7px 14px; border-radius: 6px; color: """ + T["ink_2"] + """; }
QMenu::item:selected { background: """ + T["acc_soft"] + """; color: """ + T["acc"] + """; }
QMenu::separator { height: 1px; background: """ + T["line"] + """; margin: 5px 8px; }
QMessageBox, QInputDialog { background: """ + T["canvas_top"] + """; }
QMessageBox QLabel, QInputDialog QLabel { color: """ + T["ink_2"] + """; font-size: 10pt; }
QPushButton {
    background: """ + T["surface"] + """; border: 1px solid """ + T["line_2"] + """;
    border-radius: """ + str(T["r_sm"]) + """px; padding: 6px 14px; color: """ + T["ink_2"] + """; }
QPushButton:hover { background: """ + T["acc_soft"] + """; border-color: """ + T["acc_line"] + """;
                    color: """ + T["acc"] + """; }
QPushButton:default { background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
    stop:0 """ + T["acc"] + """, stop:1 """ + T["acc_dk"] + """);
    color: #ffffff; border: 1px solid """ + T["acc_press"] + """; font-weight: 600; }
QLineEdit, QComboBox { background: """ + T["surface"] + """; border: 1px solid """ + T["line_2"] + """;
    border-radius: """ + str(T["r_sm"]) + """px; padding: 5px 9px; }
QLineEdit:focus, QComboBox:focus { border-color: """ + T["acc"] + """; }
"""


# ---------------------------------------------------------------- 布局归一化
# 三个挂件各自的边距/间距是历史上分别写的，三列并排时节奏不齐。
# 这里只做「视觉归一」：改的是 margins/spacing/最小高度，不碰任何信号、
# 线程、数据读写。传 None 表示该项不改。
METRICS = {
    "root_margins": (14, 13, 14, 14),
    "root_spacing": 11,
    "card_spacing": 9,
    "footer_spacing": 8,
}


def normalize(widget, root_spacing=None, card_spacing=None, min_card_h=None):
    """把挂件的布局节奏对齐到 METRICS（只影响外观，不改行为）。"""
    from PyQt5.QtWidgets import QFrame
    if widget is None:
        return
    lay = widget.layout()
    if lay is not None:
        lay.setContentsMargins(*METRICS["root_margins"])
        if root_spacing is not None:
            lay.setSpacing(root_spacing)
    if card_spacing is not None:
        for holder in _card_holders(widget):
            holder.setSpacing(card_spacing)
    if min_card_h is not None:
        for c in widget.findChildren(QFrame):
            if c.objectName() == "card" and c.minimumHeight() < min_card_h:
                c.setMinimumHeight(min_card_h)


def _card_holders(widget):
    """找出真正装卡片的那个布局（卡片数量多、直接子项里 card 占比高）。"""
    from PyQt5.QtWidgets import QFrame, QVBoxLayout, QHBoxLayout
    out, best = [], -1
    cands = [widget.layout()]
    cands += [w.layout() for w in widget.findChildren((QFrame,)) if w.layout() is not None]
    for lay in cands:
        if lay is None or not isinstance(lay, (QVBoxLayout, QHBoxLayout)):
            continue
        n = 0
        for i in range(lay.count()):
            it = lay.itemAt(i)
            w = it.widget() if it is not None else None
            if w is not None and w.objectName() == "card":
                n += 1
        if n > best:
            best, out = n, [lay]
        elif n == best and n > 0:
            out.append(lay)
    return out


# ---------------------------------------------------------------- 字号缩放
# 2026-12-14 用户要求「整体字体再小点，有现在的一半就行」。
# 所有 QSS 里的字号都写成 font-size: Xpt，这里统一按系数缩放，改一处全生效
# （WIDGET_QSS / HUB_QSS / DIALOG_QSS / APP_QSS 一起缩，Tab、卡片、按钮全含）。
# 可用环境变量 HUB_FONT_SCALE 微调（默认 1 = 原字号）；设 0.5 可整体缩半。
# 2026-12-14 用户先要缩半，后又要求“字体还是变回来”，故默认改回 1。
import os as _os
import re as _re

FONT_SCALE = float(_os.environ.get("HUB_FONT_SCALE", "1") or "1")


def _scale_qss_fonts(qss: str, scale: float) -> str:
    if not qss or scale == 1:
        return qss

    def _repl(m):
        v = float(m.group(1)) * scale
        # 保留 1 位小数，去掉多余的 .0
        s = ("%.1f" % v).rstrip("0").rstrip(".")
        return "font-size: %spt" % s

    return _re.sub(r"font-size:\s*([0-9.]+)\s*pt", _repl, qss)


if FONT_SCALE != 1:
    WIDGET_QSS = _scale_qss_fonts(WIDGET_QSS, FONT_SCALE)
    HUB_QSS = _scale_qss_fonts(HUB_QSS, FONT_SCALE)
    DIALOG_QSS = _scale_qss_fonts(DIALOG_QSS, FONT_SCALE)
    APP_QSS = _scale_qss_fonts(APP_QSS, FONT_SCALE)
    # 子窗口里同样有 %s 字体名占位，缩放不影响占位符
