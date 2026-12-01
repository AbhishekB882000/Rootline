"""Current derating (TRACK_DERATE): the latest DERATE / RECOVERY event and the recent event history."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QAbstractItemView, QGridLayout, QHeaderView, QTreeWidget, QTreeWidgetItem, QWidget

from .. import params
from ..decode.blocks import Block
from ..telemetry import Telemetry
from .format import age_text
from .theme import TOKENS
from .widgets import Card, ToneLabel, field_label, muted_label

# Event names as the firmware prints them. DERATE lowers the allowed current, RECOVERY raises it.
EVENT_TONES = {"DERATE": "warning", "RECOVERY": "success"}
TABLE_ROWS = 50


def step_text(block: Block) -> str:
    """``DERATE 30 → 29 A``"""
    f = block.fields
    unit = f" {f['step_unit'].raw}" if "step_unit" in f else ""
    return f"{f['event'].raw} {f['from'].raw} → {f['to'].raw}{unit}"


def value_text(block: Block, key: str, unit: str) -> str:
    f = block.fields.get(key)
    if f is None:
        return "—"
    return f"{f.raw} {unit}".rstrip()


class DeratingCard(Card):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Current Derating", "TRACK_DERATE events: DERATE lowers, RECOVERY raises the current", parent)
        self._latest = ToneLabel("Chip", "No derate events", "neutral")
        self.header.addWidget(self._latest)

        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(4)
        self._values: dict[str, tuple[str, QWidget]] = {}
        for index, (label, key, unit) in enumerate(params.DERATE_COLUMNS):
            row, col = divmod(index, 4)
            grid.addWidget(field_label(label, "FieldKey"), row * 2, col)
            value = field_label("—", "FieldValue")
            grid.addWidget(value, row * 2 + 1, col)
            self._values[key] = (unit, value)
        self.body.addLayout(grid)
        self._summary = muted_label("Waiting for the first DERATE / RECOVERY line.")
        self.body.addWidget(self._summary)

        self._table = QTreeWidget()
        headers = ["Received", "Event", *[label for label, _key, _unit in params.DERATE_COLUMNS]]
        self._table.setColumnCount(len(headers))
        self._table.setHeaderLabels(headers)
        self._table.setRootIsDecorated(False)
        self._table.setAlternatingRowColors(True)
        self._table.setUniformRowHeights(True)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._table.header().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self._table.setMinimumHeight(160)
        self.body.addWidget(self._table, 1)
        self._shown_total = -1

    def refresh(self, telemetry: Telemetry, now: datetime) -> None:
        events = telemetry.events
        if not events:
            if self._shown_total != 0:
                self._latest.set_tone("No derate events", "neutral")
                for _unit, label in self._values.values():
                    label.setText("—")
                self._summary.setText("Waiting for the first DERATE / RECOVERY line.")
                self._table.clear()
                self._shown_total = 0
            return
        latest = events[-1]
        event = latest.fields["event"].raw
        self._latest.set_tone(step_text(latest), EVENT_TONES.get(event, "info"))
        for key, (unit, label) in self._values.items():
            label.setText(value_text(latest, key, unit))
        counts = {name: sum(1 for e in events if e.fields["event"].raw == name) for name in EVENT_TONES}
        self._summary.setText(f"Last event {age_text((now - latest.received).total_seconds())} · "
                              f"{counts['DERATE']} derate, {counts['RECOVERY']} recovery "
                              f"(last {len(events)} of {telemetry.event_total})")
        if telemetry.event_total != self._shown_total:
            self._shown_total = telemetry.event_total
            self._fill_table(list(events)[-TABLE_ROWS:])

    def apply_theme(self) -> None:
        for index in range(self._table.topLevelItemCount()):
            row = self._table.topLevelItem(index)
            tone = EVENT_TONES.get(row.text(1).split(" ", 1)[0])
            if tone:
                row.setForeground(1, QBrush(QColor(TOKENS[tone])))

    def _fill_table(self, events: list[Block]) -> None:
        self._table.clear()
        for block in reversed(events):  # newest first
            row = QTreeWidgetItem([block.received.strftime("%H:%M:%S.%f")[:-3], step_text(block),
                                   *[value_text(block, key, unit) for _label, key, unit in params.DERATE_COLUMNS]])
            tone = EVENT_TONES.get(block.fields["event"].raw)
            if tone:
                row.setForeground(1, QBrush(QColor(TOKENS[tone])))
            self._table.addTopLevelItem(row)
