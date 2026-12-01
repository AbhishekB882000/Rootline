"""IEEE 488.2 helpers: definite/indefinite-length binary blocks and error-queue replies."""
from __future__ import annotations

import re

from oscilloscope.drivers.errors import InvalidResponse

_ERROR_RE = re.compile(r"^\s*([+-]?\d+)\s*,\s*\"?(.*?)\"?\s*$", re.S)


def parse_block(data: bytes) -> bytes:
    """Payload of an IEEE 488.2 block (``#<n><len><payload>`` or ``#0<payload>\\n``).

    Leading bytes before ``#`` (some scopes echo a header such as ``C1:WF DAT2,``) are skipped;
    a trailing ``\\n`` after a definite-length block is ignored.
    """
    start = data.find(b"#")
    if start < 0 or start + 2 > len(data):
        raise InvalidResponse(f"No IEEE 488.2 block in {len(data)} bytes: {data[:20]!r}")
    digits_char = data[start + 1:start + 2]
    if not digits_char.isdigit():
        raise InvalidResponse(f"Bad block header {data[start:start + 12]!r}")
    digits = int(digits_char)
    if digits == 0:                                   # indefinite length, ends with newline
        payload = data[start + 2:]
        return payload[:-1] if payload.endswith(b"\n") else payload
    header_end = start + 2 + digits
    length_text = data[start + 2:header_end]
    if len(length_text) != digits or not length_text.isdigit():
        raise InvalidResponse(f"Bad block length field {length_text!r}")
    length = int(length_text)
    payload = data[header_end:header_end + length]
    if len(payload) != length:
        raise InvalidResponse(f"Block truncated: expected {length} bytes, got {len(payload)}")
    return payload


def block_header(length: int) -> bytes:
    """Definite-length header for ``length`` bytes (used by tests and the simulator)."""
    digits = str(length)
    return f"#{len(digits)}{digits}".encode()


def parse_error(reply: str) -> tuple[int, str]:
    """``-113,"Undefined header"`` → (-113, 'Undefined header'). Raises InvalidResponse."""
    match = _ERROR_RE.match(reply)
    if not match:
        raise InvalidResponse(f"Unexpected error-queue reply {reply!r}")
    return int(match.group(1)), match.group(2).strip()
