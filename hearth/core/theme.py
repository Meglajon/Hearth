"""Look and feel: one dark theme shared by every sub-app."""
from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

BG = "#1e1f22"
PANEL = "#26282c"
RAISED = "#2f3237"
BORDER = "#3a3d43"
TEXT = "#e6e6e6"
MUTED = "#9aa0a8"
ACCENT = "#4c9aff"
GOOD = "#3fb96b"
BAD = "#e5534b"
WARN = "#e0a030"

STYLESHEET = f"""
QWidget {{ color: {TEXT}; font-size: 13px; }}
QMainWindow, QDialog {{ background: {BG}; }}
QToolTip {{ background: {RAISED}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px; }}

#sidebar {{ background: {PANEL}; border: none; outline: none; padding-top: 6px; }}
#sidebar::item {{ padding: 11px 14px; border-left: 3px solid transparent; }}
#sidebar::item:selected {{ background: {RAISED}; border-left: 3px solid {ACCENT}; color: white; }}
#sidebar::item:hover {{ background: {RAISED}; }}
#appTitle {{ font-size: 19px; font-weight: 600; background: {PANEL}; }}
#side {{ background: {PANEL}; }}
#appHead {{ background: {PANEL}; }}
#appVersion {{ color: {MUTED}; padding: 0 14px 10px 14px; background: {PANEL}; font-size: 11px; }}

#updateButton {{ margin: 8px; padding: 7px 6px; }}
#updateButton[ready="true"] {{ background: {ACCENT}; color: #0b1420; border-color: {ACCENT}; font-weight: 600; }}

#toolbar, #actionbar {{ background: {PANEL}; }}
#banner {{ background: #3b3420; border: 1px solid #6b5a22; border-radius: 4px; }}
#h1 {{ font-size: 22px; font-weight: 600; }}
#h2 {{ font-size: 15px; font-weight: 600; }}
#muted {{ color: {MUTED}; }}
#card {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 6px; }}

QPushButton, QToolButton {{
    background: {RAISED}; border: 1px solid {BORDER}; border-radius: 4px; padding: 5px 11px; }}
QPushButton:hover, QToolButton:hover {{ border-color: {ACCENT}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {BORDER}; }}
QPushButton:disabled, QToolButton:disabled {{ color: #6b6f76; border-color: {RAISED}; }}
QPushButton:checked, QToolButton:checked {{ background: {ACCENT}; color: #0b1420; border-color: {ACCENT}; }}
QPushButton#primary {{ background: {ACCENT}; color: #0b1420; border-color: {ACCENT}; font-weight: 600; }}
QPushButton#danger {{ background: #5a2522; border-color: {BAD}; }}
QPushButton#danger:hover {{ background: #74302c; }}
QPushButton#keep {{ border-color: {GOOD}; }}
QPushButton#reject {{ border-color: {BAD}; }}

QLineEdit, QComboBox, QDateEdit, QTimeEdit, QSpinBox, QPlainTextEdit, QTextEdit {{
    background: {BG}; border: 1px solid {BORDER}; border-radius: 4px; padding: 4px 6px;
    selection-background-color: {ACCENT}; selection-color: #0b1420; }}
QLineEdit:focus, QComboBox:focus, QDateEdit:focus, QTimeEdit:focus, QSpinBox:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{ background: {PANEL}; border: 1px solid {BORDER}; selection-background-color: {ACCENT}; }}

QGroupBox {{ border: 1px solid {BORDER}; border-radius: 6px; margin-top: 12px; padding: 8px 6px 6px 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {MUTED}; }}

QListView, QListWidget, QTableView, QTreeView {{
    background: {BG}; border: 1px solid {BORDER}; alternate-background-color: #222427;
    selection-background-color: #2d4f7c; selection-color: white; outline: none; }}
#grid {{ border: none; }}
QHeaderView::section {{ background: {PANEL}; border: none; border-right: 1px solid {BORDER};
    border-bottom: 1px solid {BORDER}; padding: 5px 8px; }}
QTableView {{ gridline-color: transparent; }}

QScrollBar:vertical {{ background: {BG}; width: 12px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #4a4e55; border-radius: 5px; min-height: 30px; margin: 2px; }}
QScrollBar::handle:vertical:hover {{ background: #5d626b; }}
QScrollBar:horizontal {{ background: {BG}; height: 12px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: #4a4e55; border-radius: 5px; min-width: 30px; margin: 2px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

QSplitter::handle {{ background: {BORDER}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
QStatusBar {{ background: {PANEL}; color: {MUTED}; }}
QProgressBar {{ background: {BG}; border: 1px solid {BORDER}; border-radius: 4px; text-align: center; height: 16px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 3px; }}
QToolButton::menu-indicator {{ image: none; }}
QMenu {{ background: {PANEL}; border: 1px solid {BORDER}; padding: 4px; }}
QMenu::item {{ padding: 6px 22px; border-radius: 3px; }}
QMenu::item:selected {{ background: {ACCENT}; color: #0b1420; }}
QMenu::separator {{ height: 1px; background: {BORDER}; margin: 4px 8px; }}
QCheckBox, QRadioButton {{ spacing: 6px; }}
QSlider::groove:horizontal {{ height: 4px; background: {BORDER}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {ACCENT}; width: 14px; margin: -6px 0; border-radius: 7px; }}
QScrollArea {{ border: none; background: {PANEL}; }}
#filterPanel {{ background: {PANEL}; }}
"""


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(BG))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(TEXT))
    pal.setColor(QPalette.ColorRole.Base, QColor(BG))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(PANEL))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(RAISED))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(TEXT))
    pal.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    pal.setColor(QPalette.ColorRole.Button, QColor(RAISED))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT))
    pal.setColor(QPalette.ColorRole.BrightText, QColor("#ffffff"))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(ACCENT))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#0b1420"))
    pal.setColor(QPalette.ColorRole.Link, QColor(ACCENT))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(MUTED))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor("#6b6f76"))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor("#6b6f76"))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor("#6b6f76"))
    app.setPalette(pal)
    app.setStyleSheet(STYLESHEET)
