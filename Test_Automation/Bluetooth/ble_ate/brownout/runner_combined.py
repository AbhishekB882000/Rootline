"""Combined Software Update: the Firmware Brownout sequence with the update mechanism chosen per file.

Each FirmwareStep says whether its firmware supports the ACK mechanism (``step.ack``):

* ACK    -> BLE OTA mode 1 (Software Update): every block waits for its 00 CC, image padded to 4 bytes.
* No-ACK -> BLE OTA mode 0 (Software No Ack, ota/no_ack.py): packet number + CRC-16, NACK and resend,
            image sent unpadded.

Everything else (reboot, reconnect, Software Version check, retries, cycles, trace, PDF report,
Rootline session) is the brownout's. The sequence always runs in the order given: a combined update
is an ordered upgrade path, so it is never rotated to the charger's current version.
"""
from __future__ import annotations

from .. import config
from .model import EventType, FirmwareStep, versions_match
from .runner import BrownoutRunner

AUTOMATION_NAME = "Combined Software Update"


class CombinedUpdateRunner(BrownoutRunner):
    automation_name = AUTOMATION_NAME
    trace_prefix = "Combined_Software_Update_Trace"
    pacing_note = ("Gap after each data packet: ACK files {gap} ms (each block still waits for its 00 CC), "
                   "No-ACK files {no_ack_gap} ms.")
    gap_ms = config.OTA_PACKET_GAP_MS
    no_ack_gap_ms = 0
    rotate = False

    def _pacing_values(self) -> dict[str, int]:
        return {"gap": self.gap_ms, "no_ack_gap": self.no_ack_gap_ms}

    def _begin_sequence(self) -> None:
        if self._initial_version and self._steps and versions_match(self._steps[0].expected_version,
                                                                     self._initial_version):
            self._log(EventType.WARNING,
                      f"The charger already runs {self._initial_version}, the expected version of FW 1: "
                      "its verification passes even if the update is not installed.")
        super()._begin_sequence()

    def _start_transfer(self, step: FirmwareStep) -> None:
        if step.ack:
            super()._start_transfer(step)
        else:
            self._controller.start_update_no_ack(step.image.data, gap_s=self.no_ack_gap_ms / 1000)
