"""Typed errors. Every failure in the module is one of these, so callers can decide the test
effect (NOT_TESTED vs ERROR) from the type instead of parsing messages."""
from __future__ import annotations


class OscilloscopeError(Exception):
    """Base class of every error this module raises on purpose."""

    def __init__(self, message: str, *, instrument_errors: list[str] | None = None) -> None:
        super().__init__(message)
        self.instrument_errors: list[str] = list(instrument_errors or [])

    def __str__(self) -> str:
        text = super().__str__()
        if self.instrument_errors:
            text += " | instrument error queue: " + "; ".join(self.instrument_errors)
        return text


class UnsupportedFeature(OscilloscopeError):
    """The instrument or driver can't do this. The UI greys the control out and shows ``reason``."""

    def __init__(self, feature: str, reason: str = "Not supported by this instrument") -> None:
        super().__init__(f"{feature}: {reason}")
        self.feature = feature
        self.reason = reason


class CommunicationError(OscilloscopeError):
    """The link failed: VISA I/O error, closed socket, USB unplugged."""


class InstrumentTimeout(CommunicationError):
    """The instrument didn't answer within the timeout."""


class InvalidResponse(CommunicationError):
    """The instrument answered something that can't be parsed."""


class NotConnected(OscilloscopeError):
    """An operation needs a connected instrument."""


class InstrumentBusy(OscilloscopeError):
    """Another owner (for example the test runner) holds the instrument exclusively."""


class IdentityMismatch(OscilloscopeError):
    """After a reconnect the instrument reports a different serial number: the session can't continue."""


class AcquisitionError(OscilloscopeError):
    """No trigger within the timeout, or the record couldn't be fetched."""


class BackendUnavailable(OscilloscopeError):
    """No VISA backend or vendor SDK is installed."""
