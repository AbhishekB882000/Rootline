"""Raw hex / ASCII monitor widget."""
from __future__ import annotations

from PyQt5.QtGui import QColor, QFont, QTextCharFormat, QTextCursor
from PyQt5.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

MAX_LINES = 5000
_COLORS = {
    "RX": "#2563EB",
    "TX": "#00796B",
    "text": "#333333",
    "meta": "#666666",
    "bad": "#DC2626",
}


def _format(color: str) -> QTextCharFormat:
    fmt = QTextCharFormat()
    fmt.setForeground(QColor(color))
    return fmt


class LogViewer(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        title = QLabel("Raw monitor")
        title.setObjectName("sectionTitle")
        self.pause = QCheckBox("Pause")
        self.show_ascii = QCheckBox("ASCII")
        clear = QPushButton("Clear view")
        clear.clicked.connect(self.clear)

        head = QHBoxLayout()
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(self.show_ascii)
        head.addWidget(self.pause)
        head.addWidget(clear)

        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setMaximumBlockCount(MAX_LINES)
        self.view.setLineWrapMode(QPlainTextEdit.NoWrap)
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.Monospace)
        mono.setPointSize(9)
        self.view.setFont(mono)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(head)
        layout.addWidget(self.view)

    def clear(self) -> None:
        self.view.clear()

    def add_entries(self, entries: list) -> None:
        if self.pause.isChecked() or not entries:
            return
        bar = self.view.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        cursor = QTextCursor(self.view.document())
        cursor.movePosition(QTextCursor.End)
        cursor.beginEditBlock()
        for entry in entries[-MAX_LINES:]:
            if not self.view.document().isEmpty():
                cursor.insertText("\n")
            self._write(cursor, entry)
        cursor.endEditBlock()
        if at_bottom:
            bar.setValue(bar.maximum())

    def _write(self, cursor: QTextCursor, entry: dict) -> None:
        direction = entry["direction"]
        cursor.insertText(f"{entry['ts']}  ", _format(_COLORS["meta"]))
        cursor.insertText(f"[{direction}]  ", _format(_COLORS.get(direction, _COLORS["text"])))
        cursor.insertText(entry["hex"], _format(_COLORS["text"]))
        if self.show_ascii.isChecked() and entry["ascii"]:
            cursor.insertText(f"  {entry['ascii']}", _format(_COLORS["meta"]))
        note = "  |  ".join(part for part in (entry["packet_name"], entry["decoded"]) if part)
        if note:
            color = _COLORS["bad"] if entry["decoded"].endswith("cs=FAIL") else _COLORS["meta"]
            cursor.insertText(f"  |  {note}", _format(color))
