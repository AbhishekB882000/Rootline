"""Firmware Brownout No Ack: the Firmware Brownout with every file sent by BLE OTA mode 0.

Mode 0 (Software No Ack, ota/no_ack.py): packet number + CRC-16, NACK and resend; the file is sent as
it is (no FF padding). Everything else (rotation to the charger's current version, reboot, reconnect,
Software Version check, retries, cycles, trace, PDF report, Rootline session) is the brownout's.
An EE EE refusal of the whole file is a FAIL at once, never retried (as a mode 1 CRC rejection).
"""
from __future__ import annotations

from .model import FirmwareStep
from .runner import BrownoutRunner

AUTOMATION_NAME = "Firmware Brownout No Ack"


class NoAckBrownoutRunner(BrownoutRunner):
    automation_name = AUTOMATION_NAME
    trace_prefix = "Firmware_Brownout_No_Ack_Trace"
    pacing_note = ("BLE OTA mode 0 (no ack): extra wait after each data packet {gap} ms; lost packets are "
                   "NACKed and resent.")
    gap_ms = 0

    def _start_transfer(self, step: FirmwareStep) -> None:
        self._controller.start_update_no_ack(step.image.data, gap_s=self.gap_ms / 1000)
