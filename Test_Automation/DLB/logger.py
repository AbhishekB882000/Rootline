"""TXT / CSV traffic logger with a background writer thread. See MD_Files/LOGGING.md.

The file is ``{stem}.txt`` / ``{stem}.csv`` (plus ``_<label>``) in the logging run's Rootline
session folder. Writes go through ``SessionFile``: a failed write is counted, shown as LOGGING
FAILED, marks the session failed and is retried once a minute [B3-001]."""
from __future__ import annotations

import json
import queue
import threading
from pathlib import Path
from typing import Any, Optional

from rootline_common import naming, timeutil
from rootline_common.datafile import SessionFile

_STOP = object()
CSV_HEADER = ["Timestamp", "Direction", "HEX", "Packet Name", "Decoded"]


def _hex(data) -> str:
    return " ".join(f"{b:02X}" for b in data)


class DataLogger:
    def __init__(self):
        self.is_logging = False
        self.entry_count = 0
        self._start_error = ""
        self._queue: queue.Queue = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._out: Optional[SessionFile] = None
        self._csv = False

    @property
    def error_count(self) -> int:
        return self._out.write_errors if self._out else 0

    @property
    def last_error(self) -> str:
        return (self._out.last_error if self._out else None) or self._start_error

    def failure(self) -> str:
        """'LOGGING FAILED: ...' while writes are failing or have failed in this run, else ''."""
        out = self._out
        if out is None or not out.write_errors:
            return ""
        state = "writes are failing" if out.failing else "some lines were lost"
        return (f"LOGGING FAILED: {out.last_error} ({out.write_errors} write error(s) since {out.since or '-'}; "
                f"{state}). The session is marked failed.")

    def start(self, session: Any, fmt: str = "TXT", label: str = "") -> bool:
        """Create the log in ``session`` (a rootline_common Session). False: see last_error."""
        if self.is_logging:
            return True
        self._start_error = ""
        extension = "csv" if fmt == "CSV" else "txt"
        tag = naming.safe_part(label)
        name = f"{session.stem}_{tag}.{extension}" if tag else f"{session.stem}.{extension}"
        self._csv = fmt == "CSV"
        header = CSV_HEADER if self._csv else (
            # the session's start time: the same clock read as the folder and file name [A3-004]
            f"# DLB Monitor Log — started {timeutil.iso(session.start_time)}\n"
            "# Format: Timestamp  [DIR]  HEX_bytes  PacketName  field=value ...\n")
        try:
            self._out = SessionFile(session, name, header=header)
        except OSError as exc:
            self._start_error = exc.strerror or str(exc)
            return False
        if not self._csv:
            self._out.write("\n")
        self.entry_count = 0
        self._queue = queue.Queue()
        self.is_logging = True
        self._thread = threading.Thread(target=self._writer_loop, name="data-logger", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        if not self.is_logging:
            return
        self.is_logging = False
        self._queue.put(_STOP)
        if self._thread:
            self._thread.join(timeout=5)
        self._thread = None

    def log_raw(self, timestamp, direction, raw_bytes, packet_name="", decoded=None) -> None:
        if not self.is_logging:
            return
        self._queue.put((timestamp, direction, bytes(raw_bytes), packet_name, decoded or {}))

    def log_filename(self) -> str:
        return self._out.path.name if self._out else ""

    def log_path(self) -> Optional[Path]:
        return self._out.path if self._out else None

    def _write(self, entry) -> bool:
        ts, direction, raw, name, decoded = entry
        if self._csv:
            return self._out.write_row([ts, direction, _hex(raw), name, json.dumps(decoded)])
        line = f"{ts}  [{direction}]  {_hex(raw)}"
        if name:
            line += f"  |  {name}"
        if decoded:
            line += "  |  " + "  ".join(f"{k}={v}" for k, v in decoded.items())
        return self._out.write_line(line)

    def _writer_loop(self) -> None:
        while True:
            entry = self._queue.get()
            if entry is _STOP:
                break
            if self._write(entry):          # a failed write is counted by SessionFile
                self.entry_count += 1
        self._out.close()
