"""Request/reply log: time | command | operation | TX | RX | decoded | result, with CSV export."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ... import config, rootline
from ...ui.theme import TOKENS, mono_font
from ...ui.widgets import make_button, muted_label
from .. import log as logfile
from ..service import LogEntry, Result

MAX_ROWS = config.TERMINAL_MAX_ENTRIES
_COLOURS = {Result.OK: "success", Result.ECHO: "warning", Result.VERIFY_PASS: "success",
            Result.REJECTED: "danger", Result.TIMEOUT: "danger", Result.VERIFY_FAIL: "danger", Result.ERROR: "danger"}
_SHOWN = ("time", "command", "op", "TX", "RX", "decoded value", "result")


class LogPane(QWidget):
    snapshot_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        #: The connected charger, for the export's session name (set by the window).
        self.device_text: Callable[[], str] = lambda: ""
        super().__init__(parent)
        self._entries: list[LogEntry] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        head = QHBoxLayout()
        title = QLabel("Log")
        title.setObjectName("CardTitle")
        self._count = muted_label()
        clear = make_button("Clear", tooltip="Clear the log")
        clear.clicked.connect(self.clear)
        export = make_button("Export CSV", tooltip="Save the log as CSV")
        export.clicked.connect(self._export)
        self.snapshot = make_button("Export configuration snapshot",
                                    tooltip="GET every active read/write command and save the values as JSON")
        self.snapshot.clicked.connect(self.snapshot_requested.emit)
        head.addWidget(title)
        head.addWidget(self._count, 1)
        for button in (self.snapshot, export, clear):
            head.addWidget(button)
        layout.addLayout(head)
        self._table = QTableWidget(0, len(_SHOWN))
        self._table.setHorizontalHeaderLabels(list(_SHOWN))
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.verticalHeader().setVisible(False)
        self._table.verticalHeader().setDefaultSectionSize(24)
        self._table.setFont(mono_font(12))
        self._table.setWordWrap(False)
        header = self._table.horizontalHeader()
        for col in range(len(_SHOWN)):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self._table, 1)
        self._update_count()

    def append(self, entry: LogEntry) -> None:
        self._entries.append(entry)
        if len(self._entries) > MAX_ROWS:
            self._entries.pop(0)
            self._table.removeRow(0)
        r = self._table.rowCount()
        self._table.insertRow(r)
        cells = logfile.row(entry)
        values = (cells[0][11:], cells[1], cells[2], cells[3], cells[4],
                  cells[5] + (f"  ({cells[7]})" if cells[7] else ""), cells[6])
        for col, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setToolTip(value if col != 5 else "\n".join((value, *entry.details)))
            if col == 6:
                item.setForeground(QColor(TOKENS[_COLOURS[entry.result]]))
            self._table.setItem(r, col, item)
        self._table.scrollToBottom()
        self._update_count()

    def clear(self) -> None:
        self._entries.clear()
        self._table.setRowCount(0)
        self._update_count()

    @property
    def entries(self) -> list[LogEntry]:
        return list(self._entries)

    def _update_count(self) -> None:
        self._count.setText(f"{len(self._entries)} frame(s)")

    def _export(self) -> None:
        if not self._entries:
            self._count.setText("Nothing to export yet.")
            return
        # An export is a short Rootline session of its own [A3-006]: {dataRoot}\BLE-ATE\...
        entries = list(self._entries)
        rows = len(entries)
        try:
            path = rootline.export_into_session(
                self, rootline.device_label(name=self.device_text()), "command_log", ".csv",
                lambda p: logfile.export_csv(entries, p), {"rows": rows})
        except OSError as exc:
            self._count.setText(f"Export failed: {exc}")
            return
        if path is None:
            self._count.setText("Not exported: no Rootline data folder.")
            return
        self._count.setText(f"{rows} row(s) saved to {path}")
        self._count.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
