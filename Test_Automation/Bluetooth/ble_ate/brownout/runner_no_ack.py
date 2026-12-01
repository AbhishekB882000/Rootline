"""Firmware Brownout for firmware that doesn't acknowledge data packets (BLE_OTA_NoAck_Change.md).

The sequence, verification, retries and report are BrownoutRunner's; only the transfer differs.
"""
from __future__ import annotations

from .runner import BrownoutRunner


class NoAckBrownoutRunner(BrownoutRunner):
    automation_name = "Firmware Brownout No Ack"
    trace_prefix = "Firmware_Brownout_No_Ack_Trace"
    pacing_note = "Data packets are not acknowledged; gap between packets: {gap} ms."

    def _start_transfer(self, data: bytes) -> None:
        self._controller.start_update(data, gap_s=self.gap_ms / 1000, no_ack=True)
