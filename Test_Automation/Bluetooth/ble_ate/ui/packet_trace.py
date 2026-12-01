"""Live packet trace of a firmware update: TX / RX per packet with its image address,
plus retries and failures with their cause.

Keeps the last ``OTA_TRACE_VIEW_LINES`` events, so the filters can redraw the view.
"""
from __future__ import annotations

from collections import deque
from html import escape

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QPlainTextEdit, QVBoxLayout, QWidget

from .. import config
from ..ota import trace
from ..ota.trace import PacketEvent
from .theme import TOKENS
from .widgets import make_button, muted_label

KIND_COLOURS = {
    trace.TX: TOKENS["info"],
    trace.RX: TOKENS["success"],
    trace.RETRY: TOKENS["warning"],
    trace.FAIL: TOKENS["danger"],
    trace.INFO: TOKENS["muted"],
}


class PacketTraceView(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._events: deque[PacketEvent] = deque(maxlen=config.OTA_TRACE_VIEW_LINES)
        self._counts = {trace.TX: 0, trace.RX: 0, trace.RETRY: 0, trace.FAIL: 0}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        bar = QHBoxLayout()
        self._summary = muted_label()
        self._full = QCheckBox("Full packet bytes")
        self._full.setToolTip("Show every byte of each packet (the log file always has them)")
        self._problems = QCheckBox("Retries and failures only")
        self._follow = QCheckBox("Auto-scroll")
        self._follow.setChecked(True)
        for box in (self._full, self._problems):
            box.toggled.connect(self._redraw)
        clear = make_button("Clear", "ghost", "Clear the trace view")
        clear.clicked.connect(self.clear)
        bar.addWidget(self._summary, 1)
        bar.addWidget(self._problems)
        bar.addWidget(self._full)
        bar.addWidget(self._follow)
        bar.addWidget(clear)
        layout.addLayout(bar)

        self._text = QPlainTextEdit()
        self._text.setObjectName("Log")
        self._text.setReadOnly(True)
        self._text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._text.setMaximumBlockCount(config.OTA_TRACE_VIEW_LINES)
        layout.addWidget(self._text, 1)
        self._update_summary()

    @Slot(object)
    def add_event(self, event: PacketEvent) -> None:
        self._events.append(event)
        if event.kind in self._counts:
            self._counts[event.kind] += 1
        self._update_summary()
        if self._visible(event):
            self._text.appendHtml(self._html(event))
            if self._follow.isChecked():
                bar = self._text.verticalScrollBar()
                bar.setValue(bar.maximum())

    def add_marker(self, text: str) -> None:
        """A separator line, e.g. the start of a new transfer."""
        self._text.appendHtml(f'<span style="color:{TOKENS["accent_strong"]}; font-weight:700">'
                              f"──── {escape(text)} ────</span>")

    @Slot()
    def clear(self) -> None:
        self._events.clear()
        self._counts = dict.fromkeys(self._counts, 0)
        self._text.clear()
        self._update_summary()

    def _visible(self, event: PacketEvent) -> bool:
        return not self._problems.isChecked() or event.is_problem

    def _html(self, event: PacketEvent) -> str:
        line = escape(trace.format_event(event, full=self._full.isChecked()))
        weight = "700" if event.is_problem else "400"
        return (f'<span style="color:{KIND_COLOURS.get(event.kind, TOKENS["text"])}; '
                f'font-weight:{weight}; white-space:pre">{line}</span>')

    @Slot()
    def _redraw(self) -> None:
        self._text.clear()
        self._text.appendHtml("<br>".join(self._html(e) for e in self._events if self._visible(e)))
        bar = self._text.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _update_summary(self) -> None:
        c = self._counts
        self._summary.setText(f"TX {c[trace.TX]:,}  ·  RX {c[trace.RX]:,}  ·  "
                              f"retries {c[trace.RETRY]}  ·  failures {c[trace.FAIL]}")
