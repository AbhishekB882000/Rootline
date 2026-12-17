"""BLE firmware update, mode 0 ("No Ack"): frames, checksums and replies (pure).

Sources, in New_No_Ack/ (firmware SD 35.32.10.2 / NAND 35.39.5.2, FC41D and FCM266D modules):

- BLE_OTA_MODE.pdf: the mode 0 definition from the firmware team;
- App_Team_BLE_OTA_Spec.md: the app contract (sections 2-6);
- 4_Validation_Python_BLE_OTA_Guide.md: the Python reference (sections 3-5).

Every number below comes from those documents; the section is named next to it.
In mode 0, each data packet carries a packet number and a CRC-16. A good packet gets no
reply. A lost or damaged one gets a NACK ``00 EE NN NN`` naming the packet the charger
needs next, and the app resends from there (go-back-N).

All multi-byte values are little-endian, except the size and CRC-32 in the ``0B`` frame,
which are big-endian (App spec 3, guide 3).

This module is separate from protocol.py, which belongs to the ACK update (Software Update,
mode 1); protocol.py takes the shared mode-select frame and timings from here.
"""
from __future__ import annotations

import binascii
import zlib

# ---- 8-byte settings frames: 10 AC <cmd> <sub> <b4..b7> (App spec 3.1, PDF "Choosing the mode") ----
SETTINGS_HEADER = bytes([0x10, 0xAC])
SETTINGS_FRAME_LEN = 8
MODE_CMD = 0xE7
ARM_CMD = 0x41
SUB_READ = 0x00
SUB_SET = 0x01
MODE_0 = 0x00  # packet number + CRC (this module)
MODE_1 = 0x01  # the old acked mode: Software Update (protocol.py)
ARM_REFUSED = bytes([0xFF, 0xFF, 0xFF, 0xFF])  # bytes 4-7 of the arm reply: charging or booting

# ---- handshake, start of data and end (App spec 3.2 / 3.4) ----
INIT = bytes.fromhex("032020")      # "Start": clears any old partial file -> 00 CC
SIZE_CMD = 0x21                     # 0B 00 21 00 00 00 00 <size BE> 00 <CRC-32 BE> -> 00 CC
READY = bytes.fromhex("032323")     # -> 00 CC 03 40 40
BEGIN_DATA = bytes.fromhex("CC00000000")  # no reply; the charger's 10 s silence timer starts
END = bytes.fromhex("032525")       # -> 24 24 24 | EE EE | 00 EE NN NN

ACK = bytes.fromhex("00CC")
READY_OK = bytes.fromhex("00CC034040")
PASS = bytes.fromhex("242424")
FAIL_ERROR = bytes.fromhex("EEEE")    # error: CRC-32 / size wrong, packet past the end, storage error
FAIL_TIMEOUT = bytes.fromhex("EEAA")  # nothing stored for 10 s
NACK_PREFIX = bytes.fromhex("00EE")
NACK_LEN = 4

# ---- data packet (App spec 3.3, PDF "The packet (mode 0)") ----
DATA_MARKER = 0x24
HEADER_LEN = 5        # length (2) + marker (1) + packet number (2)
CRC_LEN = 2
FRAME_OVERHEAD = HEADER_LEN + CRC_LEN   # 7
MIN_PAYLOAD = 1
MAX_PAYLOAD = 502
MIN_FRAME = MIN_PAYLOAD + FRAME_OVERHEAD  # 8
MAX_FRAME = MAX_PAYLOAD + FRAME_OVERHEAD  # 509: the largest frame both BLE modules accept
ATT_HEADER = 3                            # payload = min(502, mtu - 3 - 7) (App spec 2)
MAX_PACKETS = 0x10000                     # the packet number is 16 bits
CRC32_ALIGN = 4                           # CRC-32 covers the file padded with FF to a multiple of 4
CRC32_PAD = 0xFF

# ---- app-side timing and retry rules ----
REPLY_TIMEOUT_S = 3.0        # mode / arm reply (guide 5.2: expect(..., 3))
MODE_RETRY_S = 12.0          # mode reply byte 7 != 00: an update is still armed; wait 12 s (App spec 6.2)
# How long the mode can stay locked: the charger clears an armed update after a 10 s data abort or
# after its 60 s watchdog (App spec 6.2 / 6.7), so 60 s plus one 12 s retry covers both.
MODE_LOCK_MAX_S = 60.0 + MODE_RETRY_S
ARM_RETRY_S = 3.0            # arm refused (FF FF FF FF): retry every 3 s ... (App spec 6.2, PDF rules)
ARM_WAIT_S = 60.0            # ... for up to 60 s
HANDSHAKE_TIMEOUT_S = 2.0    # each of 03 20 20 / 0B / 03 23 23 (App spec 6.3)
HANDSHAKE_ATTEMPTS = 3       # a missing reply restarts from 03 20 20, up to 3 attempts
DATA_START_DELAY_S = 0.2     # after CC 00 00 00 00, before packet 0 (App spec 6.3)
STALE_NACK_S = 0.5           # ignore a NACK for the packet just rewound to, this long (App spec 6.5)
END_TIMEOUT_S = 6.0          # wait for the reply to 03 25 25 (App spec 6.6)
END_ATTEMPTS = 4             # 03 25 25 sends without a reply before giving up (guide 5.3: range(4))
WRITE_TIMEOUT_S = 10.0       # one GATT write with response (guide 5.1)

# Charger-side rules the app must stay inside (App spec 6.7); used for messages and the simulator.
CHARGER_NACK_INTERVAL_S = 1.0
CHARGER_SILENCE_ABORT_S = 10.0
CHARGER_WATCHDOG_S = 60.0
CHARGER_REBOOT_DELAY_S = 0.5     # 24 24 24 is sent this long before the reset (App spec 3.4)
INSTALL_TIME_S = 50.0            # after 24 24 24, until the charger is available again (App spec 1)
RECONNECT_RETRY_S = 5.0          # retry the connection every 5 s ... (App spec 6.6)
RECONNECT_WINDOW_S = 180.0       # ... for up to 3 min
DISCONNECT_RESTART_WAIT_S = 12.0  # after a disconnect mid-transfer, wait 12 s before a new update (6.7)
TEST_SETTLE_S = 65.0             # between failed validation tests: the 60 s watchdog (guide 6)


# ---- checksums (App spec 4, PDF "The CRC") ----

def crc16(data: bytes) -> int:
    """CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF, no reflection, no final XOR.
    ``crc16(b"123456789") == 0x29B1``."""
    return binascii.crc_hqx(data, 0xFFFF)


def file_crc32(data: bytes) -> int:
    """The charger's whole-file check: CRC-32 (zlib / IEEE 802.3) over the file padded with FF
    to a multiple of 4. Only the CRC covers the padding; the real size and bytes are sent."""
    pad = (-len(data)) % CRC32_ALIGN
    return zlib.crc32(data + bytes([CRC32_PAD]) * pad) & 0xFFFFFFFF


# ---- frame builders ----

def settings_frame(cmd: int, sub: int, value: int = 0) -> bytes:
    """``10 AC <cmd> <sub>`` + value in bytes 4-7, most significant first (guide 3 ``cmd``)."""
    return SETTINGS_HEADER + bytes([cmd, sub]) + value.to_bytes(4, "big")


def set_mode_frame(mode: int) -> bytes:
    return settings_frame(MODE_CMD, SUB_SET, mode)


def read_mode_frame() -> bytes:
    return settings_frame(MODE_CMD, SUB_READ, 0)


ARM_FRAME = settings_frame(ARM_CMD, SUB_SET, 0)  # 10 AC 41 01 00 00 00 00


def size_frame(size: int, crc: int) -> bytes:
    """``0B 00 21 00 00 00 00 S3 S2 S1 S0 00 C3 C2 C1 C0`` (16 bytes, size and CRC big-endian)."""
    return (bytes([0x0B, 0x00, SIZE_CMD, 0, 0, 0, 0]) + size.to_bytes(4, "big") + b"\x00"
            + crc.to_bytes(4, "big"))


def data_packet(number: int, payload: bytes) -> bytes:
    """``LL LL 24 NN NN <payload> CC CC``: length = payload + 7 and packet number little-endian,
    CRC-16 over every byte before it, low byte first."""
    if not MIN_PAYLOAD <= len(payload) <= MAX_PAYLOAD:
        raise ValueError(f"A mode 0 payload is {MIN_PAYLOAD}..{MAX_PAYLOAD} bytes, got {len(payload)}.")
    if not 0 <= number < MAX_PACKETS:
        raise ValueError(f"Packet number {number} does not fit in 16 bits.")
    length = len(payload) + FRAME_OVERHEAD
    head = bytes([length & 0xFF, length >> 8, DATA_MARKER, number & 0xFF, number >> 8])
    crc = crc16(head + payload)
    return head + payload + bytes([crc & 0xFF, crc >> 8])


def payload_for_mtu(mtu: int) -> int:
    """``min(502, mtu - 3 - 7)``; below 1 the link can't carry a packet at all."""
    return min(MAX_PAYLOAD, mtu - ATT_HEADER - FRAME_OVERHEAD)


def packet_total(size: int, payload: int) -> int:
    return -(-size // payload)


# ---- reply classifiers (App spec 5, guide 3); each reply is one notification ----

def is_ack(d: bytes) -> bool:
    return d[:2] == ACK


def is_ready(d: bytes) -> bool:
    return d == READY_OK


def is_nack(d: bytes) -> bool:
    return len(d) == NACK_LEN and d[:2] == NACK_PREFIX


def nack_number(d: bytes) -> int:
    return d[2] | (d[3] << 8)


def is_fail(d: bytes) -> bool:
    """``EE EE`` (error) or ``EE AA`` (10 s timeout)."""
    return len(d) == 2 and d[0] == 0xEE


def is_pass(d: bytes) -> bool:
    return d == PASS


def is_settings_reply(d: bytes, cmd: int, sub: int) -> bool:
    return len(d) == SETTINGS_FRAME_LEN and d[:4] == SETTINGS_HEADER + bytes([cmd, sub])


def describe_fail(d: bytes) -> str:
    if d == FAIL_TIMEOUT:
        return "EE AA: the charger aborted - nothing was stored for 10 s; the partial file is deleted"
    if d == FAIL_ERROR:
        return ("EE EE: the charger aborted - file CRC-32 or size wrong, a packet past the end of the "
                "file, or a storage write error")
    return f"{d.hex(' ').upper()}: the charger reported a failure"
