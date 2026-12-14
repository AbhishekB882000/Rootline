"""Session manager: one open session at a time, every event and result committed as it happens,
waveforms stored with their hash, reports generated automatically when the session ends."""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

from oscilloscope import __version__
from oscilloscope.models.instrument import InstrumentInfo
from oscilloscope.models.measurement import MeasurementResult
from oscilloscope.models.session import EventCategory, EventLevel, SessionOrigin, SessionStatus
from oscilloscope.models.settings import AcquisitionSettings, ChannelSettings, TimebaseSettings, TriggerSettings
from oscilloscope.models.test_result import TestResult
from oscilloscope.models.waveform import Waveform
from oscilloscope.session_logger.store import Session, SessionError, SessionStore
from oscilloscope.waveform.storage import StoredWaveform, save_waveform

LOGGER = logging.getLogger(__name__)


class SessionManager:
    def __init__(self, store: SessionStore, *, operator: str, app_version: str = "Rootline Test Automation") -> None:
        self.store = store
        self.operator = operator
        self.app_version = app_version
        self.session: Session | None = None
        self._lock = threading.Lock()
        self.last_reports: dict[str, Path] = {}

    @property
    def active(self) -> bool:
        return self.session is not None and self.session.is_open

    def _require(self) -> Session:
        if self.session is None or not self.session.is_open:
            raise SessionError("Start a test session first (New Test Session)")
        return self.session

    def start(self, instrument: InstrumentInfo) -> Session:
        with self._lock:
            if self.active:
                raise SessionError(f"Session {self.session.session_id} is still open; finish it first")  # type: ignore[union-attr]
            origin = SessionOrigin.SIMULATED if instrument.simulated else SessionOrigin.HARDWARE
            device = "SIM" if instrument.simulated else f"{instrument.model}-{instrument.serial}"
            self.session = self.store.create(operator=self.operator or "unknown", app_version=self.app_version,
                                             module_version=__version__, origin=origin, device=device)
        self.session.record_instrument(instrument)
        self.session.record_event(EventLevel.INFO, EventCategory.USER_ACTION, "New test session",
                                  {"instrument": instrument.label})
        return self.session

    def log(self, level: EventLevel, category: EventCategory, message: str, data: dict[str, Any] | None = None) -> None:
        """Record an event in the open session (always also in the application log)."""
        LOGGER.log(_py_level(level), "%s: %s", category.value, message)
        if self.active:
            self.session.record_event(level, category, message, data)  # type: ignore[union-attr]

    def save_waveform(self, waveform: Waveform) -> StoredWaveform:
        session = self._require()
        stored = save_waveform(waveform, session.waveforms_dir)
        session.record_waveform(stored, waveform)
        return stored

    def record_configuration(self, *, channel: ChannelSettings | None = None, timebase: TimebaseSettings | None = None,
                             trigger: TriggerSettings | None = None, acquisition: AcquisitionSettings | None = None,
                             ) -> None:
        if self.active:
            self.session.record_configuration(channel=channel, timebase=timebase, trigger=trigger,  # type: ignore[union-attr]
                                              acquisition=acquisition)

    def record_result(self, result: TestResult, description: str = "") -> None:
        self._require().record_result(result, description)

    def record_measurement(self, measurement: MeasurementResult, test_id: str | None = None) -> None:
        self._require().record_measurement(measurement, test_id)

    def set_status(self, status: SessionStatus) -> None:
        session = self._require()
        if session.status is not status:
            session.set_status(status)

    def finish(self, status: SessionStatus = SessionStatus.COMPLETED) -> dict[str, Path]:
        """Close the session and write its PDF and CSV reports. Returns the report paths."""
        from oscilloscope.reports.generate import generate_reports
        session = self._require()
        if status is SessionStatus.COMPLETED and session.status in (SessionStatus.NEW, SessionStatus.PAUSED):
            session.set_status(SessionStatus.RUNNING)
        session.record_event(EventLevel.INFO, EventCategory.USER_ACTION, f"Session finished: {status.value}")
        session.close(status)
        self.session = None
        self.last_reports = generate_reports(self.store, session.session_id)
        return self.last_reports


def _py_level(level: EventLevel) -> int:
    return {"DEBUG": logging.DEBUG, "INFO": logging.INFO, "WARNING": logging.WARNING, "ERROR": logging.ERROR}[level.value]
