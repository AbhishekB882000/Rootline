"""Convert between terminal text and raw bytes (pure functions)."""
from __future__ import annotations

import re

_HEX_SEPARATORS = re.compile(r"[\s,:;-]+|0x", re.IGNORECASE)
_HEX_TEXT = re.compile(rb"(?:[0-9A-F]{2})+")


def parse_hex(text: str) -> bytes:
    """Parse ``"AA 55 0x01,02"``-style input. Raises ValueError with a readable message."""
    digits = _HEX_SEPARATORS.sub("", text)
    if not digits:
        return b""
    if len(digits) % 2:
        raise ValueError("Hex input needs an even number of digits (two per byte).")
    try:
        return bytes.fromhex(digits)
    except ValueError:
        raise ValueError("Hex input may only contain 0-9, A-F and separators.") from None


def to_hex(data: bytes) -> str:
    return data.hex(" ").upper()


def from_hex_text(data: bytes) -> bytes:
    """Undo a reply sent as hex text: ``b"10AC5200"`` -> ``10 AC 52 00``.

    Chargers send replies either as raw bytes (seen on 35.39.x) or as text (seen on
    35.32.x). A raw reply starts ``10 AC`` or ``00 CC``, which is never hex text, so it
    comes back unchanged, as does anything else that isn't whole hex digit pairs.
    """
    return bytes.fromhex(data.decode("ascii")) if _HEX_TEXT.fullmatch(data) else data


def is_text(data: bytes) -> bool:
    """True if ``data`` is UTF-8 made of printable characters and line breaks/tabs."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return all(ch in "\r\n\t" or (ord(ch) >= 32 and ord(ch) != 127) for ch in text)


def to_text(data: bytes) -> str:
    """Decode for display: UTF-8, trailing line breaks dropped, other control bytes as \\xNN."""
    text = data.decode("utf-8", errors="replace").rstrip("\r\n")
    out: list[str] = []
    for ch in text:
        if ch in "\r\n" or ch == "\t" or ord(ch) >= 32:
            out.append(ch)
        else:
            out.append(f"\\x{ord(ch):02X}")
    return "".join(out).replace("\r\n", "\n").replace("\r", "\n")
