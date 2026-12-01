"""Instrument drivers: the abstract interface, typed errors, and (from Phase 3) the SCPI driver,
vendor adapters and the simulated oscilloscope."""
from oscilloscope.drivers.base_driver import BaseOscilloscopeDriver
from oscilloscope.drivers.errors import (
    AcquisitionError,
    BackendUnavailable,
    CommunicationError,
    IdentityMismatch,
    InstrumentBusy,
    InstrumentTimeout,
    InvalidResponse,
    NotConnected,
    OscilloscopeError,
    UnsupportedFeature,
)

__all__ = [
    "AcquisitionError", "BackendUnavailable", "BaseOscilloscopeDriver", "CommunicationError", "IdentityMismatch",
    "InstrumentBusy", "InstrumentTimeout", "InvalidResponse", "NotConnected", "OscilloscopeError",
    "UnsupportedFeature",
]
