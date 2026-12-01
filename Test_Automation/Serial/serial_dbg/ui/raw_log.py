"""Raw packet log: every received line with its timestamp; the latest packet is highlighted."""
from __future__ import annotations

from PySide6.QtGui import QColor, QTextCursor, QTextFormat
from PySide6.QtWidgets import QCheckBox, QPlainTextEdit, QTextEdit, QWidget

from .. import config
from ..capture import stamp
from ..decode.framer import Line
from .theme import TOKENS
from .widgets import Card, muted_label

HIGHLIGHT_MAX_LINES = 12  # the newest batch, up to this many lines, is highlighted


class RawLogPanel(Card):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Raw Packet Log", "Received lines with PC timestamps, exactly as decoded", parent)
        self._follow = QCheckBox("Follow")
        self._follow.setChecked(True)
        self._follow.setToolTip("Keep the newest line in view")
        self._count = muted_label("0 lines")
        self.header.addWidget(self._count)
        self.header.addWidget(self._follow)

        self._view = QPlainTextEdit()
        self._view.setObjectName("RawLog")
        self._view.setReadOnly(True)
        self._view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._view.setMaximumBlockCount(config.RAW_VIEW_MAX_LINES)
        self._view.setPlaceholderText("No data received yet.")
        self.body.addWidget(self._view, 1)
        self._total = 0

    def append(self, lines: list[Line]) -> None:
        if not lines:
            return
        text = "\n".join(f"{stamp(line.received)}  {line.text}" + ("" if line.complete else "  <incomplete>")
                         for line in lines)
        bar = self._view.verticalScrollBar()
        at = bar.value()
        self._view.appendPlainText(text)
        self._total += len(lines)
        self._count.setText(f"{self._total:,} lines")
        self._highlight(min(len(lines), HIGHLIGHT_MAX_LINES))
        if self._follow.isChecked():
            bar.setValue(bar.maximum())
        else:
            bar.setValue(at)

    def apply_theme(self) -> None:
        selections = self._view.extraSelections()
        for selection in selections:
            selection.format.setBackground(QColor(TOKENS["accent_soft"]))
        self._view.setExtraSelections(selections)

    def clear(self) -> None:
        self._view.clear()
        self._view.setExtraSelections([])
        self._total = 0
        self._count.setText("0 lines")

    def _highlight(self, count: int) -> None:
        cursor = self._view.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        cursor.movePosition(QTextCursor.MoveOperation.PreviousBlock, QTextCursor.MoveMode.MoveAnchor, count - 1)
        cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        selection = QTextEdit.ExtraSelection()
        selection.cursor = cursor
        selection.format.setBackground(QColor(TOKENS["accent_soft"]))
        selection.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
        self._view.setExtraSelections([selection])
