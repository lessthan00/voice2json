"""界面配色与 QSS。"""

from __future__ import annotations

from ..paths import asset_path

CHECK_ON = asset_path("check_on.png").as_posix()
CHECK_OFF = asset_path("check_off.png").as_posix()

ACCENT = "#4F46E5"
ACCENT_DARK = "#4338CA"
SUCCESS = "#10B981"
DANGER = "#EF4444"
BG = "#F4F5F9"
CARD = "#FFFFFF"
TEXT = "#1F2430"
MUTED = "#6B7280"
BORDER = "#E4E7EF"

QSS = f"""
QWidget {{
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", sans-serif;
    font-size: 13px;
    color: {TEXT};
}}
QMainWindow, QWidget#Root {{
    background: {BG};
}}
QFrame#Card {{
    background: {CARD};
    border: 1px solid {BORDER};
    border-radius: 14px;
}}
QLabel#Title {{
    font-size: 22px;
    font-weight: 700;
    color: #111827;
}}
QLabel#Subtitle {{
    color: {MUTED};
    font-size: 12px;
}}
QLabel#SectionTitle {{
    font-size: 14px;
    font-weight: 600;
    color: #111827;
}}
QLabel#Hint {{
    color: #8A90A2;
    font-size: 12px;
}}
QLabel#Mono {{
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 12px;
}}
QPushButton {{
    border-radius: 9px;
    padding: 7px 14px;
    background: #FFFFFF;
    border: 1px solid {BORDER};
    color: #374151;
}}
QPushButton:hover {{
    background: #F8F9FC;
    border-color: #CDD2DE;
}}
QPushButton:pressed {{
    background: #EFF1F7;
}}
QPushButton:disabled {{
    color: #B3B8C6;
    background: #F7F8FB;
    border-color: #EBEDF3;
}}
QPushButton#Primary {{
    background: {ACCENT};
    color: #FFFFFF;
    border: none;
    font-size: 14px;
    font-weight: 600;
    padding: 11px 18px;
    border-radius: 11px;
}}
QPushButton#Primary:hover {{ background: {ACCENT_DARK}; }}
QPushButton#Primary:disabled {{ background: #C7C9F4; color: #FFFFFF; }}
QPushButton#Link {{
    background: transparent;
    border: none;
    color: {ACCENT};
    padding: 2px 4px;
}}
QPushButton#Link:hover {{ color: {ACCENT_DARK}; text-decoration: underline; }}
QPushButton#Danger {{
    color: {DANGER};
    border-color: #F6D5D5;
    background: #FFF8F8;
}}
QPushButton#Danger:hover {{ background: #FFF0F0; }}
QLineEdit, QComboBox, QSpinBox {{
    background: #FFFFFF;
    border: 1px solid #DDE1EA;
    border-radius: 9px;
    padding: 6px 10px;
    min-height: 22px;
    selection-background-color: {ACCENT};
    selection-color: #FFFFFF;
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{
    border: 1px solid {ACCENT};
}}
QComboBox::drop-down {{
    border: none;
    width: 26px;
}}
QComboBox QAbstractItemView {{
    background: #FFFFFF;
    border: 1px solid {BORDER};
    border-radius: 8px;
    selection-background-color: #EEF0FF;
    selection-color: {TEXT};
    padding: 4px;
    outline: none;
}}
QFrame#DropArea {{
    background: #FAFBFF;
    border: 2px dashed #C9CEDA;
    border-radius: 12px;
}}
QFrame#DropArea:hover {{
    border-color: {ACCENT};
    background: #F6F7FF;
}}
QTableWidget {{
    background: #FFFFFF;
    border: none;
    gridline-color: transparent;
    selection-background-color: #EEF0FF;
    selection-color: {TEXT};
    outline: none;
}}
QHeaderView::section {{
    background: #FFFFFF;
    color: #8A90A2;
    border: none;
    border-bottom: 1px solid #EDEFF5;
    padding: 8px 10px;
    font-weight: 600;
}}
QTableWidget::item {{
    padding: 4px 8px;
    border-bottom: 1px solid #F2F3F8;
}}
QProgressBar {{
    background: #EEF0F6;
    border: none;
    border-radius: 4px;
    height: 8px;
    text-align: center;
    color: transparent;
}}
QProgressBar::chunk {{
    background: {ACCENT};
    border-radius: 4px;
}}
QTabWidget::pane {{
    border: none;
    background: transparent;
}}
QTabBar::tab {{
    background: transparent;
    color: #8A90A2;
    padding: 7px 4px;
    margin-right: 18px;
    border: none;
    border-bottom: 2px solid transparent;
}}
QTabBar::tab:selected {{
    color: {ACCENT};
    font-weight: 600;
    border-bottom: 2px solid {ACCENT};
}}
QPlainTextEdit {{
    background: #FBFBFD;
    border: 1px solid #EDEFF5;
    border-radius: 10px;
    padding: 8px;
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 12px;
    selection-background-color: {ACCENT};
}}
QCheckBox {{
    spacing: 7px;
    color: #374151;
}}
QCheckBox::indicator {{
    width: 18px;
    height: 18px;
}}
QCheckBox::indicator:unchecked {{
    image: url("{CHECK_OFF}");
}}
QCheckBox::indicator:checked {{
    image: url("{CHECK_ON}");
}}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: #D5D9E4;
    border-radius: 5px;
    min-height: 30px;
}}
QScrollBar::handle:vertical:hover {{ background: #BFC5D4; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: #D5D9E4;
    border-radius: 5px;
    min-width: 30px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QMessageBox {{
    background: #FFFFFF;
}}
QToolTip {{
    background: #1F2430;
    color: #FFFFFF;
    border: none;
    padding: 6px 8px;
    border-radius: 6px;
}}
QMenu {{
    background: #FFFFFF;
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 6px;
}}
QMenu::item {{
    padding: 6px 22px 6px 12px;
    border-radius: 6px;
}}
QMenu::item:selected {{
    background: #EEF0FF;
}}
"""


def apply_theme(app) -> None:
    app.setStyle("Fusion")
    app.setStyleSheet(QSS)
