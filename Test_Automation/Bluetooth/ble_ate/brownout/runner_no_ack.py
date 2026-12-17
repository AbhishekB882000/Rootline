"""Firmware Brownout No Ack: Firmware Brownout with each image sent by BLE OTA mode 0
(BleController.start_update_no_ack; New_No_Ack/App_Team_BLE_OTA_Spec.md).

The sequence, verification, retries and report are BrownoutRunner's; only the transfer and
the recognition of a refused image differ.
"""
from __future__ import annotations

from PySide6.QtCore import Slot

from ..ota import session_no_ack
from ..ota.trace import FAIL, PacketEvent
from .model import BrownoutState
from .runner import BrownoutRunner


class NoAckBrownoutRunner(BrownoutRunner):
    automation_name = "Firmware Brownout No Ack"
    trace_prefix = "Firmware_Brownout_No_Ack_Trace"
    pacing_note = ("BLE OTA mode 0: packet number + CRC-16 per packet, NACKs resent from the NACKed "
                   "packet (go-back-N), no gap between packets.")

    def _start_transfer(self, data: bytes) -> None:
        # BrownoutRunner pads the image to a multiple of 4 for the ACK update. Mode 0 sends the
        # file as it is: the charger pads it only to compute the CRC-32 (App spec section 4.2).
        self._controller.start_update_no_ack(self._current_step.image.data)

    @Slot(object)
    def _on_packet(self, event: PacketEvent) -> None:
        super()._on_packet(event)
        # EE EE in reply to 03 25 25: the whole file arrived and the charger refused it. Like a CRC
        # rejection in Firmware Brownout, that is a FAIL, not retried.
        if (self._state is BrownoutState.SENDING_FIRMWARE and event.kind == FAIL
                and event.step == session_no_ack.VERIFY and session_no_ack.CAUSES["REJECTED"] in event.note):
            self._crc_rejected = True
