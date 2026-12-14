"""SET frames for a field from what the operator typed (catalog.SetPlan kinds). Pure functions.

Raises EncodeError with a readable message on bad input. Every plan can also be sent as a
raw 4-byte payload (``raw_payload``) when the decoded form is not what the firmware wants.
"""
from __future__ import annotations

import math
import re
import struct

from .catalog import Field, frame

SEQ_MAX = 0x10              # md section 8: seq 00..10
CHUNK = 4                   # ASCII bytes per frame (8 hex characters)


class EncodeError(ValueError):
    pass


def _ascii(text: str) -> bytes:
    try:
        return text.encode("ascii")
    except UnicodeEncodeError:
        raise EncodeError("Only ASCII characters can be sent.") from None


def _number(text: str) -> float:
    try:
        value = float(text.strip())
    except ValueError:
        raise EncodeError(f"{text!r} is not a number.") from None
    if not math.isfinite(value):
        raise EncodeError("The number must be finite.")
    return value


def hex_payload(text: str, size: int = 4) -> bytes:
    digits = re.sub(r"[\s,:-]|0x", "", text.strip(), flags=re.IGNORECASE)
    if not re.fullmatch(r"[0-9A-Fa-f]*", digits) or len(digits) % 2:
        raise EncodeError("Hex needs pairs of digits 0-9 / A-F.")
    data = bytes.fromhex(digits)
    if len(data) > size:
        raise EncodeError(f"At most {size} bytes ({2 * size} hex digits).")
    return data.rjust(size, b"\0")


def password_payload(text: str) -> bytes:
    """Start/stop password in D4..D7: decimal digits as a big-endian uint32 (1234567 -> 00 12 D6 87),
    or raw hex with a 0x prefix."""
    t = text.strip()
    if t.lower().startswith("0x"):
        return hex_payload(t[2:])
    if not t.isdigit():
        raise EncodeError("Type the password as digits (e.g. 1234567) or raw hex with 0x (e.g. 0x0012D687).")
    if int(t) > 0xFFFFFFFF:
        raise EncodeError("The password does not fit in 4 bytes.")
    return int(t).to_bytes(4, "big")


def raw_payload(field: Field, text: str) -> list[bytes]:
    assert field.code is not None
    return [frame(field.code, field.set_plan.sub, hex_payload(text))]


def seq_frames(code: int, text: str) -> list[bytes]:
    """md section 8: 10AC{op}{seq}{up to 4 ASCII bytes}, seq 00..10, last chunk NUL padded."""
    data = _ascii(text)
    count = max(1, math.ceil(len(data) / CHUNK))
    if count > SEQ_MAX + 1:
        raise EncodeError(f"Too long: {len(data)} characters, at most {(SEQ_MAX + 1) * CHUNK}.")
    padded = data.ljust(count * CHUNK, b"\0")
    return [frame(code, seq, padded[seq * CHUNK:(seq + 1) * CHUNK]) for seq in range(count)]


def ipv4(text: str) -> bytes:
    parts = text.strip().split(".")
    if len(parts) != 4 or not all(p.isdigit() and int(p) <= 255 for p in parts):
        raise EncodeError(f"{text!r} is not an IPv4 address (a.b.c.d, each 0-255).")
    return bytes(int(p) for p in parts)


def three_bytes(text: str, sep: str, names: tuple[str, str, str], limits: tuple[int, int, int]) -> bytes:
    parts = re.split(rf"[{re.escape(sep)}\s]+", text.strip())
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise EncodeError(f"Type {sep.join(names)}.")
    values = [int(p) for p in parts]
    for value, name, top in zip(values, names, limits):
        if value > top:
            raise EncodeError(f"{name} {value} is above {top}.")
    return bytes([0, *values])


def rms_frames(field: Field, text: str) -> list[bytes]:
    """RMS strings use the UART/BLE command sheet's encoding (the CSV only says 'segmented')."""
    from ..command_function import operations, registry as cf_registry   # sheet loaded only when needed
    assert field.code is not None
    try:
        command = cf_registry.load().by_code(field.code)
    except cf_registry.RegistryError as exc:
        raise EncodeError(f"The command sheet is needed for RMS strings: {exc}") from None
    if command is None:
        raise EncodeError(f"0x{field.code:02X} is not in the command sheet; send a raw payload instead.")
    try:
        return list(operations.ascii_plan(command, text, 0x01).frames)
    except ValueError as exc:
        raise EncodeError(str(exc)) from None


def frames_for(field: Field, text: str, choice: int = 0) -> list[bytes]:
    """The frames that write ``text`` (or the chosen preset) to ``field``."""
    plan = field.set_plan
    kind = plan.kind
    if kind == "none" or field.code is None:
        raise EncodeError(plan.note or "This field has no SET.")
    code, sub = field.code, plan.sub
    if kind in ("fixed", "choice"):
        return [plan.choices[choice][1]]
    if kind == "password":
        base = plan.choices[choice][1]
        return [base[:4] + password_payload(text)]
    if kind in ("float", "float_be"):
        return [frame(code, sub, struct.pack(">f", _number(text)))]      # IEEE-754 big-endian, D4 = MSB
    if kind == "int32":
        value = _number(text)
        if value != int(value) or not -2**31 <= value < 2**31:
            raise EncodeError("A whole number from -2147483648 to 2147483647.")
        return [frame(code, sub, int(value).to_bytes(4, "big", signed=True))]
    if kind == "duty":
        value = round(_number(text) * 10)
        if not 0 <= value <= 1000:
            raise EncodeError("Duty is 0 to 100 %.")
        return [frame(code, sub, value.to_bytes(4, "big"))]
    if kind == "uint32":
        value = _number(text)
        if value < 0 or value > 0xFFFFFFFF or value != int(value):
            raise EncodeError("A whole number from 0 to 4294967295.")
        return [frame(code, sub, int(value).to_bytes(4, "big"))]
    if kind == "port":
        value = _number(text)
        if not 1 <= value <= 65535 or value != int(value):
            raise EncodeError("A port is a whole number from 1 to 65535.")
        return [frame(code, sub, int(value).to_bytes(4, "big"))]
    if kind == "ipv4":
        return [frame(code, sub, ipv4(text))]
    if kind == "seq_ascii":
        return seq_frames(code, text)
    if kind == "bank_string":
        return bank_string_frames(field, text)
    if kind == "rms":
        return rms_frames(field, text)
    if kind == "time3":
        return [frame(code, sub, three_bytes(text, ":", ("hh", "mm", "ss"), (23, 59, 59)))]
    if kind == "date3":
        return [frame(code, sub, three_bytes(text, "-", ("yy", "MM", "dd"), (99, 12, 31)))]
    return [frame(code, sub, hex_payload(text))]       # hex


def bank_string_frames(field: Field, text: str) -> list[bytes]:
    """A whole serial / part string over the field's banks: 4 characters each, NUL padded,
    bank 00 -> SET sub 01, 10 -> 11, 20 -> 21, 30 -> 31."""
    assert field.code is not None and field.bank_subs
    data = _ascii(text)
    subs = field.bank_subs
    if len(data) > CHUNK * len(subs):
        raise EncodeError(f"At most {CHUNK * len(subs)} characters ({len(subs)} banks of {CHUNK}).")
    padded = data.ljust(CHUNK * len(subs), b"\0")
    return [frame(field.code, s | 0x01, padded[i * CHUNK:(i + 1) * CHUNK]) for i, s in enumerate(subs)]
