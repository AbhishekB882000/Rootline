"""Colour tokens, Qt palette and stylesheet. All colours come from TOKENS."""
from __future__ import annotations

from pathlib import Path
from string import Template

from PySide6.QtGui import QColor, QFont, QPalette

TOKENS: dict[str, str] = {
    "bg": "#f3f5f8",
    "surface": "#ffffff",
    "row_alt": "#f8fafc",
    "header_bg": "#f5f7fa",
    "border": "#e1e6ed",
    "border_strong": "#cbd3de",
    "text": "#1b2433",
    "muted": "#66728a",
    "disabled_text": "#a3acbb",
    "disabled_bg": "#f1f3f6",
    "hover": "#f1f4f8",
    "pressed": "#e6ebf1",
    "selection": "#d9f3f6",
    "scroll": "#c9d1dc",
    "topbar": "#0b1d36",
    "topbar_muted": "#93a4bf",
    "topbar_chip": "#1f3456",
    "topbar_chip_text": "#c9d4e5",
    "accent": "#12b5c9",
    "accent_strong": "#0a8394",
    "accent_hover": "#08707f",
    "accent_soft": "#e3f6f8",
    "success": "#18864b",
    "success_bg": "#e5f5ec",
    "success_border": "#b5e2c8",
    "danger": "#c93b3b",
    "danger_bg": "#fdeeee",
    "danger_border": "#f2c2c2",
    "warning": "#a86b00",
    "warning_strong": "#f2b632",
    "warning_bg": "#fff6dd",
    "warning_border": "#f4dc9c",
    "info": "#2862c4",
    "info_bg": "#e9f0fc",
    "info_border": "#c3d5f3",
    "neutral_bg": "#eef1f5",
}

UI_FONTS = ["Segoe UI", "Inter", "Arial"]
MONO_FONTS = ["Cascadia Mono", "Consolas", "Courier New"]


def ui_font(pixel_size: int = 13) -> QFont:
    font = QFont()
    font.setFamilies(UI_FONTS)
    font.setPixelSize(pixel_size)
    return font


def mono_font(pixel_size: int = 12) -> QFont:
    font = QFont()
    font.setFamilies(MONO_FONTS)
    font.setPixelSize(pixel_size)
    font.setStyleHint(QFont.StyleHint.Monospace)
    return font


def build_palette() -> QPalette:
    """Pin a light palette so Fusion doesn't switch to dark under the OS theme."""
    t = {k: QColor(v) for k, v in TOKENS.items()}
    p = QPalette()
    role = QPalette.ColorRole
    p.setColor(role.Window, t["bg"])
    p.setColor(role.WindowText, t["text"])
    p.setColor(role.Base, t["surface"])
    p.setColor(role.AlternateBase, t["row_alt"])
    p.setColor(role.Text, t["text"])
    p.setColor(role.PlaceholderText, t["disabled_text"])
    p.setColor(role.Button, t["surface"])
    p.setColor(role.ButtonText, t["text"])
    p.setColor(role.Highlight, t["selection"])
    p.setColor(role.HighlightedText, t["text"])
    p.setColor(role.ToolTipBase, t["topbar"])
    p.setColor(role.ToolTipText, QColor("#ffffff"))
    p.setColor(QPalette.ColorGroup.Disabled, role.Text, t["disabled_text"])
    p.setColor(QPalette.ColorGroup.Disabled, role.ButtonText, t["disabled_text"])
    p.setColor(QPalette.ColorGroup.Disabled, role.WindowText, t["disabled_text"])
    return p


_QSS = Template(
    """
QMainWindow, QWidget#Body { background: $bg; }
QToolTip { background: $topbar; color: #ffffff; border: none; padding: 6px 8px; }

/* Header */
QFrame#Header { background: $topbar; }
QLabel#HeaderTitle { color: #ffffff; font-size: 18px; font-weight: 700; }
QLabel#HeaderSubtitle { color: $topbar_muted; font-size: 12px; }
QLabel#Logo {
    background: $accent; color: $topbar; font-size: 14px; font-weight: 800;
    border-radius: 8px; min-width: 36px; max-width: 36px; min-height: 36px; max-height: 36px;
}
QLabel#HeaderKey { color: $topbar_muted; font-size: 11px; font-weight: 600; }

/* Cards */
QFrame#Card { background: $surface; border: 1px solid $border; border-radius: 10px; }
QLabel#CardTitle { font-size: 14px; font-weight: 700; color: $text; }
QLabel#CardSubtitle, QLabel#Muted { color: $muted; font-size: 12px; }
QLabel#FieldKey { color: $muted; font-size: 11px; font-weight: 600; }
QLabel#FieldValue { color: $text; font-size: 13px; font-weight: 600; }
QLabel#Mono { font-family: "Cascadia Mono", Consolas, "Courier New"; font-size: 12px; color: $text; }
QLabel#RowTitle { font-weight: 700; }
QFrame#CharRow { background: $row_alt; border: 1px solid $border; border-radius: 8px; }

/* Buttons */
QPushButton {
    background: $surface; color: $text; border: 1px solid $border_strong;
    border-radius: 6px; padding: 6px 14px; font-weight: 600; min-height: 18px;
}
QPushButton:hover { background: $hover; }
QPushButton:pressed { background: $pressed; }
QPushButton:disabled { color: $disabled_text; background: $disabled_bg; border-color: $border; }
QPushButton[variant="primary"] { background: $accent_strong; color: #ffffff; border-color: $accent_strong; }
QPushButton[variant="primary"]:hover { background: $accent_hover; border-color: $accent_hover; }
QPushButton[variant="primary"]:disabled { background: $disabled_bg; color: $disabled_text; border-color: $border; }
QPushButton[variant="danger"] { color: $danger; border-color: $danger_border; }
QPushButton[variant="danger"]:hover { background: $danger_bg; }
QPushButton[variant="danger"]:disabled { color: $disabled_text; background: $disabled_bg; border-color: $border; }
QPushButton[variant="ghost"] { background: transparent; border: none; color: $muted; padding: 4px 8px; }
QPushButton[variant="ghost"]:hover { background: $hover; color: $text; }

QPushButton[variant="header"] {
    background: transparent; color: $topbar_chip_text; border: 1px solid $topbar_chip; padding: 5px 12px;
}
QPushButton[variant="header"]:hover { background: $topbar_chip; color: #ffffff; }

/* Combo boxes */
QComboBox {
    background: $surface; border: 1px solid $border_strong; border-radius: 6px;
    padding: 4px 26px 4px 8px; min-height: 20px;
}
QComboBox:focus { border-color: $accent; }
QComboBox:disabled { background: $disabled_bg; color: $disabled_text; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: right center; width: 22px; border: none; }
QComboBox::down-arrow { image: url("$chevron_down"); width: 10px; height: 10px; }
QComboBox QAbstractItemView {
    background: $surface; border: 1px solid $border; selection-background-color: $selection;
    selection-color: $text; outline: 0; padding: 4px;
}

/* Tabs (Info window) */
QDialog { background: $bg; }
QTabWidget::pane { background: $surface; border: 1px solid $border; border-radius: 8px; top: -1px; padding: 8px; }
QTabBar::tab {
    background: transparent; color: $muted; padding: 8px 16px; border: none;
    border-bottom: 2px solid transparent; font-weight: 600;
}
QTabBar::tab:selected { color: $accent_strong; border-bottom-color: $accent; }
QTabBar::tab:hover:!selected { color: $text; }

/* Terminal */
QPlainTextEdit#Terminal {
    background: $surface; color: $text; border: 1px solid $border; border-radius: 8px; padding: 8px;
    font-family: "Cascadia Mono", Consolas, "Courier New"; font-size: 13px;
    selection-background-color: $selection; selection-color: $text;
}
QLineEdit#CommandInput { font-family: "Cascadia Mono", Consolas, "Courier New"; font-size: 13px; padding: 7px 10px; }
QLabel#EmptyTitle { font-size: 15px; font-weight: 700; color: $text; }
QLabel#InputError { color: $danger; font-size: 12px; }
QLabel#SaveStatus { border-radius: 6px; padding: 7px 12px; font-weight: 600; border: 1px solid transparent; }
QLabel#SaveStatus[tone="success"] { background: $success_bg; color: $success; border-color: $success_border; }
QLabel#SaveStatus[tone="info"] { background: $info_bg; color: $info; border-color: $info_border; }
QLabel#SaveStatus[tone="warning"] { background: $warning_bg; color: $warning; border-color: $warning_border; }
QLabel#SaveStatus[tone="danger"] { background: $danger_bg; color: $danger; border-color: $danger_border; }

/* Inputs */
QLineEdit, QSpinBox {
    background: $surface; border: 1px solid $border_strong; border-radius: 6px;
    padding: 5px 8px; selection-background-color: $selection; selection-color: $text;
}
QSpinBox { padding: 0 2px 0 8px; min-height: 28px; }
QSpinBox::up-button, QSpinBox::down-button {
    subcontrol-origin: border; width: 18px; border: none; border-left: 1px solid $border;
    background: $header_bg;
}
QSpinBox::up-button { subcontrol-position: top right; border-top-right-radius: 6px; }
QSpinBox::down-button { subcontrol-position: bottom right; border-bottom-right-radius: 6px; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover { background: $pressed; }
QSpinBox::up-arrow { image: url("$chevron_up"); width: 9px; height: 9px; }
QSpinBox::down-arrow { image: url("$chevron_down"); width: 9px; height: 9px; }
QLineEdit:focus, QSpinBox:focus { border-color: $accent; }
QSpinBox:disabled, QLineEdit:disabled { background: $disabled_bg; color: $disabled_text; }
QCheckBox { spacing: 6px; color: $text; }

/* Tables and trees */
QListWidget#CommandList::item { padding: 7px 8px; border-radius: 4px; }
QListWidget#CommandList::item:selected { background: $selection; color: $text; }
QTableView, QTreeWidget, QListWidget {
    background: $surface; alternate-background-color: $row_alt;
    border: 1px solid $border; border-radius: 8px; outline: 0;
    selection-background-color: $selection; selection-color: $text;
}
QTableView::item, QTreeView::item { padding: 4px 6px; border: none; }
QTableView::item:selected, QTreeView::item:selected { background: $selection; color: $text; }
QTableView::item:hover, QTreeView::item:hover { background: $hover; }
QHeaderView::section {
    background: $header_bg; color: $muted; border: none; border-bottom: 1px solid $border;
    padding: 7px 8px; font-size: 11px; font-weight: 700;
}
QTableCornerButton::section { background: $header_bg; border: none; }

/* Log */
QPlainTextEdit#Log {
    background: $row_alt; color: $text; border: 1px solid $border; border-radius: 8px;
    padding: 6px; font-family: "Cascadia Mono", Consolas, "Courier New"; font-size: 12px;
    selection-background-color: $selection; selection-color: $text;
}

/* Status */
QProgressBar#ScanProgress { background: $accent_soft; border: none; border-radius: 1px; }
QProgressBar#ScanProgress::chunk { background: $accent; border-radius: 1px; }
QProgressBar#UpdateProgress {
    background: $accent_soft; border: 1px solid $border; border-radius: 6px;
    min-height: 18px; text-align: center; color: $text; font-weight: 600;
}
QProgressBar#UpdateProgress::chunk { background: $accent; border-radius: 5px; }

QLabel#Pill { border-radius: 13px; padding: 5px 14px; font-size: 12px; font-weight: 700; }
QLabel#Pill[tone="neutral"] { background: $topbar_chip; color: $topbar_chip_text; }
QLabel#Pill[tone="info"] { background: $info; color: #ffffff; }
QLabel#Pill[tone="warning"] { background: $warning_strong; color: $topbar; }
QLabel#Pill[tone="success"] { background: $success; color: #ffffff; }
QLabel#Pill[tone="danger"] { background: $danger; color: #ffffff; }

QLabel#Chip { border-radius: 4px; padding: 2px 8px; font-size: 11px; font-weight: 700; }
QLabel#Chip[tone="neutral"] { background: $neutral_bg; color: $muted; }
QLabel#Chip[tone="accent"] { background: $accent_soft; color: $accent_strong; }
QLabel#Chip[tone="info"] { background: $info_bg; color: $info; }
QLabel#Chip[tone="warning"] { background: $warning_bg; color: $warning; }
QLabel#Chip[tone="success"] { background: $success_bg; color: $success; }
QLabel#Chip[tone="danger"] { background: $danger_bg; color: $danger; }

QFrame#Banner { border-radius: 8px; border: 1px solid $border; background: $surface; }
QFrame#Banner[tone="info"] { background: $info_bg; border-color: $info_border; }
QFrame#Banner[tone="success"] { background: $success_bg; border-color: $success_border; }
QFrame#Banner[tone="warning"] { background: $warning_bg; border-color: $warning_border; }
QFrame#Banner[tone="danger"] { background: $danger_bg; border-color: $danger_border; }
QFrame#Banner QLabel { background: transparent; font-weight: 600; }
QFrame#Banner[tone="info"] QLabel { color: $info; }
QFrame#Banner[tone="success"] QLabel { color: $success; }
QFrame#Banner[tone="warning"] QLabel { color: $warning; }
QFrame#Banner[tone="danger"] QLabel { color: $danger; }

QSplitter::handle { background: transparent; }
QStatusBar { background: $surface; border-top: 1px solid $border; color: $muted; }
QStatusBar::item { border: none; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: $scroll; border-radius: 3px; min-height: 28px; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: $scroll; border-radius: 3px; min-width: 28px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
"""
)


_ASSETS = Path(__file__).resolve().parent / "assets"


def build_stylesheet() -> str:
    return _QSS.substitute(
        TOKENS,
        chevron_down=(_ASSETS / "chevron-down.svg").as_posix(),
        chevron_up=(_ASSETS / "chevron-up.svg").as_posix(),
    )
