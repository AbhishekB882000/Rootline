"""Session identity, lifecycle and events (docs/SESSION_LOGGING_AND_REPORTS.md)."""
from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any

from rootline_common import timeutil

SESSION_ID_RE = re.compile(r"^OSC-\d{8}-\d{6}-[0-9A-F]{4}$")


class SessionStatus(str, Enum):
    NEW = "NEW"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    STOPPED = "STOPPED"
    ABORTED = "ABORTED"
    RECOVERED = "RECOVERED"

    @property
    def is_final(self) -> bool:
        return self in (SessionStatus.COMPLETED, SessionStatus.STOPPED, SessionStatus.ABORTED,
                        SessionStatus.RECOVERED)


# NEW → RUNNING ⇄ PAUSED → COMPLETED | STOPPED | ABORTED ; any open session → RECOVERED after a crash
ALLOWED_TRANSITIONS: dict[SessionStatus, frozenset[SessionStatus]] = {
    SessionStatus.NEW: frozenset({SessionStatus.RUNNING, SessionStatus.STOPPED, SessionStatus.ABORTED}),
    SessionStatus.RUNNING: frozenset({SessionStatus.PAUSED, SessionStatus.COMPLETED, SessionStatus.STOPPED,
                                      SessionStatus.ABORTED}),
    SessionStatus.PAUSED: frozenset({SessionStatus.RUNNING, SessionStatus.STOPPED, SessionStatus.ABORTED}),
    SessionStatus.COMPLETED: frozenset(),
    SessionStatus.STOPPED: frozenset(),
    SessionStatus.ABORTED: frozenset(),
    SessionStatus.RECOVERED: frozenset(),
}


class SessionOrigin(str, Enum):
    HARDWARE = "HARDWARE"
    SIMULATED = "SIMULATED"
    MIXED = "MIXED"


class EventLevel(str, Enum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


class EventCategory(str, Enum):
    CONNECT = "CONNECT"
    DISCONNECT = "DISCONNECT"
    CONFIG_CHANGE = "CONFIG_CHANGE"
    ACQ_START = "ACQ_START"
    ACQ_STOP = "ACQ_STOP"
    CAPTURE = "CAPTURE"
    TEST_START = "TEST_START"
    TEST_END = "TEST_END"
    TEST_FAIL = "TEST_FAIL"
    COMM_ERROR = "COMM_ERROR"
    USER_ACTION = "USER_ACTION"
    WARNING = "WARNING"
    ERROR = "ERROR"
    RECOVERY = "RECOVERY"


def now() -> datetime:
    """Local time with its UTC offset (event timestamps must carry the timezone)."""
    return timeutil.now()


def iso(moment: datetime) -> str:
    """ISO 8601 with milliseconds and timezone."""
    if moment.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return moment.isoformat(timespec="milliseconds")


def new_session_id(moment: datetime | None = None) -> str:
    """``OSC-YYYYMMDD-HHMMSS-<4 hex>``: unique and sortable by start time."""
    moment = moment or now()
    return f"OSC-{moment:%Y%m%d-%H%M%S}-{secrets.token_hex(2).upper()}"


@dataclass(frozen=True)
class SessionEvent:
    level: EventLevel
    category: EventCategory
    message: str
    timestamp: datetime = field(default_factory=now)
    data: dict[str, Any] = field(default_factory=dict, hash=False)

    def __post_init__(self) -> None:
        if not self.message:
            raise ValueError("an event needs a message")
        iso(self.timestamp)   # rejects naive timestamps
