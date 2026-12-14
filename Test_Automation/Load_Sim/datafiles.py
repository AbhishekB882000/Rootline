"""CSV data files for long runs: test sequences and free recording, in the Rootline session
folder (logfile.folder()).

  * split into parts of MAX_ROWS rows (name_001.csv, name_002.csv, ...), so every
    part opens in Excel (limit 1,048,576 rows): a 48 h test logging every 0.2 s is
    ~860,000 rows;
  * flushed every row, so a crash or power cut loses at most the last row;
  * writing pauses (rows counted as skipped) while the disk has less than
    logfile.MIN_FREE_BYTES free, and resumes by itself;
  * a part is created new ("x"), never written over; a failed write is counted (write_errors,
    last_error), marks the session failed (logfile.write_failed) and the part is reopened at
    most once a minute [B3-001].
"""
from __future__ import annotations

import csv
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, TextIO

import logfile

MAX_ROWS = 500_000
DISK_CHECK_EVERY_S = 30.0
REOPEN_EVERY_S = 60.0


def unique_stem(folder: Path, base: str) -> str:
    """``base``, or ``base_2``, ``base_3``... so a second run in the same session folder never
    writes into the first one's files."""
    folder = Path(folder)
    try:
        names = [p.name for p in folder.iterdir()] if folder.is_dir() else []
    except OSError:
        names = []
    n = 1
    while True:
        stem = base if n == 1 else f"{base}_{n}"
        if not any(name == stem or name.startswith(stem + "_") or name.startswith(stem + ".") for name in names):
            return stem
        n += 1


class RotatingCsv:
    def __init__(self, folder: Path, stem: str, header: List[str], max_rows: Optional[int] = None,
                 resume: Optional[Dict[str, Any]] = None) -> None:
        # `resume` (from state(), after a restart): go on with the next part of the same series
        # read MAX_ROWS now, not when the module loaded, so a changed setting applies
        self.folder, self.stem, self.header = Path(folder), stem, list(header)
        self.max_rows = max_rows if max_rows is not None else MAX_ROWS
        self.part = 0
        self.rows = 0               # in the current part
        self.total_rows = 0
        self.skipped_rows = 0       # while the disk was low
        self.paths: List[str] = []
        self.write_errors = 0
        self.last_error = ""
        self._retry_at = 0.0
        self._f: Optional[TextIO] = None
        self._w: Any = None
        self._low_disk = False
        self._next_disk_check = 0.0
        if resume:
            self.part = int(resume["part"])
            self.total_rows, self.skipped_rows = int(resume["total_rows"]), int(resume["skipped_rows"])
            self.paths = [str(p) for p in resume["paths"]]
            while (self.folder / f"{stem}_{self.part + 1:03d}.csv").exists():    # never overwrite data
                self.part += 1
                self.paths.append(str(self.folder / f"{stem}_{self.part:03d}.csv"))
        self._open_next()

    def state(self) -> Dict[str, Any]:
        return {"folder": str(self.folder), "stem": self.stem, "part": self.part, "paths": list(self.paths),
                "total_rows": self.total_rows, "skipped_rows": self.skipped_rows}

    @property
    def path(self) -> str:
        return self.paths[-1] if self.paths else ""

    @property
    def low_disk(self) -> bool:
        return self._low_disk

    @property
    def failing(self) -> bool:
        """Writes are failing now (the file is closed until the next reopen attempt)."""
        return self._f is None and self.write_errors > 0

    def _open_next(self) -> None:
        self.close()
        self.part += 1
        self.folder.mkdir(parents=True, exist_ok=True)
        p = self.folder / f"{self.stem}_{self.part:03d}.csv"
        self._f = open(p, "x", newline="", encoding="utf-8")      # new: never over existing data
        self._w = csv.writer(self._f)
        self._w.writerow(self.header)
        self._f.flush()
        self.rows = 0
        self.paths.append(str(p))

    def _failed(self, exc: OSError) -> None:
        self.write_errors += 1
        self.last_error = exc.strerror or str(exc)
        logfile.write_failed(f"{self.stem} CSV", exc)
        if self._f is not None:
            try:
                self._f.close()
            except OSError:
                pass  # reviewed: the handle is already broken; the failure is counted above
        self._f = self._w = None
        self._retry_at = time.monotonic() + REOPEN_EVERY_S

    def _reopen(self) -> bool:
        """After a write error: the same part again ("a": a file this run created), once a minute."""
        if time.monotonic() < self._retry_at:
            return False
        self._retry_at = time.monotonic() + REOPEN_EVERY_S
        try:
            if not self.paths:
                self._open_next()
            else:
                self._f = open(self.paths[-1], "a", newline="", encoding="utf-8")
                self._w = csv.writer(self._f)
        except OSError as exc:
            self._failed(exc)
            return False
        return True

    def write(self, row: List[Any]) -> bool:
        now = time.monotonic()
        if now >= self._next_disk_check:
            self._next_disk_check = now + DISK_CHECK_EVERY_S
            try:
                self._low_disk = shutil.disk_usage(self.folder).free < logfile.MIN_FREE_BYTES
            except OSError:
                pass  # reviewed: free space unknown for now; a real write error is caught below
        if self._low_disk:
            self.skipped_rows += 1
            return False
        if self._f is None and not self._reopen():              # failing: the row is lost and counted
            self.write_errors += 1
            logfile.write_lost(f"{self.stem} CSV")
            return False
        try:
            if self.rows >= self.max_rows:
                self._open_next()
            self._w.writerow(row)
            self._f.flush()
        except OSError as exc:
            self._failed(exc)
            return False
        self.rows += 1
        self.total_rows += 1
        logfile.write_ok(f"{self.stem} CSV")
        return True

    def close(self) -> None:
        if self._f is not None:
            try:
                self._f.close()
            except OSError as exc:
                self.write_errors += 1
                self.last_error = exc.strerror or str(exc)
                logfile.write_failed(f"{self.stem} CSV", exc)
        self._f = None
