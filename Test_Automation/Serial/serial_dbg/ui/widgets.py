"""Small reusable widgets. Styling lives in theme.py, keyed by objectName/tone."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget


def repolish(widget: QWidget) -> None:
    """Re-apply the stylesheet after a dynamic property (e.g. ``tone``) changes."""
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def set_flag(widget: QWidget, name: str, on: bool) -> None:
    """Set a boolean style property (e.g. ``stale``) and restyle only when it changed."""
    if bool(widget.property(name)) != on:
        widget.setProperty(name, on)
        repolish(widget)


def make_button(text: str, variant: str = "secondary", tooltip: str = "") -> QPushButton:
    button = QPushButton(text)
    button.setProperty("variant", variant)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    if tooltip:
        button.setToolTip(tooltip)
    return button


def muted_label(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setObjectName("Muted")
    return label


def field_label(text: str, object_name: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName(object_name)
    return label


class ToneLabel(QLabel):
    """A pill/chip label whose colours come from its ``tone`` property."""

    def __init__(self, object_name: str, text: str = "", tone: str = "neutral",
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_tone(text, tone)

    def set_tone(self, text: str, tone: str) -> None:
        self.setText(text)
        if self.property("tone") != tone:
            self.setProperty("tone", tone)
            repolish(self)


class Card(QFrame):
    """Bordered panel with a title row (``header``) and a ``body`` layout."""

    def __init__(self, title: str, subtitle: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 16)
        outer.setSpacing(12)

        self.header = QHBoxLayout()
        self.header.setSpacing(8)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(field_label(title, "CardTitle"))
        if subtitle:
            sub = field_label(subtitle, "CardSubtitle")
            sub.setWordWrap(True)
            titles.addWidget(sub)
        self.header.addLayout(titles, 1)
        outer.addLayout(self.header)

        self.body = QVBoxLayout()
        self.body.setSpacing(10)
        outer.addLayout(self.body, 1)


class Banner(QFrame):
    """Dismissible inline message shown above the workspace."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Banner")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 8, 8)
        self._label = QLabel()
        self._label.setWordWrap(True)
        self._label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        close = make_button("✕", "ghost", "Dismiss")
        close.clicked.connect(self.hide)
        layout.addWidget(self._label, 1)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
        self.hide()

    def show_message(self, text: str, tone: str) -> None:
        self._label.setText(text)
        self.setProperty("tone", tone)
        repolish(self)
        repolish(self._label)
        self.show()
