"""Serialised access to one instrument (CLAUDE.md rule 12).

Every exchange with a driver goes through :meth:`CommunicationManager.transaction`. A
transaction holds the per-instrument lock for its whole duration, so a multi-command sequence
("set source → read preamble → read data") can't be interleaved with another thread's commands.

On top of the lock there is optional **exclusive ownership**: the test runner claims the
instrument after pausing the live view; while it is claimed, any other owner's transaction raises
:class:`InstrumentBusy` instead of slipping a command in between test steps.

After a communication error inside a transaction, the instrument's error queue is drained (still
under the lock) and attached to the exception. The exception is always re-raised.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from oscilloscope.drivers.base_driver import BaseOscilloscopeDriver
from oscilloscope.drivers.errors import CommunicationError, InstrumentBusy, NotConnected

LOGGER = logging.getLogger(__name__)


class CommunicationManager:
    """Owns the lock of one instrument and hands out the driver inside transactions."""

    def __init__(self, driver: BaseOscilloscopeDriver) -> None:
        self._driver = driver
        self._lock = threading.RLock()
        self._state = threading.Condition(threading.Lock())   # guards _owner
        self._owner: str | None = None

    @property
    def driver(self) -> BaseOscilloscopeDriver:
        """The driver itself. Only use it inside a transaction."""
        return self._driver

    @property
    def owner(self) -> str | None:
        with self._state:
            return self._owner

    # ---- exclusive ownership -------------------------------------------------------------

    def claim(self, owner: str, timeout: float | None = None) -> bool:
        """Take exclusive control for ``owner``. Waits up to ``timeout`` s for another owner to
        release it. Returns False on timeout. Re-claiming by the same owner is allowed."""
        if not owner:
            raise ValueError("owner name is required")
        with self._state:
            ok = self._state.wait_for(lambda: self._owner in (None, owner), timeout=timeout)
            if not ok:
                return False
            self._owner = owner
            return True

    def release(self, owner: str) -> None:
        """Give up exclusive control. Releasing an instrument you don't own is a programming error."""
        with self._state:
            if self._owner != owner:
                raise RuntimeError(f"{owner!r} can't release an instrument owned by {self._owner!r}")
            self._owner = None
            self._state.notify_all()

    # ---- transactions ------------------------------------------------------------------

    @contextmanager
    def transaction(self, owner: str | None = None, timeout: float | None = None,
                    ) -> Iterator[BaseOscilloscopeDriver]:
        """``with comms.transaction(owner) as drv:`` — exclusive use of the driver.

        ``timeout`` (s) bounds the wait for the lock; ``None`` waits indefinitely, ``0`` doesn't
        wait. Raises InstrumentBusy when the lock isn't free in time or another owner holds the
        instrument, and NotConnected when the driver has no open link.
        """
        current = self.owner
        if current is not None and current != owner:
            raise InstrumentBusy(f"Instrument is in use by {current}")
        acquired = self._lock.acquire(timeout=-1 if timeout is None else timeout)
        if not acquired:
            raise InstrumentBusy("Instrument is busy with another request")
        try:
            current = self.owner           # re-check: a claim may have happened while we waited
            if current is not None and current != owner:
                raise InstrumentBusy(f"Instrument is in use by {current}")
            if not self._driver.is_connected:
                raise NotConnected("No instrument connected")
            try:
                yield self._driver
            except CommunicationError as exc:
                exc.instrument_errors.extend(self._drain_errors())
                raise
        finally:
            self._lock.release()

    def call(self, method: str, *args: Any, owner: str | None = None, timeout: float | None = None,
             **kwargs: Any) -> Any:
        """One driver call as its own transaction: ``comms.call("configure_timebase", 1e-3, 0.0)``."""
        with self.transaction(owner=owner, timeout=timeout) as drv:
            return getattr(drv, method)(*args, **kwargs)

    def _drain_errors(self) -> list[str]:
        """Read the instrument error queue after a failure. A failure here is logged, not raised:
        the original error is the one the caller must see."""
        try:
            return self._driver.read_errors()
        except Exception as exc:  # noqa: BLE001 - logged and reported alongside the original error
            LOGGER.warning("Could not read the instrument error queue: %s", exc)
            return [f"(error queue unreadable: {exc})"]
