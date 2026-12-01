"""Dataclasses shared by every layer (drivers, analysis, sessions, reports, UI)."""
from oscilloscope.models.instrument import Capabilities, InstrumentInfo, parse_idn
from oscilloscope.models.measurement import MeasurementResult, MeasurementSource, MeasurementStatus
from oscilloscope.models.session import (
    EventCategory,
    EventLevel,
    SessionEvent,
    SessionOrigin,
    SessionStatus,
    new_session_id,
)
from oscilloscope.models.settings import AcquisitionSettings, ChannelSettings, TimebaseSettings, TriggerSettings
from oscilloscope.models.test_result import OverallStatus, TestResult, TestStatus, overall_status
from oscilloscope.models.waveform import Waveform, new_waveform_id

__all__ = [
    "AcquisitionSettings", "Capabilities", "ChannelSettings", "EventCategory", "EventLevel", "InstrumentInfo",
    "MeasurementResult", "MeasurementSource", "MeasurementStatus", "OverallStatus", "SessionEvent",
    "SessionOrigin", "SessionStatus", "TestResult", "TestStatus", "TimebaseSettings", "TriggerSettings",
    "Waveform", "new_session_id", "new_waveform_id", "overall_status", "parse_idn",
]
