"""Split the incoming byte stream into text lines.

The firmware ends lines with LF, CR LF, or (rarely) LF CR. Bytes arrive in arbitrary
chunks, so a partial line is buffered until its terminator arrives. Each line keeps the
time its first byte was received.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Line:
    text: str  # without the terminator; control characters shown as <XX>
    received: datetime  # when the first byte of the line arrived
    complete: bool = True  # False: flushed without a terminator (disconnect, too long)


def to_text(data: bytes) -> str:
    """Printable text; control bytes other than TAB become ``<XX>`` (CR is dropped by the framer)."""
    out = []
    for byte in data:
        if byte == 0x09 or 0x20 <= byte < 0x7F:
            out.append(chr(byte))
        else:
            out.append(f"<{byte:02X}>")
    return "".join(out)


class LineFramer:
    def __init__(self, max_line_bytes: int) -> None:
        self._max = max_line_bytes
        self._buffer = bytearray()
        self._started: datetime | None = None

    @property
    def pending(self) -> bool:
        return bool(self._buffer)

    def feed(self, data: bytes, received: datetime) -> list[Line]:
        lines: list[Line] = []
        for byte in data:
            if byte == 0x0A:  # LF ends the line
                lines.append(self._take(received, complete=True))
                continue
            if byte == 0x0D:  # CR is only a terminator companion
                continue
            if not self._buffer:
                self._started = received
            self._buffer.append(byte)
            if len(self._buffer) >= self._max:
                lines.append(self._take(received, complete=False))
        return [line for line in lines if line.text or not line.complete]

    def flush(self, now: datetime) -> Line | None:
        """Return the unterminated rest (e.g. on disconnect), if any."""
        if not self._buffer:
            return None
        return self._take(now, complete=False)

    def _take(self, now: datetime, *, complete: bool) -> Line:
        line = Line(to_text(bytes(self._buffer)), self._started or now, complete)
        self._buffer.clear()
        self._started = None
        return line
