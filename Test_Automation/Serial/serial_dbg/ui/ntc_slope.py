"""NTC slope (NTC_SLOPE): the latest values, each with what it tells you."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QLabel, QWidget

from .. import params
from ..telemetry import Telemetry
from .format import age_text
from .widgets import Card, field_label, muted_label


class NtcSlopeCard(Card):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("NTC Slope", "NTC_SLOPE block, shown as sent", parent)
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(2, 1)
        self._values: list[tuple[params.Param, QLabel]] = []
        for row, (param, meaning) in enumerate(params.SLOPE_FIELDS):
            align = Qt.AlignmentFlag.AlignTop
            grid.addWidget(field_label(param.label, "FieldKey"), row, 0, align)
            value = field_label("—", "FieldValue")
            grid.addWidget(value, row, 1, align)
            text = muted_label(meaning)
            text.setWordWrap(True)
            grid.addWidget(text, row, 2, align)
            self._values.append((param, value))
        self.body.addLayout(grid)
        note = muted_label("For any other TAU_N, multiply it by the clamped slope; no reflash is needed.")
        note.setWordWrap(True)
        self.body.addWidget(note)
        self._updated = muted_label("Waiting for the first NTC_SLOPE line.")
        self.body.addWidget(self._updated)
        self.body.addStretch(1)

    def refresh(self, telemetry: Telemetry, now: datetime) -> None:
        block = telemetry.blocks.get(params.SLOPE)
        for param, label in self._values:
            f = telemetry.field(param.primary.block, param.primary.key)
            label.setText(f"{f.raw} {param.unit}".rstrip() if f else "—")
        if block is None:
            self._updated.setText("Waiting for the first NTC_SLOPE line.")
        else:
            self._updated.setText(f"Updated {age_text((now - block.received).total_seconds())}")
