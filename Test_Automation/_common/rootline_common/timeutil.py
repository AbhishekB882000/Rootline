"""The only place that reads the clock for stored data (file names, session.json, log lines).

Times are aware and local (they carry the UTC offset), so files from different PCs and timezones
can be ordered [A3-004, A3-005]."""
from __future__ import annotations

import datetime as _dt


def now() -> _dt.datetime:
    """Current local time, timezone-aware."""
    return _dt.datetime.now().astimezone()


def iso(dt: _dt.datetime) -> str:
    """ISO 8601 with milliseconds and offset, e.g. 2026-12-14T09:30:05.123+05:30."""
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.isoformat(timespec="milliseconds")


def utc_offset_tag(dt: _dt.datetime) -> str:
    """'UTC+0530' / 'UTC-0400' / 'UTC+0000' (file-name safe: no ':')."""
    if dt.tzinfo is None:
        dt = dt.astimezone()
    off = dt.strftime("%z") or "+0000"
    return f"UTC{off[:5]}"
