"""Frames and values of the BLE command set (pure; the command sheet's Read Me rules).

A frame is 8 bytes: ``10 AC <code> <sub> D4 D5 D6 D7``, data MSB first. A reply whose
D4..D7 are ``FF FF FF FF`` is a rejection, never a value. Where the sheet gives no encoding
("Decimal", blank, "Precision 10"), the value is shown as raw hex plus a big-endian unsigned
hint labelled "encoding not confirmed" - nothing is scaled or interpreted by guess.
"""
from __future__ import annotations

import datetime as _dt
import math
import re
import struct
from dataclasses import dataclass, field

from .registry import FIELD_KEYS, NOT_SPECIFIED, Command

HEADER = bytes((0x10, 0xAC))
FRAME_LEN = 8
REJECTED_DATA = b"\xFF" * 4
UNCONFIRMED = "encoding not confirmed"

#: Commands documented to answer with more than 8 bytes (spec 2.6). The length and
#: framing are not documented: the receiver collects whatever arrives in the reply window.
LONG_REPLY_CODES = frozenset((0x5F, 0x68, 0x70, 0xD6, 0xE1, 0xE2, 0xCC))

#: GETs that carry request data in D4..D7 (spec 5.10, Word guide 4.3).
GET_WITH_REQUEST_DATA = frozenset((0x68, 0x70))

#: 0x39 ALARMS, copied from the workbook's 'Alarm Bits' sheet (spec 6.4):
#: bit -> (name, type). Sub 0x00 carries bits 0-31, sub 0x10 bits 32-63; D7 is the low byte.
ALARM_BITS: dict[int, tuple[str, str]] = {
    0: ("MAINS_FAIL", "Alarm"), 1: ("MAINS_LOW", "Alarm"), 2: ("MAINS_HIGH", "Alarm"),
    3: ("OUTPUT_CURRENT_HIGH", "Alarm"), 4: ("EARTH_DETECT", "Alarm"), 5: ("EARTH_LEAKAGE", "Alarm"),
    6: ("PWM_FAULT", "Alarm"), 7: ("EM_COMM_FAULT", "Alarm"), 8: ("RFID_COMM_FAULT", "Alarm"),
    9: ("WIFI_BLE_COMM_FAULT", "Alarm"), 10: ("LCD_BOARD_COMM_FAULT", "Alarm"),
    11: ("LED_BOARD_COMM_FAULT", "Alarm"), 12: ("NE_VOLT_HIGH", "Alarm"),
    13: ("OUTPUT_CURRENT_VERY_HIGH", "Alarm"), 14: ("EMERGENCY_DETECT", "Alarm"), 15: ("SPD_FAIL", "Alarm"),
    16: ("MAINS_VERY_HIGH", "Alarm"), 17: ("TEMPERATURE_HIGH", "Alarm"), 18: ("TRACK_TEMP_DERATE", "Status"),
    19: ("TRACK_TEMP_RECOVERY", "Status"), 20: ("AVAILABLE_13", "Spare"), 21: ("AVAILABLE_12", "Spare"),
    22: ("AVAILABLE_11", "Spare"), 23: ("AVAILABLE_10", "Spare"), 24: ("AVAILABLE_09", "Spare"),
    25: ("SYSTEM_PART_SERIAL_NUMBER_CHANGE", "Alarm"), 26: ("WIFI_SERVER_IP_ADDR_CHANGE", "Alarm"),
    27: ("WIFI_SSID_CHANGE", "Alarm"), 28: ("WIFI_CHARGER_ID_CHANGE", "Alarm"),
    29: ("WIFI_PASSWORD_CHANGE", "Alarm"), 30: ("WIFI_HANDSHAKE_PATH_CHANGE", "Alarm"),
    31: ("WIFI_PORT_PARAM_CHANGE", "Alarm"), 32: ("MAINS_RPH_FAIL", "Alarm"), 33: ("MAINS_RPH_LOW", "Alarm"),
    34: ("MAINS_RPH_HIGH", "Alarm"), 35: ("MAINS_YPH_FAIL", "Alarm"), 36: ("MAINS_YPH_LOW", "Alarm"),
    37: ("MAINS_YPH_HIGH", "Alarm"), 38: ("MAINS_BPH_FAIL", "Alarm"), 39: ("MAINS_BPH_LOW", "Alarm"),
    40: ("MAINS_BPH_HIGH", "Alarm"), 41: ("OP_CURRENT_R_HIGH", "Alarm"), 42: ("OP_CURRENT_Y_HIGH", "Alarm"),
    43: ("OP_CURRENT_B_HIGH", "Alarm"), 44: ("EM_IC_1_COMM_FAULT", "Alarm"), 45: ("EM_IC_2_COMM_FAULT", "Alarm"),
    46: ("LORA_COMM_FAULT", "Alarm"), 47: ("PWM_GUN_2", "Alarm"), 48: ("SD_CARD_FAULT", "Alarm"),
    49: ("ENCRYPTION_IC_FAULT", "Alarm"), 50: ("EXT_EEP_COMM_FAULT", "Alarm"),
    51: ("EXT_RS485_COMM_FAULT", "Alarm"), 52: ("WELD_DETECTION_FAULT", "Alarm"),
    53: ("SERVO_LOCK_FAIL", "Alarm"), 54: ("GRID_MAX_CURRENT_REACHED", "Alarm"),
    55: ("CHARGER_MIN_CURRENT_REACHED", "Alarm"), 56: ("GSM_COMM_FAULT", "Alarm"),
    57: ("CHARGER_ZERO_CURRENT", "Alarm"), 58: ("AVAILABLE_06", "Spare"), 59: ("AVAILABLE_05", "Spare"),
    60: ("AVAILABLE_04", "Spare"), 61: ("AVAILABLE_03", "Spare"), 62: ("AVAILABLE_02", "Spare"),
    63: ("AVAILABLE_01", "Spare"),
}
GUN_STATES = {0x01: "IDLE", 0x02: "GUN CONNECTED", 0x03: "PREPARING", 0x04: "CHARGING", 0x05: "FAULT"}
#: 0x1C control-pilot state codes as written in the sheet (STATE_A1 = 11, ...), read as decimal.
CP_STATES = {11: "A1", 21: "B1", 31: "C1", 12: "A2", 22: "B2", 32: "C2", 41: "D1", 42: "D2", 50: "E", 60: "F"}
VERSION_CODES = frozenset((0x52, 0x8A, 0xAE))


class CodecError(ValueError):
    """A value can't be encoded (wrong type, out of the encoding's range)."""


# ---- frames -----------------------------------------------------------------

def build_frame(code: int, sub: int, data: bytes = bytes(4)) -> bytes:
    if not (0 <= code <= 0xFF and 0 <= sub <= 0xFF):
        raise CodecError("Command code and sub-index must be one byte each.")
    if len(data) != 4:
        raise CodecError(f"A frame carries exactly 4 data bytes (D4..D7), got {len(data)}.")
    return HEADER + bytes((code, sub)) + bytes(data)


def get_frame(code: int, sub: int, request_data: bytes = bytes(4)) -> bytes:
    """``10 AC <code> <sub> 00 00 00 00`` (or the GET's request data, e.g. 0x68 log offset)."""
    return build_frame(code, sub, request_data)


def data_of(frame: bytes) -> bytes:
    return bytes(frame[4:8])


def is_rejected(reply: bytes) -> bool:
    """D4..D7 = FF FF FF FF (or a bare FF FF FF FF reply): the charger rejected the request."""
    if len(reply) == 4:
        return reply == REJECTED_DATA
    return len(reply) >= FRAME_LEN and reply[4:8] == REJECTED_DATA


def header_matches(request: bytes, reply: bytes) -> bool:
    """The reply's D0..D3 equal the request's."""
    return len(reply) >= 4 and reply[:4] == request[:4]


def to_hex(data: bytes) -> str:
    return data.hex(" ").upper()


def parse_byte(text: str) -> int:
    """'0x1E', '1E h', '30' -> int 0-255 (decimal unless written as hex)."""
    s = text.strip()
    try:
        value = int(s[2:], 16) if s.lower().startswith("0x") else int(s, 10)
    except ValueError:
        raise CodecError(f"{text!r} is not a byte value (0-255, or 0x00-0xFF).") from None
    if not 0 <= value <= 0xFF:
        raise CodecError(f"{text!r} is outside one byte (0-255).")
    return value


# ---- encoding (SET) ---------------------------------------------------------

def encode_float32(value: float) -> bytes:
    """IEEE-754 single precision, big-endian: 100.0 -> 42 C8 00 00."""
    if not math.isfinite(value):
        raise CodecError("A float must be a finite number.")
    try:
        return struct.pack(">f", value)
    except OverflowError:
        raise CodecError(f"{value} does not fit a 32-bit float.") from None


def encode_uint32(value: int) -> bytes:
    if not 0 <= value <= 0xFFFFFFFF:
        raise CodecError("A UINT32 must be 0 to 4294967295.")
    return struct.pack(">I", value)


def encode_uint8_d7(value: int) -> bytes:
    if not 0 <= value <= 0xFF:
        raise CodecError("A UINT8 must be 0 to 255.")
    return bytes((0, 0, 0, value))


def encode_byte_fields(values: dict[str, int]) -> bytes:
    """{'D5': 30, 'D7': 12} -> 00 1E 00 0C; bytes not given are 00."""
    out = bytearray(4)
    for key, value in values.items():
        if key not in FIELD_KEYS:
            raise CodecError(f"Unknown data byte {key}.")
        if not 0 <= value <= 0xFF:
            raise CodecError(f"{key} must be 0 to 255.")
        out[FIELD_KEYS.index(key)] = value
    return bytes(out)


def literal_bytes(text: str | None) -> bytes | None:
    """A field whose sheet text is a plain hex literal ('0x00', '0X00000001', '0') -> its bytes."""
    if text is None:
        return None
    s = text.strip()
    if m := re.fullmatch(r"0[xX]([0-9A-Fa-f]+)(?:\s*\(NA\))?", s):
        digits = m.group(1)
        size = max(1, (len(digits) + 1) // 2)
        return int(digits, 16).to_bytes(size, "big")
    if re.fullmatch(r"\d{1,3}", s) and int(s) <= 0xFF:
        return bytes((int(s),))
    return None


def default_data(command: Command) -> bytes:
    """D4..D7 pre-filled from the sheet's field literals (e.g. 0x6B = 00 00 00 01); else 00."""
    fields = command.fields
    out = bytearray(4)
    for i, key in enumerate(FIELD_KEYS):
        value = literal_bytes(fields.get(key))
        if value is None:
            continue
        if len(value) > 1:              # a multi-byte literal spans from this byte to D7
            chunk = value[-(4 - i):].rjust(4 - i, b"\0")
            out[i:] = chunk
            break
        out[i] = value[0]
    return bytes(out)


# ---- ASCII (multi-frame SET) ------------------------------------------------

def ascii_bytes(text: str) -> bytes:
    try:
        return text.encode("ascii")
    except UnicodeEncodeError:
        raise CodecError("Only ASCII characters can be sent.") from None


def word_frames(code: int, subs: list[int], data: bytes, terminate: bool = False) -> list[bytes]:
    """4 bytes per frame, one frame per SET sub-index in order, NUL padded.

    ``terminate`` (FTP URLs 0xDA-0xDC, spec 5.7): the transfer ends at a NUL, so a NUL is
    always included and frames stop after it."""
    payload = data + (b"\0" if terminate else b"")
    capacity = 4 * len(subs)
    if len(payload) > capacity:
        raise CodecError(f"Too long: {len(data)} bytes; at most {capacity - (1 if terminate else 0)} fit "
                         f"in {len(subs)} frames of 4 bytes.")
    count = math.ceil(len(payload) / 4) if terminate else len(subs)
    padded = payload.ljust(4 * count, b"\0")
    return [build_frame(code, subs[i], padded[4 * i:4 * i + 4]) for i in range(max(count, 1 if terminate else 0))]


def indexed_frames(code: int, sub: int, data: bytes, max_len: int = 128) -> list[bytes]:
    """RMS URL (0xDD, 0xD9 sub 0x41; spec 5.6): D4 = chunk index II from 1, D5..D7 = 3 bytes
    at offset (II-1)*3; then II = 0xFF commits."""
    if len(data) > max_len:
        raise CodecError(f"Too long: {len(data)} characters, at most {max_len}.")
    frames = []
    for index in range(math.ceil(len(data) / 3)):
        chunk = data[3 * index:3 * index + 3].ljust(3, b"\0")
        frames.append(build_frame(code, sub, bytes((index + 1,)) + chunk))
    frames.append(build_frame(code, sub, b"\xFF\0\0\0"))
    return frames


def join_ascii(replies: list[bytes]) -> str:
    """D4..D7 (or everything after D3 for a long reply) of each reply, joined, NULs dropped."""
    data = b"".join(r[4:] for r in replies)
    return printable(data.split(b"\0")[0] if b"\0" in data.rstrip(b"\0") else data.rstrip(b"\0"))


def printable(data: bytes) -> str:
    return "".join(chr(b) if 32 <= b < 127 else "." for b in data)


# ---- decoding (GET / applied values) ----------------------------------------

@dataclass(frozen=True)
class Decoded:
    text: str                                   # one line for the log / result
    details: tuple[str, ...] = field(default=())  # extra lines for the detail panel
    confirmed: bool = True                      # False: the sheet doesn't define the encoding


def value_kind(command: Command) -> str:
    dt = (command.data_type or "").lower()
    if "float" in dt:
        return "float"
    if "bit-field" in dt:
        return "bitfield"
    if "uint32" in dt:
        return "uint32"
    if "uint16" in dt:
        return "uint16"
    if "uint8" in dt:
        return "uint8"
    if "ascii" in dt:
        return "ascii"
    return "unspecified"


def _unit(command: Command) -> str:
    unit = command.raw.get("unit")
    return f" {unit}" if unit and len(unit) <= 12 else ""


def raw_hint(data: bytes) -> str:
    return f"raw {to_hex(data)} = {int.from_bytes(data, 'big')} (big-endian unsigned; {UNCONFIRMED})"


def field_lines(command: Command, data: bytes) -> tuple[str, ...]:
    """'D5 sec = 0x1E (30)' for each byte the sheet names."""
    lines = []
    for i, key in enumerate(FIELD_KEYS):
        name = command.fields.get(key)
        if name and i < len(data):
            short = name.replace("\n", " / ")
            lines.append(f"{key} {short} = 0x{data[i]:02X} ({data[i]})")
    return tuple(lines)


def decode_alarms(sub: int, data: bytes) -> Decoded:
    word = int.from_bytes(data, "big")
    base = 32 if sub == 0x10 else 0
    active = [(base + b, *ALARM_BITS[base + b]) for b in range(32) if word >> b & 1]
    alarms = [name for _bit, name, kind in active if kind == "Alarm"]
    status = [name for _bit, name, kind in active if kind == "Status"]
    spare = [name for _bit, name, kind in active if kind == "Spare"]
    parts = [f"0x{word:08X}"]
    parts.append(f"alarms: {', '.join(alarms)}" if alarms else "no alarm bits set")
    if status:
        parts.append(f"status: {', '.join(status)}")
    if spare:
        parts.append(f"spare bits set: {', '.join(spare)}")
    details = tuple(f"bit {bit:2d} {name:<34} {kind:<6} {'SET' if word >> (bit - base) & 1 else '-'}"
                    for bit, (name, kind) in sorted(ALARM_BITS.items()) if base <= bit < base + 32)
    return Decoded(" · ".join(parts), details)


def decode_bits(data: bytes) -> Decoded:
    word = int.from_bytes(data, "big")
    bits = [str(b) for b in range(32) if word >> b & 1]
    return Decoded(f"0x{word:08X} · bits set: {', '.join(bits) or 'none'}",
                   ("Bit meanings for this command are not listed in the command sheet.",))


def _special(command: Command, sub: int, data: bytes) -> Decoded | None:
    code = command.code
    if code == 0x39:
        return decode_alarms(sub, data)
    if code in (0x49, 0x50):
        return decode_bits(data)
    if code == 0x67:
        guns = {1: data[3], 2: data[2], 3: data[1]}           # D7 GUN1, D6 GUN2, D5 GUN3
        names = [f"GUN{n} {GUN_STATES.get(v, f'unknown 0x{v:02X}')} (0x{v:02X})" for n, v in guns.items()]
        return Decoded(" · ".join(names))
    if code == 0x1C:
        state = data[3]
        name = CP_STATES.get(state, f"unknown ({state})")
        return Decoded(f"state {name} (D7 = {state}) · PWM {'on' if data[2] else 'off'} (D6 = 0x{data[2]:02X}) · "
                       f"+PWM D4 = {data[0]} · -PWM D5 = {data[1]}",
                       ("Encoding of the rounded PWM voltages is not stated in the sheet (Word guide 13.1 #51).",))
    if code in VERSION_CODES:
        return Decoded(".".join(str(b) for b in data), ("D4.D5.D6.D7 = hardware.software.revision.test",))
    if code == 0x3F:
        return Decoded(f"{data[3]:02d}:{data[2]:02d}:{data[1]:02d} (hh:mm:ss; D7 hour, D6 minute, D5 second)")
    if code in (0x40, 0x6D):
        day, month, year = data[1], data[2], data[3]
        try:
            iso = _dt.date(1900 + year, month + 1, day).isoformat()
        except ValueError:
            iso = "not a valid date"
        return Decoded(f"{iso} (D5 day {day}, D6 month {month} with January = 0, D7 year {year} since 1900)")
    if code == 0x3E:
        raw = int.from_bytes(data, "big")
        return Decoded(f"{raw / 10:g} % (raw {raw}, resolution 0.1 %)")
    if code == 0x4E:
        raw = int.from_bytes(data, "big")
        return Decoded(f"{raw * 10} Wh = {raw * 10 / 1000:g} kWh (raw {raw}, 1 = 10 Wh)")
    if code == 0xDE:
        return Decoded(f"port {data[2] << 8 | data[3]} (D6 MSB, D7 LSB)")
    return None


def decode_value(command: Command, sub: int, reply: bytes) -> Decoded:
    """A GET reply (or a SET reply that carries the applied value). The caller has already
    handled rejection and echo-only."""
    data = reply[4:8] if len(reply) >= FRAME_LEN else reply[4:].ljust(4, b"\0")
    extra = reply[FRAME_LEN:]
    if extra or command.code in LONG_REPLY_CODES:
        body = reply[4:]
        return Decoded(f"{len(reply)} bytes: {printable(body)!r}",
                       (f"hex: {to_hex(body)}", "Long reply: length and record layout are not documented."),
                       confirmed=False)
    special = _special(command, sub, data)
    if special is not None:
        return Decoded(special.text, special.details + field_lines(command, data), special.confirmed)
    kind = value_kind(command)
    if kind == "float":
        value = struct.unpack(">f", data)[0]
        return Decoded(f"{value:.6g}{_unit(command)}", (f"raw {to_hex(data)} (IEEE-754 float, MSB first)",))
    if kind == "uint32":
        value = int.from_bytes(data, "big")
        return Decoded(f"{value}{_unit(command)}", (f"raw {to_hex(data)} (UINT32, MSB first)",))
    if kind == "uint8":
        return Decoded(f"{data[3]}{_unit(command)}", (f"raw {to_hex(data)} (UINT8 in D7)",))
    if kind == "ascii":
        return Decoded(repr(printable(data.rstrip(b"\0"))), (f"hex: {to_hex(data)}",))
    unit = command.raw.get("unit")
    details = field_lines(command, data) + ((f"Sheet unit text: {unit}",) if unit else ())
    return Decoded(raw_hint(data), details, confirmed=False)


# ---- input validation (warn, never block) ------------------------------------

_NUM = r"-?\d+(?:\.\d+)?"


def limits(command: Command) -> tuple[float, float] | None:
    """Numeric limits the sheet states in range_default / valid_values, e.g. 'Valid -20 to 40'."""
    for key in ("range_default", "valid_values"):
        text = command.raw.get(key) or ""
        m = (re.search(rf"(?:valid|range)\s*({_NUM})\s*(?:to|-)\s*({_NUM})", text, re.IGNORECASE)
             or re.search(rf"=\s*({_NUM})\s+to\s+({_NUM})", text))
        if m:
            low, high = float(m.group(1)), float(m.group(2))
            return (low, high) if low <= high else (high, low)
    return None


def range_warning(command: Command, value: float) -> str:
    bounds = limits(command)
    if bounds and not bounds[0] <= value <= bounds[1]:
        sheet = command.raw.get("range_default") or command.raw.get("valid_values") or NOT_SPECIFIED
        return f"{value:g} is outside {bounds[0]:g} to {bounds[1]:g} (sheet: {sheet})"
    return ""
