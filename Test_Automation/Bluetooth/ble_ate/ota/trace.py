"""Packet-level trace of a firmware update (pure): what was sent/received where, and why it failed.

Every TX / RX of the update is a PacketEvent tagged with the step (ARM, INIT, DATA…),
the data packet number, the image offset ("address") it carries and the attempt.
RETRY and FAIL events carry a plain-language reason, so the operator can see in real
time where a transfer struggles and why.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime

TX = "TX"
RX = "RX"
RETRY = "RETRY"
FAIL = "FAIL"
INFO = "INFO"

PREVIEW_BYTES = 12  # bytes shown when the full packet is not requested


@dataclass(frozen=True)
class PacketEvent:
    kind: str  # TX | RX | RETRY | FAIL | INFO
    step: str  # ARM, INIT, FILE INFO, SYNC, START, DATA, VERIFY…
    data: bytes = b""
    packet: int | None = None  # 1-based data packet number
    total: int | None = None  # number of data packets in the image
    offset: int | None = None  # image offset of the packet's first data byte
    attempt: int = 1
    note: str = ""
    timestamp: float = field(default_factory=time.time)

    @property
    def location(self) -> str:
        """``DATA #42/2950 @0x0028A8 try 2`` or ``INIT``."""
        text = self.step
        if self.packet is not None:
            text += f" #{self.packet}" + (f"/{self.total}" if self.total else "")
        if self.offset is not None:
            text += f" @0x{self.offset:06X}"
        if self.attempt > 1:
            text += f" try {self.attempt}"
        return text

    @property
    def is_problem(self) -> bool:
        return self.kind in (RETRY, FAIL)


def hex_bytes(data: bytes, full: bool = True) -> str:
    if full or len(data) <= PREVIEW_BYTES:
        return data.hex(" ").upper()
    return f"{data[:PREVIEW_BYTES].hex(' ').upper()} …"


def format_event(event: PacketEvent, *, full: bool = True, clock: bool = True) -> str:
    """One trace line, e.g. ``15:25:29.412  TX     DATA #42/2950 @0x0028A8   FB 3C 24 … (251 B)``."""
    stamp = datetime.fromtimestamp(event.timestamp).strftime("%H:%M:%S.%f")[:-3] + "  " if clock else ""
    if event.kind in (TX, RX):
        body = f"{hex_bytes(event.data, full)}  ({len(event.data)} B)"
    else:
        body = event.note
    return f"{stamp}{event.kind:<6} {event.location:<34} {body}"


# Plain-language causes, shown with RETRY / FAIL events.
NO_ACK = ("the packet or its ACK was lost over the air (weak or noisy BLE link), or the charger "
          "is busy writing flash")
DUPLICATE_RISK = ("mode 1 has no packet numbers: if only the ACK was lost, a resent block would be "
                  "stored twice and the charger would reject the image with EE EE")
CAUSES = {
    "EEEE_DATA": "the charger received more bytes than declared, or could not store the data",
    "EEEE_VERIFY": "the CRC of the stored image does not match - data was duplicated or corrupted "
                   "on the way, or the file is wrong",
    "EEAA": "the charger stored no data for too long and aborted (10 s; 60 s on firmware before "
            "35.32.10.1)",
    "OUT_OF_SEQUENCE": "the charger answered out of sequence (a late reply to an earlier packet, or "
                       "it is not in update mode)",
    "LINK_LOST": "the BLE link dropped before VERIFY - out of range, interference, or the charger "
                 "reset / lost power",
    "NO_ARM": "the charger did not enter update mode - check it is idle (not charging) and that its "
              "firmware supports BLE update",
    "MODE_LOCKED": "the charger still has an update armed in mode 0 from an earlier attempt; it clears "
                   "after a 10 s data abort or its 60 s watchdog",
    "NO_REPLY": "the control packet or its reply was lost, or the charger is not in update mode",
    "DATA_STUCK": "the data ACKs kept going missing - the BLE link is too weak or the charger stopped "
                  "responding",
    "NO_ACK_STOP": f"{NO_ACK}; the update is not restarted (restarts are off), and the packet is never "
                   "resent, because a resent block is stored twice if only its ACK was lost",
    "CANCELLED": "stopped by the operator",
    "WRITE_FAILED": "Windows could not write to the charger (BLE stack error or the link is going down)",
}
