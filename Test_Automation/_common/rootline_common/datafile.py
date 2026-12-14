"""A data file inside a session that never fails silently [B3-001, B3-004].

``SessionFile`` keeps one line-buffered handle per file, created with ``"x"`` (never overwrites).
A failed write is counted (``write_errors``, ``last_error``, ``since``), logged, and marks the
session failed (first time only). The handle is then closed and reopened in append mode at most
once a minute; writes in between are lost AND counted. Tools show ``status()`` in their UI as
"LOGGING FAILED: <reason>".
"""
from __future__ import annotations

import csv
import io
import logging
import threading
import time
from typing import Any, Callable, Iterable

from . import timeutil

log = logging.getLogger("rootline.datafile")

REOPEN_EVERY_S = 60.0


class SessionFile:
    def __init__(self, session: Any, name: str, *, encoding: str = "utf-8",
                 header: str | Iterable[Any] | None = None,
                 on_error: Callable[["SessionFile"], None] | None = None) -> None:
        """Create ``name`` in ``session`` (OSError if it can't be created: the caller reports it).
        ``header``: a text line, or a sequence written as a CSV row."""
        self.session = session
        self.path = session.path(name)
        self.encoding = encoding
        self.on_error = on_error
        self.write_errors = 0
        self.last_error: str | None = None
        self.since: str | None = None          # start of the current failure (ISO), None when writing
        self.closed = False
        self._lock = threading.Lock()
        self._last_try = 0.0
        self._fh: Any = None
        self._open("x")
        if header is not None:
            if isinstance(header, str):
                self.write(header if header.endswith("\n") else header + "\n")
            else:
                self.write_row(header)

    # newline="": text is written exactly as given (CSV rows end in \r\n, log lines in \n)
    def _open(self, mode: str) -> None:
        self._fh = open(self.path, mode, encoding=self.encoding, newline="", buffering=1)

    @property
    def failing(self) -> bool:
        return self._fh is None and not self.closed

    def write(self, text: str) -> bool:
        """Write and flush. False when the text could not be written (it is counted)."""
        with self._lock:
            if self.closed:
                raise ValueError(f"{self.path.name} is closed")
            if self._fh is None and not self._reopen():
                self.write_errors += 1
                return False
            try:
                self._fh.write(text)
                self._fh.flush()
            except OSError as exc:
                self._fail(exc)
                return False
            if self.since is not None:
                log.warning("%s: writing again after errors since %s (%d write errors)",
                            self.path, self.since, self.write_errors)
                self.since = None
            return True

    def write_line(self, line: str) -> bool:
        return self.write(line + "\n")

    def write_row(self, row: Iterable[Any]) -> bool:
        buf = io.StringIO()
        csv.writer(buf).writerow(list(row))
        return self.write(buf.getvalue())

    def _fail(self, exc: OSError) -> None:
        self.write_errors += 1
        reason = exc.strerror or str(exc) or exc.__class__.__name__
        self.last_error = reason
        first = self.since is None
        if first:
            self.since = timeutil.iso(timeutil.now())
        log.error("LOGGING FAILED: %s: %s", self.path, reason)
        try:
            self.session.mark_failed(f"log write error: {reason}")
        except OSError as exc2:             # session.json is on the same failing drive
            log.error("could not record the failure in session.json: %s", exc2)
        try:
            self._fh.close()
        except OSError:
            pass  # reviewed: the handle is already broken; the failure is counted and logged above
        self._fh = None
        self._last_try = time.monotonic()
        if first and self.on_error:
            try:
                self.on_error(self)
            except Exception:
                log.exception("on_error callback failed")

    def _reopen(self) -> bool:
        if time.monotonic() - self._last_try < REOPEN_EVERY_S:
            return False
        self._last_try = time.monotonic()
        try:
            self._open("a")                 # the file this session created
        except OSError as exc:
            self.last_error = exc.strerror or str(exc)
            log.error("LOGGING FAILED: %s still can't be opened: %s", self.path, self.last_error)
            return False
        log.warning("%s reopened", self.path)
        return True

    def status(self) -> dict[str, Any]:
        return {"path": str(self.path), "write_errors": self.write_errors, "last_error": self.last_error,
                "since": self.since, "failing": self.failing}

    def close(self) -> None:
        with self._lock:
            if self.closed:
                return
            self.closed = True
            if self._fh is not None:
                try:
                    self._fh.close()
                except OSError as exc:
                    self.write_errors += 1
                    self.last_error = exc.strerror or str(exc)
                    log.error("LOGGING FAILED: closing %s: %s", self.path, self.last_error)
                self._fh = None

    def __enter__(self) -> "SessionFile":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
