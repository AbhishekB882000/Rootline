"""Command buttons (with registry badges), a wrapping flow layout and collapsible sections."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetItem,
)

from ...ui.theme import TOKENS
from ...ui.widgets import ToneLabel, make_button, repolish
from ..registry import Category, Command

LABEL_CHARS = 34
OTHER_MODEL_TIP = "Not in SpinAir LC firmware"
ACCESS_BADGE = {"RO": "RO", "RW": "RW", "WO": "WO", "WO_ACTION": "ACTION", "UNDEFINED": "UNDEFINED"}
ACCESS_STYLE = {"RO": "ro", "RW": "rw", "WO": "action", "WO_ACTION": "action", "UNDEFINED": "undefined"}

#: Button colours per access class (spec 3.2), from the app's theme tokens.
QSS = f"""
QPushButton#Cmd {{ text-align: left; padding: 4px 8px; border-radius: 6px; min-height: 22px; }}
QPushButton#Cmd[access="ro"] {{ background: {TOKENS['surface']}; border: 1px solid {TOKENS['border_strong']}; }}
QPushButton#Cmd[access="rw"] {{ background: {TOKENS['accent_soft']}; border: 1px solid {TOKENS['accent_strong']}; }}
QPushButton#Cmd[access="action"] {{ background: {TOKENS['surface']}; border: 2px solid {TOKENS['warning_strong']}; }}
QPushButton#Cmd[access="undefined"] {{ background: {TOKENS['surface']}; border: 1px dashed {TOKENS['muted']}; }}
QPushButton#Cmd:hover {{ background: {TOKENS['hover']}; }}
QPushButton#Cmd[selected="true"] {{ background: {TOKENS['selection']}; }}
QPushButton#Cmd:disabled {{ background: {TOKENS['disabled_bg']}; border: 1px dashed {TOKENS['border_strong']}; }}
QPushButton#Cmd QLabel {{ background: transparent; }}
QToolButton#SectionToggle {{ border: none; font-size: 13px; font-weight: 700; color: {TOKENS['text']}; padding: 4px 2px; }}
QFrame#DetailBanner {{ border-radius: 6px; padding: 6px; }}
"""


def elide(text: str, limit: int = LABEL_CHARS) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


class CommandButton(QPushButton):
    """``<code> <name>`` with the access badge, an amber ECHO badge and ⚠ for confirm-first."""

    def __init__(self, command: Command, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.command = command
        self.setObjectName("Cmd")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("access", ACCESS_STYLE[command.access_class])
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 3, 6, 3)
        row.setSpacing(5)
        name = QLabel(elide(command.label))
        row.addWidget(name, 1)
        row.addWidget(ToneLabel("Chip", ACCESS_BADGE[command.access_class],
                                "accent" if command.access_class == "RW" else
                                "warning" if command.access_class in ("WO", "WO_ACTION") else "neutral"))
        if command.echo_only:
            row.addWidget(ToneLabel("Chip", "ECHO", "warning"))
        if command.confirm_before_send:
            warn = QLabel("⚠")
            warn.setStyleSheet(f"color: {TOKENS['warning']}; font-weight: 700;")
            row.addWidget(warn)
        for child in self.findChildren(QLabel):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        tips = [f"{command.label}", f"{command.category}", f"Access: {command.access_class}",
                f"Status: {command.raw.get('lc_status') or '-'}"]
        if command.echo_only:
            tips.append("SpinAir LC: Echo only")
        if command.confirm_before_send:
            tips.append("Asks for confirmation before sending")
        self._tip = "\n".join(tips)
        self.setToolTip(OTHER_MODEL_TIP if command.other_model else self._tip)
        self.setMinimumSize(row.sizeHint())
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return self.layout().sizeHint()

    def set_selected(self, selected: bool) -> None:
        if self.property("selected") != selected:
            self.setProperty("selected", selected)
            repolish(self)


class FlowLayout(QLayout):
    """Lays widgets out left to right, wrapping to the next row (the Qt flow-layout example)."""

    def __init__(self, parent: QWidget | None = None, spacing: int = 6) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self.setSpacing(spacing)
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item: QLayoutItem) -> None:  # noqa: N802 - Qt override
        self._items.append(item)

    def add(self, widget: QWidget) -> None:
        self.addChildWidget(widget)
        self.addItem(QWidgetItem(widget))

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:  # noqa: N802 - Qt override
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:  # noqa: N802 - Qt override
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:  # noqa: N802 - Qt override
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802 - Qt override
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802 - Qt override
        return self._arrange(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802 - Qt override
        super().setGeometry(rect)
        self._arrange(rect, apply=True)

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802 - Qt override
        size = QSize()
        for item in self._items:
            if not item.isEmpty():
                size = size.expandedTo(item.minimumSize())
        return size

    def _arrange(self, rect: QRect, apply: bool) -> int:
        x, y, line = rect.x(), rect.y(), 0
        gap = self.spacing()
        for item in self._items:
            if item.isEmpty():               # hidden by the search / other-model filter
                continue
            hint = item.sizeHint()
            if x + hint.width() > rect.right() and line > 0:
                x, y, line = rect.x(), y + line + gap, 0
            if apply:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + gap
            line = max(line, hint.height())
        return y + line - rect.y()


class CategorySection(QWidget):
    """A collapsible category: header (name, command count, Read all) and a grid of buttons."""

    command_clicked = Signal(object)        # Command
    read_all_requested = Signal(object)     # Category

    def __init__(self, number: int, category: Category, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.category = category
        self._number = number
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 2, 0, 6)
        outer.setSpacing(4)
        head = QHBoxLayout()
        self._toggle = QToolButton()
        self._toggle.setObjectName("SectionToggle")
        self._toggle.setCheckable(True)
        self._toggle.setChecked(number == 1)
        self._toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._toggle.setArrowType(Qt.ArrowType.DownArrow if number == 1 else Qt.ArrowType.RightArrow)
        self._toggle.toggled.connect(self._on_toggled)
        # a long title must not widen the list (it would scroll sideways instead of wrapping the buttons)
        self._toggle.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._toggle.setMinimumWidth(0)
        self.read_all = make_button("Read all", "ghost", "GET every active, GET-capable command in this "
                                    "category, one at a time with the configured frame gap")
        self.read_all.clicked.connect(lambda: self.read_all_requested.emit(self.category))
        head.addWidget(self._toggle, 1)
        head.addWidget(self.read_all)
        outer.addLayout(head)
        self._body = QWidget()
        self._flow = FlowLayout(self._body)
        self.buttons: list[CommandButton] = []
        for command in category.commands:
            button = CommandButton(command, self._body)
            button.clicked.connect(lambda _=False, c=command: self.command_clicked.emit(c))
            self._flow.add(button)
            self.buttons.append(button)
        self._body.setVisible(number == 1)
        outer.addWidget(self._body)
        self.set_counts(len(self.buttons))

    def set_counts(self, shown: int) -> None:
        total = len(self.category.commands)
        count = f"{total}" if shown == total else f"{shown} of {total}"
        title = self.category.title.replace("&", "&&")          # '&' alone marks a shortcut in Qt
        self._toggle.setText(f"{self._number}. {title} ({count})")
        self._toggle.setToolTip(f"{self.category.title} ({count})")

    def expand(self, open_: bool) -> None:
        self._toggle.setChecked(open_)

    def _on_toggled(self, checked: bool) -> None:
        self._toggle.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)
        self._body.setVisible(checked)
