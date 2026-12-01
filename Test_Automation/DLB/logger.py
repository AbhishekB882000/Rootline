"""TXT / CSV traffic logger with a background writer thread. See MD_Files/LOGGING.md."""
from __future__ import annotations

import csv
import json
import os
import queue
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

_STOP = object()


def _hex(data) -> str:
    return " ".join(f"{b:02X}" for b in data)


class DataLogger:
    def __init__(self):
        self.is_logging = False
        self.entry_count = 0
        self.error_count = 0
        self.last_error = ""
        self._queue: queue.Queue = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._file = None
        self._csv = None
        self._path: Optional[Path] = None

    def start(self, folder, filename, fmt="TXT") -> bool:
        if self.is_logging:
            return True
        self.last_error = ""
        extension = "csv" if fmt == "CSV" else "txt"
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        folder = Path(folder)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            self._path = self._unique_path(folder, f"{filename}_{stamp}", extension)
            self._file = open(self._path, "x", encoding="utf-8", newline="")
        except OSError as exc:
            self.last_error = str(exc)
            self.error_count += 1
            return False
        self._csv = None
        if fmt == "CSV":
            self._csv = csv.writer(self._file)
            self._csv.writerow(["Timestamp", "Direction", "HEX", "Packet Name", "Decoded"])
        else:
            self._file.write(f"# DLB Monitor Log — started {datetime.now().isoformat(timespec='seconds')}\n")
            self._file.write("# Format: Timestamp  [DIR]  HEX_bytes  PacketName  field=value ...\n\n")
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
        return self._path.name if self._path else ""

    def log_path(self) -> Optional[Path]:
        return self._path

    @staticmethod
    def open_log_folder(folder) -> None:
        Path(folder).mkdir(parents=True, exist_ok=True)
        os.startfile(str(folder))

    @staticmethod
    def _unique_path(folder: Path, stem: str, extension: str) -> Path:
        path = folder / f"{stem}.{extension}"
        suffix = 1
        while path.exists():
            path = folder / f"{stem}_{suffix}.{extension}"
            suffix += 1
        return path

    def _write(self, entry) -> None:
        ts, direction, raw, name, decoded = entry
        if self._csv:
            self._csv.writerow([ts, direction, _hex(raw), name, json.dumps(decoded)])
            return
        line = f"{ts}  [{direction}]  {_hex(raw)}"
        if name:
            line += f"  |  {name}"
        if decoded:
            line += "  |  " + "  ".join(f"{k}={v}" for k, v in decoded.items())
        self._file.write(line + "\n")

    def _writer_loop(self) -> None:
        while True:
            entry = self._queue.get()
            if entry is _STOP:
                break
            try:
                self._write(entry)
                self.entry_count += 1
                if self._queue.empty():
                    self._file.flush()
            except (OSError, ValueError) as exc:
                self.error_count += 1
                self.last_error = str(exc)
        try:
            self._file.close()
        except OSError as exc:
            self.error_count += 1
            self.last_error = str(exc)
