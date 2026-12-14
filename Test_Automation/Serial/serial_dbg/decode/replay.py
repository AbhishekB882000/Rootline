"""Read a saved log back as received chunks, to replay it through the decoder.

Understands:
- this app's capture (``2026-12-14T09:30:05.123+05:30 [RX] - text``, one line per entry; logs
  saved before Rootline 1.0 use the Docklight layout below),
- Docklight ASCII logs (``02-11-2026 10:53:11.267 [RX] - text``; control bytes written as ``<CR>``, ``<LF>``; a chunk can
  continue on following lines without a prefix),
- plain text logs straight from the device (one line per entry, no timestamps).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

_PREFIX = re.compile(r"^(?P<stamp>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}(?:[+-]\d{2}:\d{2}|Z)?"
                     r"|\d{2}[-/.]\d{2}[-/.]\d{4} \d{2}:\d{2}:\d{2}[.,]\d{3}) \[(?P<dir>[A-Z]{2}|--)\] - ?"
                     r"(?P<rest>.*)$")
_MARKER = re.compile(r"<(CR|LF|TAB|NUL|[0-9A-Fa-f]{2})>")
_NAMED = {"CR": b"\r", "LF": b"\n", "TAB": b"\t", "NUL": b"\x00"}
_INCOMPLETE = "  <incomplete>"


@dataclass(frozen=True)
class Chunk:
    data: bytes
    at: datetime | None  # time in the log, if it has one


def _parse_stamp(text: str) -> datetime | None:
    """The logged wall-clock time (naive), from either layout."""
    if "T" in text:
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            return None
    normalised = re.sub(r"[/.]", "-", text[:10]) + text[10:].replace(",", ".")
    try:
        return datetime.strptime(normalised, "%d-%m-%Y %H:%M:%S.%f")
    except ValueError:
        return None


def _decode(text: str) -> tuple[bytes, bool]:
    """Bytes of a logged payload, and whether it carried explicit <CR>/<LF> markers."""
    has_markers = False
    out = bytearray()
    end = 0
    for match in _MARKER.finditer(text):
        out += text[end:match.start()].encode("latin-1", "replace")
        token = match.group(1)
        named = _NAMED.get(token.upper())
        out += named if named is not None else bytes([int(token, 16)])
        if token.upper() in ("CR", "LF"):
            has_markers = True
        end = match.end()
    out += text[end:].encode("latin-1", "replace")
    return bytes(out), has_markers


def read_log(path: Path) -> list[Chunk]:
    """All received chunks of a log file. Raises OSError."""
    chunks: list[Chunk] = []
    last_at: datetime | None = None
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for raw_line in handle:
            line = raw_line.rstrip("\r\n")
            prefix = _PREFIX.match(line)
            if prefix:
                if prefix.group("dir") != "RX":  # TX, or this app's [--] session notes
                    continue
                last_at = _parse_stamp(prefix.group("stamp")) or last_at
                line = prefix.group("rest")
                if line.endswith(_INCOMPLETE):
                    line = line[: -len(_INCOMPLETE)]
            elif not line:
                continue
            data, has_markers = _decode(line)
            if not has_markers:
                data += b"\n"
            chunks.append(Chunk(data, last_at))
    return chunks
