"""Register words -> engineering values, driven only by a register's config (pure).

Supported: uint16, int16, uint32, int32, float32, float64 (1, 2 or 4 registers).
  byte_order  order of the two bytes inside each register ("big" = Modbus standard, MSB first)
  word_order  order of the registers of a multi-register value ("big" = most significant
              register first, at the lower address; "little" = least significant first)
Then value * scaling_factor, then the unit conversion to the parameter's canonical unit.
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass

DATA_TYPES: dict[str, tuple[int, str]] = {      # type -> (registers, struct code)
    "uint16": (1, "H"), "int16": (1, "h"),
    "uint32": (2, "I"), "int32": (2, "i"),
    "float32": (2, "f"), "float64": (4, "d"),
}
ORDERS = ("big", "little")


class DecodeError(ValueError):
    """The registers can't give a valid value (wrong count, NaN, overflow marker...)."""


@dataclass(frozen=True)
class Layout:
    data_type: str
    byte_order: str = "big"
    word_order: str = "big"

    @property
    def registers(self) -> int:
        return DATA_TYPES[self.data_type][0]


def _raw_bytes(words: list[int], layout: Layout) -> bytes:
    """Registers as one big-endian byte string (most significant byte first)."""
    if len(words) != layout.registers:
        raise DecodeError(f"{layout.data_type} needs {layout.registers} register(s), got {len(words)}.")
    if any(not 0 <= w <= 0xFFFF for w in words):
        raise DecodeError("Register values must be 0..65535.")
    ordered = list(words) if layout.word_order == "big" else list(reversed(words))
    out = bytearray()
    for word in ordered:
        hi, lo = word >> 8, word & 0xFF
        out += bytes((hi, lo)) if layout.byte_order == "big" else bytes((lo, hi))
    return bytes(out)


def raw_value(words: list[int], layout: Layout) -> float | int:
    """The value as the meter stores it, before scaling."""
    code = DATA_TYPES[layout.data_type][1]
    return struct.unpack(">" + code, _raw_bytes(words, layout))[0]


def decode(words: list[int], layout: Layout, scaling: float = 1.0, unit_factor: float = 1.0,
           overflow_msw: int | None = None, overflow_value: int | None = None) -> float:
    """Engineering value. Raises DecodeError for NaN / infinity / a documented overflow marker."""
    if overflow_msw is not None and layout.registers >= 2:
        msw = words[0] if layout.word_order == "big" else words[-1]
        if msw == overflow_msw:
            raise DecodeError(f"Overflow: most significant word is 0x{overflow_msw:04X} (meter shows EEE).")
    value = raw_value(words, layout)
    if overflow_value is not None and layout.data_type in ("uint32", "int32"):
        unsigned = int.from_bytes(_raw_bytes(words, layout), "big")
        if unsigned == overflow_value:
            raise DecodeError(f"Overflow marker 0x{overflow_value:08X} (meter shows EEE).")
    if isinstance(value, float) and not math.isfinite(value):
        raise DecodeError(f"Not a finite number ({value}).")
    return float(value) * scaling * unit_factor


def encode(value: float, layout: Layout, scaling: float = 1.0, unit_factor: float = 1.0) -> list[int]:
    """The registers a meter would hold for ``value`` (the simulator and the tests use this)."""
    raw = value / (scaling * unit_factor)
    code = DATA_TYPES[layout.data_type][1]
    if code in "HhIi":
        raw = int(round(raw))
    data = struct.pack(">" + code, raw)
    words = []
    for i in range(0, len(data), 2):
        hi, lo = data[i], data[i + 1]
        words.append((hi << 8 | lo) if layout.byte_order == "big" else (lo << 8 | hi))
    return words if layout.word_order == "big" else list(reversed(words))
