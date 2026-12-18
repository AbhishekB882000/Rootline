"""Firmware Brownout No Ack window: the Firmware Brownout window for BLE OTA mode 0 (no ack).

Same sequence, cycles, log, trace and report; the gap defaults to 0 ms and the time estimate uses the
mode 0 rate. Settings are kept in config.json (tools.BLE-ATE.brownout_no_ack).
"""
from __future__ import annotations

from PySide6.QtWidgets import QSpinBox

from .brownout_dialog import BrownoutDialog
from .combined_dialog import no_ack_kb_per_s
from .widgets import Card, gap_card


class NoAckBrownoutDialog(BrownoutDialog):
    TITLE = "Firmware Brownout No Ack"
    SETTINGS_KEY = "brownout_no_ack"
    SEQUENCE_SUBTITLE = ("Sent with BLE OTA mode 0 (no ack) in this order every cycle; each must report its "
                         "expected version before the next one is sent.")
    GAP_DEFAULT_MS = 0

    def _gap_card(self) -> tuple[Card, QSpinBox]:
        return gap_card(
            default_ms=0,
            subtitle=("Extra wait after each data packet. 0 ms: the next packet goes as soon as the previous "
                      "write is confirmed; lost packets are NACKed and resent."),
            tooltip="0 ms is fastest. Keep it well under 10 s: the charger aborts after 10 s without data.")

    def _estimated_kb_per_s(self) -> float:
        return no_ack_kb_per_s(self._gap.value())
