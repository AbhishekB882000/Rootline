"""The app's one clock [A3-004, A3-005].

Times inside the app are naive local wall-clock times: the decoder, telemetry and views compare
them with each other and with the device's own clock. Files add the PC's UTC offset when they
write a time (``iso``), so a log read on another PC or in another time zone is unambiguous.
"""
from __future__ import annotations

from datetime import datetime

from rootline_common import timeutil


def now() -> datetime:
    """Local wall-clock time, naive (see the module note)."""
    return timeutil.now().replace(tzinfo=None)


def iso(at: datetime) -> str:
    """ISO 8601 with milliseconds and the PC's UTC offset: 2026-12-14T09:30:05.123+05:30."""
    return timeutil.iso(at)
