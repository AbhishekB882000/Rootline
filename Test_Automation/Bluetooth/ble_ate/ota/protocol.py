"""Charger BLE firmware update protocol (pure): packets and the reply stream.

Source: BLE_OTA_Protocol.md (from the charger firmware developer). Summary:

- App packets start ``[LEN][CHK][CMD]``. While an update is armed the charger only
  accepts packets whose first byte is ``03``, ``0B``, ``FB``, ``CC`` or ``07``; any
  other packet is dropped silently (§2).
- Control packets ``03 20 20`` (INIT), ``03 23 23`` (SYNC), ``03 25 25`` (VERIFY)
  must have byte 1 == byte 2. Byte 1 of other packets is not read by the firmware; data
  packets carry ``00`` there (``FB 00 24`` / ``07 00 24``, App spec §7, guide §5.4).
- Data goes as 248-byte blocks (``FB CHK 24`` + 248), then the remainder as 4-byte
  pieces (``07 CHK 24`` + 4), so the image size must be a multiple of 4 (§5).
- Replies are exact byte strings (§3): ``00 CC`` ACK, ``00 CC 03 40 40`` SYNC,
  an echo of ARM; ``EE EE`` / ``EE AA`` are failures. START is sent in the new documents'
  5-byte form ``CC 00 00 00 00`` and gets no reply (App spec §3.2 / §6.3; BLE_OTA_Protocol.md
  had ``CC 00 00 00 00 00 00 00`` -> ``00 00 00 00 00``).
  Some firmware sends them as hex text instead (``"00CC"``, 4 bytes), so both are accepted.
- The image CRC is standard CRC-32 (zlib), sent big-endian in FILE INFO (§4, §6).

Firmware 35.32.10.1 and later has two update modes (New_No_Ack/App_Team_BLE_OTA_Spec.md §3.1, §7;
BLE_OTA_MODE.pdf). The flow above is mode 1 ("old, acked", unchanged by that firmware); mode 0 is
the default, so this update selects mode 1 with ``10 AC E7 01 00 00 00 01`` before ARM (reply
byte 7 = the mode in force).
"""
from __future__ import annotations

import zlib

# 8-byte settings frame 10 AC <cmd> <sub> <b4..b7> (App spec §3.1): E7 01 sets the update mode.
SETTINGS_HEADER = bytes([0x10, 0xAC])
MODE_CMD = 0xE7
SUB_SET = 0x01
MODE_1 = 0x01
MODE_1_FRAME = SETTINGS_HEADER + bytes([MODE_CMD, SUB_SET]) + MODE_1.to_bytes(4, "big")  # 10 AC E7 01 00 00 00 01
MODE_REPLY_PREFIX = SETTINGS_HEADER + bytes([MODE_CMD, SUB_SET])  # 10 AC E7 01 .. .. .. MM
MODE_REPLY_LEN = 8
MODE_REPLY_TIMEOUT_S = 3.0  # guide §5.2 set_mode
# Reply byte 7 is not 01: the charger still has an update armed (in the other mode). Wait 12 s and
# try again, for at most 72 s: the charger clears an armed update after a 10 s data abort or its
# 60 s watchdog (App spec §6.2 / §6.7).
MODE_RETRY_S = 12.0
MODE_LOCK_MAX_S = 60.0 + MODE_RETRY_S
# Mode 1 data: no 00 CC within 2 s -> restart the whole update from 03 20 20; never resend the
# frame (if only the 00 CC was lost, a resend stores the data twice) (App spec §7, guide §5.4).
DATA_ACK_TIMEOUT_S = 2.0

ARM_FRAME = bytes.fromhex("10AC410100000000")  # A1; the charger echoes it
INIT = bytes.fromhex("032020")  # A2: delete any old image, reset counters
SYNC = bytes.fromhex("032323")  # A4
# A5: enter the data phase. No reply; wait 200 ms before the next packet
# (App spec §6.3). A reply from older firmware arrives within that wait and is discarded.
START = bytes.fromhex("CC00000000")
START_DELAY_S = 0.2
VERIFY = bytes.fromhex("032525")  # A10: CRC check, then reboot; the last packet sent

ACK = bytes.fromhex("00CC")
SYNC_OK = bytes.fromhex("00CC034040")
# Reply to VERIFY on a CRC match (new firmware sends it 0.5 s before the reset, App spec §3.4;
# older firmware resets before it goes out, BLE_OTA_Protocol.md §8). Either way: success.
PASS = bytes.fromhex("242424")

FAILURES = {
    bytes.fromhex("EEEE"): "the charger rejected the image (CRC mismatch, or more bytes than declared)",
    bytes.fromhex("EEAA"): "the charger timed out waiting for data",
}

DATA_CMD = 0x24
BLOCK_SIZE = 248  # FB = 248 + 3
TAIL_SIZE = 4  # 07 = 4 + 3
# Largest single write the update needs: one full data block.
MAX_PACKET = BLOCK_SIZE + 3


class ChargerError(Exception):
    """The charger reported a failure (EE EE / EE AA)."""


class ProtocolError(Exception):
    """The charger sent something other than the expected reply."""


def crc32(image: bytes) -> int:
    return zlib.crc32(image) & 0xFFFFFFFF


def file_info_packet(size: int, crc: int) -> bytes:
    """A3: ``0B 00 21 00 00 00 00 <size BE> 00 <CRC-32 BE>`` (16 bytes), the mode 1 / mode 0
    frame of the new documents (App spec §3.2).

    LEN stays ``0B`` although the packet is 16 bytes: the dispatch filter and the handler
    match ``0B`` and the firmware reads size at 7..10 and CRC at 12..15; the other bytes are
    not read (BLE_OTA_Protocol.md §4 had ``0B DB 21 00 00 28 00`` from the phone app).
    """
    return (bytes([0x0B, 0x00, 0x21, 0, 0, 0, 0]) + size.to_bytes(4, "big") + b"\x00"
            + crc.to_bytes(4, "big"))


def data_packet(chunk: bytes) -> bytes:
    """A6 / A7: ``LEN 00 24`` + data, LEN = data + 3 (``FB`` or ``07``). Byte 1 is ``00`` as in the
    mode 1 specification (BLE_OTA_Protocol.md had a checksum the firmware never reads)."""
    if len(chunk) not in (BLOCK_SIZE, TAIL_SIZE):
        raise ValueError(f"Data chunks must be {BLOCK_SIZE} or {TAIL_SIZE} bytes, got {len(chunk)}.")
    body = bytes([DATA_CMD]) + chunk
    return bytes([len(chunk) + 3, 0x00]) + body


def split_image(image: bytes) -> list[bytes]:
    """248-byte blocks, then the remainder as 4-byte pieces (§5)."""
    if len(image) % TAIL_SIZE:
        raise ValueError(f"The image size must be a multiple of {TAIL_SIZE} bytes.")
    full = len(image) - len(image) % BLOCK_SIZE
    chunks = [image[i:i + BLOCK_SIZE] for i in range(0, full, BLOCK_SIZE)]
    chunks += [image[i:i + TAIL_SIZE] for i in range(full, len(image), TAIL_SIZE)]
    return chunks


def pad_image(data: bytes, multiple: int, fill: int = 0xFF) -> bytes:
    """Pad to a whole number of ``multiple`` bytes (the tail goes in 4-byte pieces)."""
    if multiple <= 1 or len(data) % multiple == 0:
        return data
    return data + bytes([fill]) * (multiple - len(data) % multiple)


def _as_text(reply: bytes) -> bytes:
    return reply.hex().upper().encode("ascii")


class ReplyStream:
    """Accumulates notification bytes and matches them against the expected reply.

    Notifications can split or merge replies, so matching works on a byte stream, and
    each reply is compared in both its raw and its hex text form.
    """

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> None:
        self._buf.extend(data)

    def clear(self) -> None:
        self._buf.clear()

    def pending(self) -> bytes:
        return bytes(self._buf)

    def check_failure(self) -> None:
        """Raise ChargerError if the stream starts with a failure code."""
        for code, meaning in FAILURES.items():
            if self._buf.startswith((code, _as_text(code))):
                self._buf.clear()
                raise ChargerError(f"{code.hex(' ').upper()}: {meaning}.")

    def find_failure(self) -> None:
        """Raise ChargerError if a failure code is anywhere in the stream, even after other bytes."""
        for code, meaning in FAILURES.items():
            if code in self._buf or _as_text(code) in self._buf:
                self._buf.clear()
                raise ChargerError(f"{code.hex(' ').upper()}: {meaning}.")

    def take_frame(self, prefix: bytes, length: int) -> bytes | None:
        """Consume and return the first ``length``-byte reply starting with ``prefix`` (raw or hex
        text), skipping anything before it; None if it hasn't fully arrived yet."""
        buf = bytes(self._buf)
        at = buf.find(prefix)
        if at >= 0 and len(buf) >= at + length:
            del self._buf[:at + length]
            return buf[at:at + length]
        at = buf.find(_as_text(prefix))
        if at >= 0 and len(buf) >= at + 2 * length:
            try:
                frame = bytes.fromhex(buf[at:at + 2 * length].decode("ascii"))
            except ValueError:
                return None
            del self._buf[:at + 2 * length]
            return frame
        return None

    def take(self, expected: bytes) -> bool:
        """Consume ``expected`` and return True; False if it hasn't fully arrived yet.

        Raises ChargerError on a failure code, ProtocolError on any other reply.
        """
        self.check_failure()
        buf = bytes(self._buf)
        forms = (expected, _as_text(expected))
        for form in forms:
            if buf.startswith(form):
                del self._buf[:len(form)]
                return True
        failures = [form for code in FAILURES for form in (code, _as_text(code))]
        if any(form.startswith(buf) for form in (*forms, *failures)):
            return False
        self._buf.clear()
        raise ProtocolError(f"Unexpected reply {buf.hex(' ').upper()} "
                            f"(expected {expected.hex(' ').upper()}).")
