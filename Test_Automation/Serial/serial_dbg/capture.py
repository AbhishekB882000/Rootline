"""Session log on disk: timestamped lines (.log) plus the exact received bytes (.raw).

Both files are new files in the Rootline session folder (opened with "x": nothing is ever
overwritten or appended to an older log). Each line starts with the PC time, ISO 8601 with the
UTC offset: ``2026-12-14T09:30:05.123+05:30 [RX] - text`` [A3-005]."""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, TextIO

from . import clock
from .decode.framer import Line

logger = logging.getLogger(__name__)


def stamp(at: datetime) -> str:
    """2026-12-14T09:30:05.123+05:30 (replay also reads the older Docklight layout)."""
    return clock.iso(at)


def raw_path_for(path: Path) -> Path:
    return path.with_suffix(".raw")


class CaptureError(OSError):
    """Writing failed; the capture has been stopped."""


class CaptureLog:
    def __init__(self) -> None:
        self._text: TextIO | None = None
        self._raw: BinaryIO | None = None
        self.path: Path | None = None
        self.lines = 0
        self.bytes = 0

    @property
    def active(self) -> bool:
        return self._text is not None

    def start(self, path: Path) -> None:
        """Create ``path`` and its ``.raw`` companion (new files only). Raises OSError."""
        self.stop()
        path.parent.mkdir(parents=True, exist_ok=True)
        text = path.open("x", encoding="utf-8", newline="\n")
        try:
            raw = raw_path_for(path).open("xb")
        except OSError:
            text.close()
            raise
        self._text, self._raw, self.path = text, raw, path
        self.lines = self.bytes = 0

    def stop(self) -> None:
        for handle in (self._text, self._raw):
            if handle is not None:
                try:
                    handle.close()
                except OSError as exc:
                    logger.warning("Closing the capture failed: %s", exc)
        self._text = self._raw = None

    def write_raw(self, data: bytes) -> None:
        if self._raw is None:
            return
        try:
            self._raw.write(data)
            self._raw.flush()
        except OSError as exc:
            self._failed(exc)
        self.bytes += len(data)

    def write_line(self, line: Line) -> None:
        if self._text is None:
            return
        suffix = "" if line.complete else "  <incomplete>"
        self._write_text(f"{stamp(line.received)} [RX] - {line.text}{suffix}\n")
        self.lines += 1

    def write_note(self, text: str, at: datetime) -> None:
        """Session event (connect, disconnect, ...), marked [--] so replay skips it."""
        self._write_text(f"{stamp(at)} [--] - {text}\n")

    def _write_text(self, text: str) -> None:
        if self._text is None:
            return
        try:
            self._text.write(text)
            self._text.flush()
        except OSError as exc:
            self._failed(exc)

    def _failed(self, exc: OSError) -> None:
        logger.error("Writing the capture failed: %s", exc)
        self.stop()
        raise CaptureError(f"Logging stopped - could not write the log file: {exc}") from exc
