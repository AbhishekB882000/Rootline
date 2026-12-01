"""Charger BLE firmware update protocol (pure): packets and the reply stream.

Source: BLE_OTA_Protocol.md (from the charger firmware developer). Summary:

- App packets start ``[LEN][CHK][CMD]``. While an update is armed the charger only
  accepts packets whose first byte is ``03``, ``0B``, ``FB``, ``CC`` or ``07``; any
  other packet is dropped silently (§2).
- Control packets ``03 20 20`` (INIT), ``03 23 23`` (SYNC), ``03 25 25`` (VERIFY)
  must have byte 1 == byte 2. Byte 1 of other packets is not read by the firmware.
- Data goes as 248-byte blocks (``FB CHK 24`` + 248), then the remainder as 4-byte
  pieces (``07 CHK 24`` + 4), so the image size must be a multiple of 4 (§5).
- Replies are exact byte strings (§3): ``00 CC`` ACK, ``00 CC 03 40 40`` SYNC,
  ``00 00 00 00 00`` START, an echo of ARM; ``EE EE`` / ``EE AA`` are failures.
  Some firmware sends them as hex text instead (``"00CC"``, 4 bytes), so both are accepted.
- The image CRC is standard CRC-32 (zlib), sent big-endian in FILE INFO (§4, §6).
"""
from __future__ import annotations

import zlib

ARM_FRAME = bytes.fromhex("10AC410100000000")  # A1; the charger echoes it
INIT = bytes.fromhex("032020")  # A2: delete any old image, reset counters
SYNC = bytes.fromhex("032323")  # A4 / A8
START = bytes.fromhex("CC00000000000000")  # A5 / A9: enter (or continue) the data phase
VERIFY = bytes.fromhex("032525")  # A10: CRC check, then reboot; the last packet sent

ACK = bytes.fromhex("00CC")
SYNC_OK = bytes.fromhex("00CC034040")
START_OK = bytes.fromhex("0000000000")

FAILURES = {
    bytes.fromhex("EEEE"): "the charger rejected the image (CRC mismatch, or more bytes than declared)",
    bytes.fromhex("EEAA"): "the charger timed out waiting for data",
}

FILE_INFO_SELECTOR = 0x21
DATA_CMD = 0x24
BLOCK_SIZE = 248  # FB = 248 + 3
TAIL_SIZE = 4  # 07 = 4 + 3
# Bytes 3..6 of FILE INFO as sent by the phone app; the firmware does not read them (§4).
FILE_INFO_RESERVED = bytes.fromhex("00002800")
# Largest single write the update needs: one full data block.
MAX_PACKET = BLOCK_SIZE + 3


class ChargerError(Exception):
    """The charger reported a failure (EE EE / EE AA)."""


class ProtocolError(Exception):
    """The charger sent something other than the expected reply."""


def checksum(body: bytes) -> int:
    """Byte 1 of a packet: sum of bytes 2..end & 0xFF. Matches the app's observed
    values (``0B DB 21 …``); the charger does not check it for data / FILE INFO."""
    return sum(body) & 0xFF


def crc32(image: bytes) -> int:
    return zlib.crc32(image) & 0xFFFFFFFF


def file_info_packet(size: int, crc: int) -> bytes:
    """A3: ``0B CHK 21 00 00 28 00 <size BE> 00 <CRC-32 BE>`` (16 bytes).

    LEN stays ``0B`` although the packet is 16 bytes: the dispatch filter and the
    handler match ``0B`` and the firmware reads size at 7..10 and CRC at 12..15.
    Byte 11 is not read (its value from the app is unknown; 00 is sent). Byte 1 is not
    read either; it is the sum of bytes 2..10, which reproduces the app's ``0B DB 21 …``.
    """
    head = bytes([FILE_INFO_SELECTOR]) + FILE_INFO_RESERVED + size.to_bytes(4, "big")
    return bytes([0x0B, checksum(head)]) + head + b"\x00" + crc.to_bytes(4, "big")


def data_packet(chunk: bytes) -> bytes:
    """A6 / A7: ``LEN CHK 24`` + data, LEN = data + 3 (``FB`` or ``07``)."""
    if len(chunk) not in (BLOCK_SIZE, TAIL_SIZE):
        raise ValueError(f"Data chunks must be {BLOCK_SIZE} or {TAIL_SIZE} bytes, got {len(chunk)}.")
    body = bytes([DATA_CMD]) + chunk
    return bytes([len(chunk) + 3, checksum(body)]) + body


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
