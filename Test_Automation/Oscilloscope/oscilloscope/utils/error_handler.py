"""One place every caught exception goes through (docs/SAFETY_AND_ERROR_HANDLING.md §2).

``handle`` logs the traceback to the application log, records the error as a session event (if a
session is open), tells the UI, and returns a typed :class:`OscilloscopeError` for the caller to
act on. Nothing is swallowed: the caller still decides what the error means for the test.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from oscilloscope.drivers.errors import CommunicationError, OscilloscopeError
from oscilloscope.models.session import EventCategory, EventLevel

LOGGER = logging.getLogger("oscilloscope")

EventRecorder = Callable[[EventLevel, EventCategory, str, dict[str, Any]], None]
Notifier = Callable[[str, str], None]          # (title, message) shown to the user


class ErrorHandler:
    def __init__(self, record_event: EventRecorder | None = None, notify: Notifier | None = None) -> None:
        self.record_event = record_event
        self.notify = notify

    def handle(self, exc: BaseException, context: str, *, notify_user: bool = True) -> OscilloscopeError:
        """Report ``exc`` everywhere and return it as an OscilloscopeError."""
        typed = exc if isinstance(exc, OscilloscopeError) else OscilloscopeError(f"{type(exc).__name__}: {exc}")
        if typed is not exc:
            typed.__cause__ = exc
        LOGGER.error("%s: %s", context, typed, exc_info=(type(exc), exc, exc.__traceback__))
        category = EventCategory.COMM_ERROR if isinstance(exc, CommunicationError) else EventCategory.ERROR
        if self.record_event is not None:
            try:
                self.record_event(EventLevel.ERROR, category, f"{context}: {typed}",
                                  {"type": type(exc).__name__, "instrument_errors": typed.instrument_errors})
            except Exception:  # noqa: BLE001 - recording failed; the application log above still has it
                LOGGER.exception("Could not record the error in the session log")
        if notify_user and self.notify is not None:
            try:
                self.notify(context, str(typed))
            except Exception:  # noqa: BLE001 - UI notification failed; already logged
                LOGGER.exception("Could not show the error to the user")
        return typed
