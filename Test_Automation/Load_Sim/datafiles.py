"""CSV data files for long runs: test sequences (logs/tests/) and free recording
(logs/data/), under the log folder the operator chose.

  * split into parts of MAX_ROWS rows (name_001.csv, name_002.csv, ...), so every
    part opens in Excel (limit 1,048,576 rows): a 48 h test logging every 0.2 s is
    ~860,000 rows;
  * flushed every row, so a crash or power cut loses at most the last row;
  * writing pauses (rows counted as skipped) while the disk has less than
    logfile.MIN_FREE_BYTES free, and resumes by itself.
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

    def _open_next(self) -> None:
        self.close()
        self.part += 1
        self.folder.mkdir(parents=True, exist_ok=True)
        p = self.folder / f"{self.stem}_{self.part:03d}.csv"
        self._f = open(p, "w", newline="", encoding="utf-8")
        self._w = csv.writer(self._f)
        self._w.writerow(self.header)
        self._f.flush()
        self.rows = 0
        self.paths.append(str(p))

    def write(self, row: List[Any]) -> bool:
        now = time.monotonic()
        if now >= self._next_disk_check:
            self._next_disk_check = now + DISK_CHECK_EVERY_S
            try:
                self._low_disk = shutil.disk_usage(self.folder).free < logfile.MIN_FREE_BYTES
            except OSError:
                pass
        if self._low_disk:
            self.skipped_rows += 1
            return False
        if self.rows >= self.max_rows or self._f is None:      # None: the last part could not be opened
            self._open_next()
        self._w.writerow(row)
        self._f.flush()
        self.rows += 1
        self.total_rows += 1
        return True

    def close(self) -> None:
        if self._f is not None:
            try:
                self._f.close()
            except OSError:
                pass
        self._f = None
