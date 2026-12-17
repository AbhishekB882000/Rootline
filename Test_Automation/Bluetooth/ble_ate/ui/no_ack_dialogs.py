"""Software No Ack and Firmware Brownout No Ack windows: BLE OTA mode 0.

Mode 0 (New_No_Ack/App_Team_BLE_OTA_Spec.md, firmware SD 35.32.10.2 / NAND 35.39.5.2 and later):
every data packet carries a packet number and a CRC-16, the charger NACKs a lost or damaged one
and the app resends from there. The windows are Software Update and Firmware Brownout with the
transfer swapped (BleController.start_update_no_ack) and no gap setting (gap_card(no_ack=True)).
"""
from __future__ import annotations

from PySide6.QtWidgets import QWidget

from .. import config
from ..ota import protocol_no_ack
from .brownout_dialog import BrownoutDialog
from .update_dialog import UpdateDialog

# Measured by the firmware team with a 711,904-byte image (App spec section 2): 51 s at a 15 ms
# connection interval, 188 s at Windows' default 60 ms. The estimate takes the slower one, as
# Windows does not always grant the faster interval.
_MODE0_KB_PER_S = round(711_904 / 188 / 1024, 1)


class NoAckUpdateDialog(UpdateDialog):
    NO_ACK = True
    # App spec 1 / 6.6-6.7: about 50 s to install; a stopped transfer is aborted after 10 s.
    INSTALL_NOTE = (f"the charger replies 24 24 24, reboots and installs it "
                    f"(about {protocol_no_ack.INSTALL_TIME_S:g} s)")
    CANCEL_NOTE = (f"The charger aborts after {protocol_no_ack.CHARGER_SILENCE_ABORT_S:g} s without data, "
                   "discards the partial file and keeps its current firmware.")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{config.APP_NAME} — Software No Ack (mode 0)")


class NoAckBrownoutDialog(BrownoutDialog):
    TITLE = "Firmware Brownout No Ack"
    SETTINGS_KEY = "brownout_no_ack"
    DEFAULTS_FILE = config.BROWNOUT_NO_ACK_DEFAULTS_FILE
    NO_ACK = True

    def _estimated_kb_per_s(self) -> float:
        return _MODE0_KB_PER_S
