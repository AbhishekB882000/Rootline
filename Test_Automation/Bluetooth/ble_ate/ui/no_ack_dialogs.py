"""Software No Ack and Firmware Brownout No Ack windows.

For firmware that no longer sends 00 CC after data packets (BLE_OTA_NoAck_Change.md). They are
kept apart from Software Update and Firmware Brownout, which older firmware still needs.
"""
from __future__ import annotations

from PySide6.QtWidgets import QWidget

from .. import config
from .brownout_dialog import BrownoutDialog
from .update_dialog import UpdateDialog


class NoAckUpdateDialog(UpdateDialog):
    NO_ACK = True

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{config.APP_NAME} — Software No Ack")


class NoAckBrownoutDialog(BrownoutDialog):
    TITLE = "Firmware Brownout No Ack"
    SETTINGS_KEY = "brownout_no_ack"
    DEFAULTS_FILE = config.BROWNOUT_NO_ACK_DEFAULTS_FILE
    NO_ACK = True

    def _estimated_kb_per_s(self) -> float:
        return round(self._gap_kb_per_s(), 1)  # no ACKs to wait for: the gap alone sets the rate
