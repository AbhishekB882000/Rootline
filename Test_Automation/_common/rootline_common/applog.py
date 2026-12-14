"""Application log (errors, debug), separate from test data [B3-003]:
%LOCALAPPDATA%\\Rootline\\Logs\\<TOOL>.log, 5 MB x 5, plus the console."""
from __future__ import annotations

import datetime as _dt
import logging
import logging.handlers
import sys

from . import paths

FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
_configured: set[str] = set()


class IsoFormatter(logging.Formatter):
    """ISO 8601 time with the UTC offset (2026-12-14T09:30:05.123+05:30)."""

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:  # noqa: N802
        return _dt.datetime.fromtimestamp(record.created).astimezone().isoformat(timespec="milliseconds")


def log_file(tool_code: str) -> str:
    return str(paths.user_log_dir() / f"{tool_code}.log")


def setup(tool_code: str, level: int = logging.INFO, console: bool = True) -> logging.Logger:
    """Idempotent. Attaches to the root logger so every module's logging.getLogger(__name__) lands
    in the file."""
    root = logging.getLogger()
    if tool_code not in _configured:
        d = paths.user_log_dir()
        d.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(d / f"{tool_code}.log", maxBytes=5 * 1024 * 1024,
                                                  backupCount=5, encoding="utf-8")
        fh.setFormatter(IsoFormatter(FORMAT))
        root.addHandler(fh)
        if console and not any(isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler)
                               for h in root.handlers):
            ch = logging.StreamHandler(sys.stderr)
            ch.setFormatter(IsoFormatter(FORMAT))
            root.addHandler(ch)
        if root.level == logging.NOTSET or root.level > level:
            root.setLevel(level)
        _configured.add(tool_code)
    return logging.getLogger(tool_code)
