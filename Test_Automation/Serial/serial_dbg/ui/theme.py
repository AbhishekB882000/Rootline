"""Colour tokens (dark and light), Qt palette and stylesheet. All colours come from TOKENS.

Same structure and object names as the Bluetooth ATE theme. Dark suits long monitoring
sessions; light matches the portal (navy top bar, white canvas). ``set_mode`` swaps the
tokens in place, so modules that imported TOKENS / CHART see the new colours; widgets
that cache a colour repaint through their ``apply_theme``.
"""
from __future__ import annotations

from pathlib import Path
from string import Template

from PySide6.QtGui import QColor, QFont, QPalette

MODES = ("dark", "light")

DARK: dict[str, str] = {
    "bg": "#0a1220",
    "surface": "#111c2e",
    "surface_raised": "#16243a",
    "row_alt": "#0e1828",
    "header_bg": "#13203a",
    "border": "#22324b",
    "border_strong": "#33486a",
    "text": "#e3e9f2",
    "muted": "#8b9ab3",
    "disabled_text": "#56657d",
    "disabled_bg": "#152136",
    "hover": "#1b2b45",
    "pressed": "#22365a",
    "selection": "#0e4a57",
    "scroll": "#2c3f5e",
    "topbar": "#071022",
    "topbar_muted": "#8b9ab3",
    "topbar_chip": "#1c2e4d",
    "topbar_chip_text": "#c9d4e5",
    "accent": "#22c3d6",
    "accent_strong": "#14a6b8",
    "accent_hover": "#0f8d9d",
    "accent_soft": "#0f3340",
    "success": "#3ccf7f",
    "success_bg": "#0f2e22",
    "success_border": "#1f5a3f",
    "danger": "#ff6b6b",
    "danger_bg": "#3a1518",
    "danger_border": "#6b2a2e",
    "warning": "#f2b632",
    "warning_bg": "#33270c",
    "warning_border": "#5e4a17",
    "info": "#6ea8ff",
    "info_bg": "#13264a",
    "info_border": "#264a85",
    "neutral_bg": "#1a2840",
    "on_accent": "#04121c",  # text on accent / tone fills
}

LIGHT: dict[str, str] = {
    "bg": "#f3f5f8",
    "surface": "#ffffff",
    "surface_raised": "#ffffff",
    "row_alt": "#f7f9fb",
    "header_bg": "#f1f4f8",
    "border": "#dde3ea",
    "border_strong": "#c5ced9",
    "text": "#1b2533",
    "muted": "#5f6c7e",
    "disabled_text": "#9aa5b4",
    "disabled_bg": "#eef1f5",
    "hover": "#eef3f8",
    "pressed": "#e2e9f1",
    "selection": "#cdeff3",
    "scroll": "#c5ced9",
    "topbar": "#0b1f3a",
    "topbar_muted": "#9fb0c8",
    "topbar_chip": "#1d3557",
    "topbar_chip_text": "#dbe4f0",
    "accent": "#0fb5c9",
    "accent_strong": "#0b8696",
    "accent_hover": "#0a7584",
    "accent_soft": "#e0f6f8",
    "success": "#138a4f",
    "success_bg": "#e8f7ef",
    "success_border": "#b7e3c9",
    "danger": "#d63939",
    "danger_bg": "#fdecec",
    "danger_border": "#f3b9b9",
    "warning": "#b26b00",
    "warning_bg": "#fff6e0",
    "warning_border": "#f0d48a",
    "info": "#2563c9",
    "info_bg": "#e8f0fd",
    "info_border": "#b8cdf3",
    "neutral_bg": "#eef1f5",
    "on_accent": "#ffffff",
}

# Trend series colours: distinct hues with similar lightness, readable on each surface.
_CHARTS = {
    "dark": {"colors": ["#22c3d6", "#f2b632", "#ff7a59", "#a78bfa", "#3ccf7f", "#f472b6"],
             "grid": "#22324b", "text": "#8b9ab3"},
    "light": {"colors": ["#0b8fa0", "#d97706", "#e0533d", "#7c5cd6", "#15965a", "#d6408f"],
              "grid": "#e3e8ee", "text": "#5f6c7e"},
}

TOKENS: dict[str, str] = dict(DARK)
CHART: dict[str, list[str] | str] = dict(_CHARTS["dark"])
_mode = "dark"


def mode() -> str:
    return _mode


def set_mode(name: str) -> None:
    """Switch the tokens in place (unknown names fall back to dark)."""
    global _mode
    _mode = name if name in MODES else "dark"
    TOKENS.clear()
    TOKENS.update(LIGHT if _mode == "light" else DARK)
    CHART.clear()
    CHART.update(_CHARTS[_mode])


def chart_color(index: int) -> str:
    colors = CHART["colors"]
    assert isinstance(colors, list)
    return colors[index % len(colors)]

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
    """Pin the palette to the current mode so Fusion doesn't follow the OS theme."""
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
    p.setColor(role.ToolTipBase, t["surface_raised"])
    p.setColor(role.ToolTipText, t["text"])
    p.setColor(QPalette.ColorGroup.Disabled, role.Text, t["disabled_text"])
    p.setColor(QPalette.ColorGroup.Disabled, role.ButtonText, t["disabled_text"])
    p.setColor(QPalette.ColorGroup.Disabled, role.WindowText, t["disabled_text"])
    return p


_QSS = Template(
    """
QMainWindow, QWidget#Body { background: $bg; }
QWidget#Page { background: transparent; }
QToolTip { background: $surface_raised; color: $text; border: 1px solid $border_strong; padding: 6px 8px; }
QLabel { color: $text; }

/* Header */
QFrame#Header { background: $topbar; border-bottom: 1px solid $border; }
QLabel#HeaderTitle { color: #ffffff; font-size: 18px; font-weight: 700; }
QLabel#HeaderSubtitle { color: $topbar_muted; font-size: 12px; }
QLabel#Logo {
    background: $accent; color: $topbar; font-size: 14px; font-weight: 800;
    border-radius: 8px; min-width: 36px; max-width: 36px; min-height: 36px; max-height: 36px;
}

/* Cards */
QFrame#Card { background: $surface; border: 1px solid $border; border-radius: 10px; }
QLabel#CardTitle { font-size: 14px; font-weight: 700; color: $text; }
QLabel#CardSubtitle, QLabel#Muted { color: $muted; font-size: 12px; }
QLabel#FieldKey { color: $muted; font-size: 11px; font-weight: 600; }
QLabel#FieldValue { color: $text; font-size: 13px; font-weight: 600; }
QLabel#Mono { font-family: "Cascadia Mono", Consolas, "Courier New"; font-size: 12px; color: $text; }

/* KPI cards */
QFrame#Kpi { background: $surface; border: 1px solid $border; border-radius: 10px; }
QFrame#Kpi[fresh="true"] { border-color: $accent; }
QFrame#Kpi[stale="true"] { border-color: $warning_border; }
QLabel#KpiLabel { color: $muted; font-size: 11px; font-weight: 700; }
QLabel#KpiValue { color: $text; font-size: 26px; font-weight: 700; }
QFrame#Kpi[stale="true"] QLabel#KpiValue { color: $warning; }
QFrame#Kpi[na="true"] QLabel#KpiValue { color: $muted; }
QLabel#KpiUnit { color: $muted; font-size: 13px; font-weight: 600; }
QLabel#KpiSource { color: $disabled_text; font-size: 10px; }

/* Buttons */
QPushButton {
    background: $surface_raised; color: $text; border: 1px solid $border_strong;
    border-radius: 6px; padding: 6px 14px; font-weight: 600; min-height: 18px;
}
QPushButton:hover { background: $hover; }
QPushButton:pressed { background: $pressed; }
QPushButton:disabled { color: $disabled_text; background: $disabled_bg; border-color: $border; }
QPushButton[variant="primary"] { background: $accent_strong; color: $on_accent; border-color: $accent_strong; }
QPushButton[variant="primary"]:hover { background: $accent; border-color: $accent; }
QPushButton[variant="primary"]:disabled { background: $disabled_bg; color: $disabled_text; border-color: $border; }
QPushButton[variant="danger"] { color: $danger; border-color: $danger_border; background: transparent; }
QPushButton[variant="danger"]:hover { background: $danger_bg; }
QPushButton[variant="danger"]:disabled { color: $disabled_text; background: $disabled_bg; border-color: $border; }
QPushButton[variant="ghost"] { background: transparent; border: none; color: $muted; padding: 4px 8px; }
QPushButton[variant="ghost"]:hover { background: $hover; color: $text; }
QPushButton[variant="header"] {
    background: transparent; color: $topbar_chip_text; border: 1px solid $topbar_chip; padding: 5px 12px;
}
QPushButton[variant="header"]:hover { background: $topbar_chip; color: #ffffff; }

/* Combo boxes and inputs */
QComboBox {
    background: $surface_raised; color: $text; border: 1px solid $border_strong; border-radius: 6px;
    padding: 4px 26px 4px 8px; min-height: 20px;
}
QComboBox:focus { border-color: $accent; }
QComboBox:disabled { background: $disabled_bg; color: $disabled_text; }
QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: right center; width: 22px; border: none; }
QComboBox::down-arrow { image: url("$chevron_down"); width: 10px; height: 10px; }
QComboBox QAbstractItemView {
    background: $surface_raised; color: $text; border: 1px solid $border; selection-background-color: $selection;
    selection-color: $text; outline: 0; padding: 4px;
}
QLineEdit {
    background: $surface_raised; color: $text; border: 1px solid $border_strong; border-radius: 6px;
    padding: 5px 8px; selection-background-color: $selection; selection-color: $text;
}
QLineEdit:focus { border-color: $accent; }
QCheckBox { spacing: 6px; color: $text; }

/* Tabs */
QTabWidget::pane { background: transparent; border: none; top: -1px; }
QTabBar::tab {
    background: transparent; color: $muted; padding: 8px 16px; border: none;
    border-bottom: 2px solid transparent; font-weight: 600;
}
QTabBar::tab:selected { color: $accent; border-bottom-color: $accent; }
QTabBar::tab:hover:!selected { color: $text; }

/* Raw packet log */
QPlainTextEdit#RawLog {
    background: $row_alt; color: $text; border: 1px solid $border; border-radius: 8px; padding: 6px;
    font-family: "Cascadia Mono", Consolas, "Courier New"; font-size: 12px;
    selection-background-color: $selection; selection-color: $text;
}

/* Trees */
QTreeWidget {
    background: $surface; alternate-background-color: $row_alt; color: $text;
    border: 1px solid $border; border-radius: 8px; outline: 0;
    selection-background-color: $selection; selection-color: $text;
}
QTreeView::item { padding: 4px 6px; border: none; }
QTreeView::item:selected { background: $selection; color: $text; }
QTreeView::item:hover { background: $hover; }
QHeaderView::section {
    background: $header_bg; color: $muted; border: none; border-bottom: 1px solid $border;
    padding: 7px 8px; font-size: 11px; font-weight: 700;
}

/* Live Decoder (no ::item rules on the table: they would hide the problem-row tints) */
QTableView {
    background: $surface; alternate-background-color: $row_alt; color: $text;
    border: 1px solid $border; border-radius: 8px; outline: 0;
    selection-background-color: $selection; selection-color: $text; gridline-color: $border;
}
QListWidget#CategoryList {
    background: $surface; color: $text; border: 1px solid $border; border-radius: 8px; outline: 0; padding: 4px;
}
QListWidget#CategoryList::item { padding: 5px 4px; border-radius: 4px; font-weight: 600; }
QListWidget#CategoryList::item:hover { background: $hover; }
QListWidget#CategoryList::item:selected { background: $selection; }
QLabel#SummaryValue { color: $text; font-size: 12px; font-weight: 600; }
QLabel#SummaryValue[tone="success"] { color: $success; }
QLabel#SummaryValue[tone="warning"] { color: $warning; }
QLabel#SummaryValue[tone="danger"] { color: $danger; }
QLabel#DetailNotes {
    background: $warning_bg; color: $text; border: 1px solid $warning_border; border-radius: 6px;
    padding: 8px 10px; font-size: 12px;
}

/* Heap bar */
QProgressBar#HeapBar {
    background: $neutral_bg; border: 1px solid $border; border-radius: 6px;
    min-height: 16px; max-height: 16px; text-align: center; color: $text; font-size: 11px; font-weight: 700;
}
QProgressBar#HeapBar::chunk { background: $accent_strong; border-radius: 5px; }
QProgressBar#ReplayBar { background: $neutral_bg; border: none; border-radius: 2px; max-height: 4px; }
QProgressBar#ReplayBar::chunk { background: $accent; border-radius: 2px; }

QLabel#Pill { border-radius: 13px; padding: 5px 14px; font-size: 12px; font-weight: 700; }
QLabel#Pill[tone="neutral"] { background: $topbar_chip; color: $topbar_chip_text; }
QLabel#Pill[tone="info"] { background: $info; color: $on_accent; }
QLabel#Pill[tone="warning"] { background: $warning; color: $on_accent; }
QLabel#Pill[tone="success"] { background: $success; color: $on_accent; }
QLabel#Pill[tone="danger"] { background: $danger; color: $on_accent; }

QLabel#Chip { border-radius: 4px; padding: 2px 8px; font-size: 11px; font-weight: 700; }
QLabel#Chip[tone="neutral"] { background: $neutral_bg; color: $muted; }
QLabel#Chip[tone="accent"] { background: $accent_soft; color: $accent; }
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

QLabel#EmptyTitle { font-size: 15px; font-weight: 700; color: $text; }
QFileDialog, QMessageBox, QDialog { background: $bg; }
QScrollArea { background: transparent; border: none; }
QSplitter::handle { background: transparent; }
QStatusBar { background: $topbar; border-top: 1px solid $border; color: $muted; }
QStatusBar::item { border: none; }
QStatusBar QLabel { color: $muted; }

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
    return _QSS.substitute(TOKENS, chevron_down=(_ASSETS / "chevron-down.svg").as_posix())
