"""Combined Software Update window: several software files, each sent with the mechanism it supports.

The Firmware Brownout window with, per file, a name and a "Supports ACK" checkbox:

* checked   -> ACK mechanism, BLE OTA mode 1 (as Software Update)
* unchecked -> No-ACK mechanism, BLE OTA mode 0 (as Software No Ack)

The runner (brownout/runner_combined.py) picks the mechanism for each file; the files are sent in
the order listed, each verified by its Software Version before the next. Settings are kept in
config.json (tools.BLE-ATE.combined_update).
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QCheckBox, QLineEdit, QSpinBox, QVBoxLayout, QWidget

from ..brownout.model import FirmwareStep, mechanism_label
from ..ota import no_ack
from ..brownout.runner_combined import CombinedUpdateRunner
from .brownout_dialog import BrownoutDialog, FirmwareRow
from .widgets import Card, gap_card

NO_ACK_PACKET_S = 0.078  # one mode 0 packet (502 bytes, write with response), measured 2026-12-17


def no_ack_kb_per_s(gap_ms: int) -> float:
    """Mode 0 rate estimate: ~6.3 KB/s on this PC at 0 ms; each ms of gap adds to every packet."""
    return round(no_ack.MAX_PAYLOAD / (NO_ACK_PACKET_S + gap_ms / 1000) / 1024, 1)


class CombinedFirmwareRow(FirmwareRow):
    """A firmware row plus the software's name and whether it supports the ACK mechanism."""

    def __init__(self, browse_dir: Path, parent: QWidget | None = None) -> None:
        super().__init__(browse_dir, parent)
        layout = self.layout()
        name_caption = self._caption("Software name")
        self._name = QLineEdit()
        self._name.setPlaceholderText("e.g. Main firmware")
        self._name.textChanged.connect(self.changed)
        self._ack = QCheckBox()
        self._ack.setChecked(True)
        self._ack.setToolTip("Checked: the software supports the ACK mechanism (BLE OTA mode 1, a 00 CC per "
                             "block).\nUnchecked: No-ACK mechanism (BLE OTA mode 0: packet number + CRC-16, "
                             "NACK and resend).")
        self._ack.toggled.connect(self._show_mechanism)
        self._ack.toggled.connect(self.changed)
        # Under the title: name first, then the file, version and mechanism.
        layout.insertWidget(1, name_caption)
        layout.insertWidget(2, self._name)
        layout.addWidget(self._ack)
        self._show_mechanism()

    def _show_mechanism(self) -> None:
        self._ack.setText(f"Supports ACK  ·  {mechanism_label(self._ack.isChecked())}")

    @property
    def ack(self) -> bool:
        return self._ack.isChecked()

    @property
    def name(self) -> str:
        return self._name.text().strip()

    def set_number(self, number: int, removable: bool) -> None:
        super().set_number(number, removable)
        self._title.setText(f"SOFTWARE {number}")

    def set_locked(self, locked: bool) -> None:
        super().set_locked(locked)
        self._name.setEnabled(not locked)
        self._ack.setEnabled(not locked)

    def load_settings(self, saved: dict, path: str) -> None:
        self._name.setText(str(saved.get("name", "")))
        self._ack.setChecked(bool(saved.get("ack", True)))
        super().load_settings(saved, path)

    def to_settings(self) -> dict:
        return {**super().to_settings(), "name": self.name, "ack": self.ack}

    def step(self) -> FirmwareStep | None:
        if self.image is None:
            return None
        return FirmwareStep(self.image, self.expected_version, ack=self.ack, name=self.name)


class CombinedUpdateDialog(BrownoutDialog):
    TITLE = "Combined Software Update"
    SETTINGS_KEY = "combined_update"
    ROW_CLASS = CombinedFirmwareRow
    SEQUENCE_SUBTITLE = ("Sent in this order. Tick “Supports ACK” for software that supports the ACK mechanism "
                         "(mode 1); leave it clear for No-ACK (mode 0). Each must report its expected version "
                         "before the next one is sent.")
    CYCLES_TITLE = "Cycle count"
    _no_ack_gap: QSpinBox | None = None  # made in _build_extra_settings

    def __init__(self, runner: CombinedUpdateRunner, parent: QWidget | None = None) -> None:
        super().__init__(runner, parent)

    def _gap_card(self) -> tuple[Card, QSpinBox]:
        return gap_card(title="Gap between data packets — ACK software",
                        subtitle="Minimum time from one data block to the next for ACK (mode 1) files; each "
                                 "block still waits for its 00 CC.")

    def _build_extra_settings(self, body: QVBoxLayout) -> None:
        card, self._no_ack_gap = gap_card(
            default_ms=0, title="Gap between data packets — No-ACK software",
            subtitle="Extra wait after each data packet for No-ACK (mode 0) files. 0 ms: the next packet goes "
                     "as soon as the previous write is confirmed; lost packets are NACKed and resent.",
            tooltip="0 ms is fastest. Keep it well under 10 s: the charger aborts after 10 s without data.")
        self._no_ack_gap.valueChanged.connect(self._on_rows_changed)
        body.addWidget(card)

    def _load_extra(self, data: dict) -> None:
        if self._no_ack_gap is not None:
            self._no_ack_gap.setValue(int(data.get("no_ack_gap_ms", 0)))

    def _save_extra(self, data: dict) -> None:
        if self._no_ack_gap is not None:
            data["no_ack_gap_ms"] = self._no_ack_gap.value()

    def _session_extra(self) -> dict:
        return {"noAckGapMs": self._no_ack_gap.value() if self._no_ack_gap else 0}

    def _configure_runner(self) -> None:
        super()._configure_runner()
        if self._no_ack_gap is not None:
            self._runner.no_ack_gap_ms = self._no_ack_gap.value()

    def _refresh_controls(self) -> None:
        super()._refresh_controls()
        if self._no_ack_gap is not None:
            self._no_ack_gap.setEnabled(not self._runner.running)

    def _transfer_seconds(self) -> float:
        seconds = 0.0
        for row in self._rows:
            if row.image is not None:
                rate = (self._estimated_kb_per_s() if getattr(row, "ack", True) else
                        no_ack_kb_per_s(self._no_ack_gap.value() if self._no_ack_gap else 0))
                seconds += row.image.size / (rate * 1024)
        return seconds

    def _rate_text(self) -> str:
        acks = sum(bool(getattr(row, "ack", True)) for row in self._rows)
        no_ack_gap = self._no_ack_gap.value() if self._no_ack_gap else 0
        return (f"{acks} ACK · {len(self._rows) - acks} No-ACK · ACK gap {self._gap.value()} ms · "
                f"No-ACK gap {no_ack_gap} ms")
