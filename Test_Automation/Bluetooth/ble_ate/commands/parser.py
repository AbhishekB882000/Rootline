"""Response matching, payload decoding and Set-value encoding (pure functions).

Behaviour is driven entirely by the CommandDefinition metadata. Each data type
is one ``Codec`` entry in ``DATA_TYPES``; nothing is specific to a command.
"""
from __future__ import annotations

import math
import struct
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from ..codec import parse_hex, to_hex
from .model import PREFIX_BYTES, CommandDefinition, function_label


class ParseError(ValueError):
    """Payload does not fit the command's configured data type."""


class Match(Enum):
    OK = "ok"
    INCOMPLETE = "incomplete"  # shorter than header + function
    WRONG_HEADER = "wrong_header"
    WRONG_FUNCTION = "wrong_function"


def match_prefix(expected: bytes, response: bytes) -> Match:
    """Compare a response's header + function with the request's first four bytes."""
    if len(response) < PREFIX_BYTES:
        return Match.INCOMPLETE
    if response[:PREFIX_BYTES - 1] != expected[:PREFIX_BYTES - 1]:
        return Match.WRONG_HEADER
    if response[PREFIX_BYTES - 1] != expected[PREFIX_BYTES - 1]:
        return Match.WRONG_FUNCTION
    return Match.OK


def describe_mismatch(match: Match, expected: bytes, response: bytes) -> str:
    if match is Match.INCOMPLETE:
        return f"Incomplete response: {len(response)} byte(s), expected at least {PREFIX_BYTES}."
    if match is Match.WRONG_HEADER:
        return (f"Unexpected response header {to_hex(response[:PREFIX_BYTES - 1])}, "
                f"expected {to_hex(expected[:PREFIX_BYTES - 1])}.")
    return (f"Response function {function_label(response[PREFIX_BYTES - 1])} "
            f"does not match request {function_label(expected[PREFIX_BYTES - 1])}.")


def payload_of(response: bytes) -> bytes:
    """Everything after header + function. Never includes the 4-byte prefix."""
    return response[PREFIX_BYTES:]


# ---- data types ---------------------------------------------------------------


@dataclass(frozen=True)
class Codec:
    decode: Callable[[CommandDefinition, bytes], str]
    encode: Callable[[CommandDefinition, str], bytes]
    hint: Callable[[CommandDefinition], str]  # example input for Set


# RTC payload D4..D7: D4 unused, D5/D6/D7 = (SS, MM, HH) or (DD, MM, YY); binary, not BCD.
_RTC_RANGES = {
    "rtc_time": ((0, 59, "second"), (0, 59, "minute"), (0, 23, "hour")),
    "rtc_date": ((1, 31, "day"), (1, 12, "month"), (0, 99, "year")),
}


def _decode_rtc(fmt: str, payload: bytes) -> str:
    if len(payload) != 4:
        raise ParseError(f"RTC values need 4 payload bytes, got {len(payload)}.")
    low, mid, high = payload[1], payload[2], payload[3]
    for value, (lo, hi, name) in zip((low, mid, high), _RTC_RANGES[fmt], strict=True):
        if not lo <= value <= hi:
            raise ParseError(f"RTC {name} {value} is out of range ({lo}–{hi}).")
    if fmt == "rtc_time":
        return f"{high:02d}:{mid:02d}:{low:02d}"
    return f"20{high:02d}-{mid:02d}-{low:02d}"


def _encode_rtc(fmt: str, text: str) -> bytes:
    sep, example = (":", "14:30:00") if fmt == "rtc_time" else ("-", "2025-06-15")
    try:
        parts = [int(p) for p in text.strip().split(sep)]
    except ValueError:
        raise ParseError(f"Enter a value like {example}.") from None
    if len(parts) != 3:
        raise ParseError(f"Enter a value like {example}.")
    if fmt == "rtc_time":
        high, mid, low = parts
    else:
        year, mid, low = parts
        high = year - 2000 if year >= 2000 else year
    for value, (lo, hi, name) in zip((low, mid, high), _RTC_RANGES[fmt], strict=True):
        if not lo <= value <= hi:
            raise ParseError(f"{name.capitalize()} must be {lo}–{hi}.")
    return bytes([0, low, mid, high])


def _decode_string(cmd: CommandDefinition, payload: bytes) -> str:
    if not payload:
        raise ParseError("Empty payload.")
    if cmd.string_format == "dotted":
        return ".".join(str(b) for b in payload)
    if cmd.string_format == "hex":
        return to_hex(payload)
    if cmd.string_format in _RTC_RANGES:
        return _decode_rtc(cmd.string_format, payload)
    try:
        return payload.rstrip(b"\x00").decode("utf-8")
    except UnicodeDecodeError:
        raise ParseError("Payload is not valid UTF-8 text.") from None


def _encode_string(cmd: CommandDefinition, text: str) -> bytes:
    if cmd.string_format == "dotted":
        try:
            parts = [int(p) for p in text.strip().split(".")]
        except ValueError:
            raise ParseError("Enter numbers separated by dots, e.g. 1.2.3.4.") from None
        if any(not 0 <= p <= 255 for p in parts):
            raise ParseError("Each part must be between 0 and 255.")
        return bytes(parts)
    if cmd.string_format == "hex":
        try:
            return parse_hex(text)
        except ValueError as exc:
            raise ParseError(str(exc)) from None
    if cmd.string_format in _RTC_RANGES:
        return _encode_rtc(cmd.string_format, text)
    return text.encode("utf-8")


def _int_payload(cmd: CommandDefinition, value: int, signed: bool = False) -> bytes:
    if not cmd.payload_length:
        raise ParseError("Set this command's payload length to encode the value.")
    try:
        return value.to_bytes(cmd.payload_length, cmd.byte_order, signed=signed)
    except OverflowError:
        raise ParseError(f"{value} does not fit in {cmd.payload_length} byte(s).") from None


def _parse_int(text: str) -> int:
    try:
        return int(text.strip(), 0)
    except ValueError:
        raise ParseError("Enter a number (e.g. 5 or 0x05).") from None


def _decode_boolean(_cmd: CommandDefinition, payload: bytes) -> str:
    if not payload:
        raise ParseError("Empty payload.")
    return "True" if any(payload) else "False"


def _encode_boolean(cmd: CommandDefinition, text: str) -> bytes:
    value = text.strip().lower()
    if value in ("1", "true", "on", "yes", "enable", "enabled"):
        flag = 1
    elif value in ("0", "false", "off", "no", "disable", "disabled"):
        flag = 0
    else:
        raise ParseError("Enter true/false, on/off or 1/0.")
    if cmd.payload_length > 1:  # flag in the least-significant byte (D7 when big-endian)
        return _int_payload(cmd, flag)
    return bytes([flag])


def _decode_enum(cmd: CommandDefinition, payload: bytes) -> str:
    if not 1 <= len(payload) <= 8:
        raise ParseError(f"Enum needs 1–8 payload bytes, got {len(payload)}.")
    raw = int.from_bytes(payload, cmd.byte_order)
    label = cmd.labels.get(str(raw))
    return f"{label} ({raw})" if label else f"Unknown value {raw} (0x{raw:X})"


def _encode_enum(cmd: CommandDefinition, text: str) -> bytes:
    wanted = text.strip().lower()
    for key, label in cmd.labels.items():
        if label.lower() == wanted:
            return _int_payload(cmd, int(key))
    return _int_payload(cmd, _parse_int(text))


def _decode_bitmask(cmd: CommandDefinition, payload: bytes) -> str:
    if not 1 <= len(payload) <= 8:
        raise ParseError(f"Bitmask needs 1–8 payload bytes, got {len(payload)}.")
    raw = int.from_bytes(payload, cmd.byte_order)
    width = len(payload) * 2
    active = [cmd.labels.get(str(bit), f"bit {bit}") for bit in range(len(payload) * 8) if raw >> bit & 1]
    if not active:
        return f"None active (0x{raw:0{width}X})"
    return f"{', '.join(active)} (0x{raw:0{width}X})"


def _float_format(payload_len: int) -> str:
    if payload_len == 4:
        return "f"
    if payload_len == 8:
        return "d"
    raise ParseError(f"Float needs 4 or 8 payload bytes, got {payload_len}.")


def _endian(cmd: CommandDefinition) -> str:
    return ">" if cmd.byte_order == "big" else "<"


def _decode_float(cmd: CommandDefinition, payload: bytes) -> str:
    (value,) = struct.unpack(_endian(cmd) + _float_format(len(payload)), payload)
    if math.isnan(value) or math.isinf(value):
        raise ParseError(f"Payload is not a finite number ({to_hex(payload)}).")
    return f"{value:.{cmd.decimals}f}"


def _encode_float(cmd: CommandDefinition, text: str) -> bytes:
    try:
        value = float(text)
    except ValueError:
        raise ParseError("Enter a number, e.g. 230.5.") from None
    return struct.pack(_endian(cmd) + _float_format(cmd.payload_length or 4), value)


def _decode_decimal(cmd: CommandDefinition, payload: bytes) -> str:
    if not 1 <= len(payload) <= 8:
        raise ParseError(f"Decimal needs 1–8 payload bytes, got {len(payload)}.")
    raw = int.from_bytes(payload, cmd.byte_order, signed=cmd.signed)
    if cmd.scale == 1:
        return str(raw)
    return f"{raw * cmd.scale:.{cmd.decimals}f}"


def _encode_decimal(cmd: CommandDefinition, text: str) -> bytes:
    try:
        raw = round(float(text) / cmd.scale)
    except ValueError:
        raise ParseError("Enter a number.") from None
    return _int_payload(cmd, raw, signed=cmd.signed)


def _encode_bitmask(cmd: CommandDefinition, text: str) -> bytes:
    return _int_payload(cmd, _parse_int(text))


_STRING_HINTS = {"dotted": "e.g. 192.168.1.100", "hex": "e.g. 00 00 00 01",
                 "rtc_time": "HH:MM:SS, e.g. 14:30:00", "rtc_date": "YYYY-MM-DD, e.g. 2025-06-15"}

DATA_TYPES: dict[str, Codec] = {
    "string": Codec(_decode_string, _encode_string, lambda c: _STRING_HINTS.get(c.string_format, "text")),
    "boolean": Codec(_decode_boolean, _encode_boolean, lambda _c: "true / false"),
    "float": Codec(_decode_float, _encode_float, lambda _c: "e.g. 230.5"),
    "decimal": Codec(_decode_decimal, _encode_decimal, lambda _c: "e.g. 42"),
    "enum": Codec(_decode_enum, _encode_enum,
                  lambda c: "a label or number, e.g. " + (next(iter(c.labels.values()), "1"))),
    "bitmask": Codec(_decode_bitmask, _encode_bitmask, lambda _c: "a number, e.g. 0x00000004"),
}


def decode_payload(cmd: CommandDefinition, payload: bytes) -> str:
    """Payload -> display value (with unit). Raises ParseError."""
    if cmd.payload_length and len(payload) != cmd.payload_length:
        raise ParseError(f"Expected {cmd.payload_length} payload byte(s), got {len(payload)}.")
    codec = DATA_TYPES.get(cmd.data_type)
    if codec is None:
        raise ParseError(f"No parser for data type {cmd.data_type!r}.")
    value = codec.decode(cmd, payload)
    return f"{value} {cmd.unit}" if cmd.unit else value


def encode_value(cmd: CommandDefinition, text: str) -> bytes:
    """Set value -> payload bytes, using the same data-type rules as decoding."""
    codec = DATA_TYPES.get(cmd.data_type)
    if codec is None:
        raise ParseError(f"No encoder for data type {cmd.data_type!r}.")
    payload = codec.encode(cmd, text)
    if cmd.payload_length and len(payload) != cmd.payload_length:
        raise ParseError(f"Value encodes to {len(payload)} byte(s); "
                         f"this command expects {cmd.payload_length}.")
    return payload


def value_hint(cmd: CommandDefinition) -> str:
    codec = DATA_TYPES.get(cmd.data_type)
    return codec.hint(cmd) if codec else ""
