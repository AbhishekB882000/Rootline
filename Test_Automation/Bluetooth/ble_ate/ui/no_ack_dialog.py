"""Software No Ack window: the Software Update window with the transfer swapped for BLE OTA mode 0
(ota/no_ack.py, ported from the reference script) and a gap that defaults to 0 ms."""
from __future__ import annotations

from PySide6.QtWidgets import QWidget

from .. import config
from ..ota import no_ack
from .update_dialog import UpdateDialog
from .widgets import gap_card


class NoAckUpdateDialog(UpdateDialog):
    UNITS_KEY = "software_no_ack_units"
    INSTALL_NOTE = (f"the charger replies 24 24 24, reboots and installs it "
                    f"(about {no_ack.INSTALL_TIME_S:g} s)")
    CANCEL_NOTE = ("The charger aborts after 10 s without data, discards the partial file and keeps its "
                   "current firmware.")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{config.APP_NAME} — Software No Ack (mode 0)")

    def _gap_card(self):
        return gap_card(
            default_ms=0,
            subtitle=("Extra wait after each data packet (the script's --pace-ms). 0 ms: the next packet "
                      "goes as soon as the previous write is confirmed; lost packets are NACKed and resent."),
            tooltip="0 ms is fastest. Keep it well under 10 s: the charger aborts after 10 s without data.")
