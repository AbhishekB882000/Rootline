"""Small reusable widgets. Styling lives in theme.py, keyed by objectName/tone."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .. import config


def repolish(widget: QWidget) -> None:
    """Re-apply the stylesheet after a dynamic property (e.g. ``tone``) changes."""
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def fit_to_screen(window: QWidget, width: int, height: int, margin: int = 24) -> None:
    """Resize to ``width`` x ``height``, shrunk to the screen's free area (taskbar excluded),
    so footers stay visible at high display scaling. Dialogs also get maximise/minimise buttons."""
    if isinstance(window, QDialog):
        window.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        window.setWindowFlag(Qt.WindowType.WindowMinimizeButtonHint, True)
    parent = window.parentWidget()
    screen = (parent.screen() if parent is not None else None) or QGuiApplication.primaryScreen()
    if screen is None:
        window.resize(width, height)
        return
    free = screen.availableGeometry()
    # The title bar is outside the client area: leave room for it too.
    w = min(width, free.width() - margin)
    h = min(height, free.height() - margin - 40)
    window.resize(w, h)
    window.move(free.x() + (free.width() - w) // 2, free.y() + max(0, (free.height() - h - 40) // 2))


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
        title_label = QLabel(title)
        title_label.setObjectName("CardTitle")
        titles.addWidget(title_label)
        if subtitle:
            sub = QLabel(subtitle)
            sub.setObjectName("CardSubtitle")
            sub.setWordWrap(True)
            titles.addWidget(sub)
        self.header.addLayout(titles, 1)
        outer.addLayout(self.header)

        self.body = QVBoxLayout()
        self.body.setSpacing(10)
        outer.addLayout(self.body, 1)


def gap_card(no_ack: bool) -> tuple[Card, QSpinBox]:
    """The 'Gap between data packets' setting of the update and brownout windows.

    ``no_ack`` (Software No Ack, Brownout No Ack): BLE OTA mode 0 adds no gap - each write's
    response paces the transfer (App_Team_BLE_OTA_Spec.md section 2) - so the card only says so
    and its spin box stays hidden at 0 ms."""
    if no_ack:
        card = Card("Gap between data packets", "None: mode 0 sends each packet as soon as the previous "
                                                "write is confirmed. Lost or damaged packets are NACKed by "
                                                "the charger and resent from there.")
        gap = QSpinBox()
        gap.setRange(0, 0)
        gap.setSuffix(" ms")
        gap.hide()
        card.header.addWidget(gap, 0, Qt.AlignmentFlag.AlignVCenter)
        return card, gap
    subtitle = "Minimum time from one data packet to the next. Each packet still waits for its ACK (00 CC)."
    tooltip = "0 ms adds no wait: the next packet goes as soon as the ACK arrives."
    card = Card("Gap between data packets", subtitle)
    gap = QSpinBox()
    gap.setRange(config.OTA_PACKET_GAP_MIN_MS, config.OTA_PACKET_GAP_MAX_MS)
    gap.setSingleStep(5)
    gap.setValue(config.OTA_PACKET_GAP_MS)
    gap.setSuffix(" ms")
    gap.setMinimumWidth(90)
    gap.setToolTip(tooltip)
    card.header.addWidget(gap, 0, Qt.AlignmentFlag.AlignVCenter)
    return card, gap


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
