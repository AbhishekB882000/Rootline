"""Connect, monitor and recover one instrument (docs/ARCHITECTURE.md §4).

* ``connect`` → ``identify`` → ``detect_capabilities`` → state CONNECTED.
* A heartbeat (``driver.ping()``) runs on its own thread while the instrument is idle: it never
  waits for the lock and never interrupts an exclusive owner.
* On a communication error: state DEGRADED, retry with backoff (0.5 s, 1 s, 2 s by default), then
  re-identify. A different serial number refuses to continue (IdentityMismatch). After the last
  failed attempt: state DISCONNECTED and the listeners are told, so acquisition stops and a
  running test becomes ERROR.

The manager never picks a device on its own (CLAUDE.md rule 15): ``connect`` takes the resource
the user selected.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any

from oscilloscope.communication.comms_manager import CommunicationManager
from oscilloscope.drivers.base_driver import BaseOscilloscopeDriver
from oscilloscope.drivers.errors import (
    CommunicationError,
    IdentityMismatch,
    InstrumentBusy,
    NotConnected,
    OscilloscopeError,
)
from oscilloscope.models.instrument import InstrumentInfo
from oscilloscope.models.session import EventCategory, EventLevel

LOGGER = logging.getLogger(__name__)

EventSink = Callable[[EventLevel, EventCategory, str, dict[str, Any]], None]


class ConnectionState(str, Enum):
    DISCONNECTED = "DISCONNECTED"
    CONNECTING = "CONNECTING"
    CONNECTED = "CONNECTED"
    DEGRADED = "DEGRADED"          # link failed, reconnecting


@dataclass(frozen=True)
class ReconnectPolicy:
    timeout_ms: int = 2000
    heartbeat_interval_s: float = 5.0
    backoff_s: tuple[float, ...] = (0.5, 1.0, 2.0)   # one entry per attempt

    def __post_init__(self) -> None:
        if self.timeout_ms <= 0 or self.heartbeat_interval_s <= 0:
            raise ValueError("timeout and heartbeat interval must be > 0")
        if not self.backoff_s or any(d < 0 for d in self.backoff_s):
            raise ValueError("backoff_s needs at least one non-negative delay")

    @classmethod
    def from_config(cls, config: dict[str, Any]) -> ReconnectPolicy:
        comms = config.get("communication", {})
        return cls(timeout_ms=int(comms.get("timeout_ms", 2000)),
                   heartbeat_interval_s=float(comms.get("heartbeat_interval_s", 5.0)),
                   backoff_s=tuple(float(x) for x in comms.get("reconnect_backoff_s", (0.5, 1.0, 2.0))))


class ConnectionManager:
    """Lifecycle of one instrument connection."""

    def __init__(self, driver_factory: Callable[[], BaseOscilloscopeDriver], policy: ReconnectPolicy | None = None,
                 on_event: EventSink | None = None, sleep: Callable[[float], None] = time.sleep) -> None:
        self._factory = driver_factory
        self.policy = policy or ReconnectPolicy()
        self._on_event = on_event
        self._sleep = sleep
        self._state = ConnectionState.DISCONNECTED
        self._state_lock = threading.Lock()
        self._listeners: list[Callable[[ConnectionState], None]] = []
        self._comms: CommunicationManager | None = None
        self._info: InstrumentInfo | None = None
        self._heartbeat: threading.Thread | None = None
        self._heartbeat_stop = threading.Event()
        self._recover_lock = threading.Lock()

    # ---- state -------------------------------------------------------------------------

    @property
    def state(self) -> ConnectionState:
        with self._state_lock:
            return self._state

    @property
    def info(self) -> InstrumentInfo | None:
        return self._info

    @property
    def comms(self) -> CommunicationManager:
        if self._comms is None:
            raise NotConnected("No instrument connected")
        return self._comms

    def add_listener(self, listener: Callable[[ConnectionState], None]) -> None:
        """Called on the thread that changed the state. UI code must re-post to the UI thread."""
        self._listeners.append(listener)

    def _set_state(self, state: ConnectionState) -> None:
        with self._state_lock:
            if self._state is state:
                return
            self._state = state
        for listener in list(self._listeners):
            try:
                listener(state)
            except Exception:  # noqa: BLE001 - one broken listener must not stop the others; logged
                LOGGER.exception("Connection-state listener failed")

    def _event(self, level: EventLevel, category: EventCategory, message: str, **data: Any) -> None:
        LOGGER.log(logging.getLevelName(level.value), "%s: %s", category.value, message)
        if self._on_event is not None:
            self._on_event(level, category, message, data)

    # ---- connect / disconnect ----------------------------------------------------------

    def connect(self, resource: str) -> InstrumentInfo:
        """Open ``resource`` (chosen by the user), identify it and detect its capabilities."""
        if not resource or not resource.strip():
            raise ValueError("Choose an instrument or enter its address first")
        if self.state is not ConnectionState.DISCONNECTED:
            raise OscilloscopeError("Disconnect the current instrument first")
        self._set_state(ConnectionState.CONNECTING)
        driver = self._factory()
        try:
            driver.connect(resource.strip(), self.policy.timeout_ms)
            info = driver.identify()
            info = replace(info, capabilities=driver.detect_capabilities())
        except Exception as exc:
            self._close_quietly(driver)
            self._set_state(ConnectionState.DISCONNECTED)
            self._event(EventLevel.ERROR, EventCategory.COMM_ERROR, f"Could not connect to {resource}: {exc}",
                        resource=resource)
            raise
        self._comms = CommunicationManager(driver)
        self._info = info
        self._set_state(ConnectionState.CONNECTED)
        self._event(EventLevel.INFO, EventCategory.CONNECT, f"Connected to {info.label}",
                    resource=info.resource, idn=[info.manufacturer, info.model, info.serial, info.firmware],
                    simulated=info.simulated)
        return info

    def disconnect(self) -> None:
        """Stop the heartbeat and close the link. Safe when already disconnected."""
        self.stop_heartbeat()
        comms, info = self._comms, self._info
        self._comms, self._info = None, None
        if comms is not None:
            with comms.transaction(owner=comms.owner) if comms.driver.is_connected else _null():
                self._close_quietly(comms.driver)
            self._event(EventLevel.INFO, EventCategory.DISCONNECT,
                        f"Disconnected from {info.label if info else 'instrument'}")
        self._set_state(ConnectionState.DISCONNECTED)

    @staticmethod
    def _close_quietly(driver: BaseOscilloscopeDriver) -> None:
        try:
            driver.disconnect()
        except Exception:  # noqa: BLE001 - closing a broken link; logged, nothing else to do
            LOGGER.exception("Error while closing the instrument link")

    # ---- monitoring and recovery -------------------------------------------------------

    def heartbeat(self) -> bool:
        """One liveness check. Skipped (True) while someone else is using the instrument.
        Returns False when the connection was lost for good."""
        comms = self._comms
        if comms is None or self.state is not ConnectionState.CONNECTED or comms.owner is not None:
            return self.state is not ConnectionState.DISCONNECTED
        try:
            with comms.transaction(timeout=0) as drv:
                drv.ping()
            return True
        except InstrumentBusy:
            return True
        except CommunicationError as exc:
            return self.recover(exc)

    def recover(self, error: CommunicationError) -> bool:
        """Retry with backoff after ``error``. True when the same instrument is back."""
        with self._recover_lock:
            comms, info = self._comms, self._info
            if comms is None or info is None:
                return False
            self._set_state(ConnectionState.DEGRADED)
            self._event(EventLevel.WARNING, EventCategory.COMM_ERROR, f"Connection problem: {error}",
                        instrument_errors=error.instrument_errors)
            attempts = len(self.policy.backoff_s)
            for attempt, delay in enumerate(self.policy.backoff_s, start=1):
                self._event(EventLevel.WARNING, EventCategory.COMM_ERROR,
                            f"Connection lost. Reconnecting ({attempt}/{attempts})…", attempt=attempt)
                self._sleep(delay)
                try:
                    with comms.transaction(owner=comms.owner) if comms.driver.is_connected else _null():
                        comms.driver.reconnect()
                        again = comms.driver.identify()
                except CommunicationError as exc:
                    LOGGER.info("Reconnect attempt %d failed: %s", attempt, exc)
                    continue
                if again.serial != info.serial or again.model != info.model:
                    self._event(EventLevel.ERROR, EventCategory.ERROR,
                                f"Reconnected instrument is {again.model} {again.serial}, expected "
                                f"{info.model} {info.serial}. The session can't continue.")
                    self.disconnect()
                    raise IdentityMismatch(f"Instrument changed after reconnect: {again.serial} != {info.serial}")
                self._set_state(ConnectionState.CONNECTED)
                self._event(EventLevel.INFO, EventCategory.CONNECT, f"Reconnected to {info.label}")
                return True
            self._event(EventLevel.ERROR, EventCategory.COMM_ERROR,
                        f"Connection to {info.label} lost after {attempts} reconnect attempts")
            self.disconnect()
            return False

    def start_heartbeat(self) -> None:
        """Start the background liveness check (idempotent)."""
        if self._heartbeat is not None and self._heartbeat.is_alive():
            return
        self._heartbeat_stop.clear()
        self._heartbeat = threading.Thread(target=self._heartbeat_loop, name="osc-heartbeat", daemon=True)
        self._heartbeat.start()

    def stop_heartbeat(self, timeout: float = 5.0) -> None:
        self._heartbeat_stop.set()
        thread = self._heartbeat
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
        self._heartbeat = None

    def _heartbeat_loop(self) -> None:
        while not self._heartbeat_stop.wait(self.policy.heartbeat_interval_s):
            try:
                if not self.heartbeat():
                    return
            except IdentityMismatch:
                return            # already reported and disconnected
            except Exception as exc:  # noqa: BLE001 - reported as an event, loop ends
                LOGGER.exception("Heartbeat failed")
                self._event(EventLevel.ERROR, EventCategory.ERROR, f"Heartbeat failed: {exc}")
                return


class _null:
    """A do-nothing context manager (used when the link is already closed)."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, *exc: object) -> None:
        return None
