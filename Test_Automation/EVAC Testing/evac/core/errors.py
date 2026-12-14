"""Exceptions. Each maps to one verdict; the runner never lets any exception escape a test."""
from __future__ import annotations


class EvacError(Exception):
    """Base class. Where the reason is known, pass it on: ``cause`` (why it may have happened) and
    ``fix`` (what to correct) go into the result's diagnosis (evac.diagnosis)."""

    def __init__(self, *args: object, cause: str = "", fix: str = "") -> None:
        super().__init__(*args)
        self.cause = cause
        self.fix = fix


class CatalogueError(EvacError):
    """The catalogue (or a profile) is wrong: unknown step, judge, limit key, bad field."""


class ExprError(EvacError):
    """A step/judge expression cannot be parsed or evaluated."""


class NotMeasured(EvacError):
    """A judge refers to a value no step produced -> ERROR."""


class MissingConfig(EvacError):
    """A cfg key or limit is missing/null in the profile, or a BLE item has no command -> NOT RUN."""


class InstrumentUnavailable(EvacError):
    """An instrument is not connected and has no manual fallback -> NOT RUN."""


class LinkError(EvacError):
    """A link (serial, BLE, CAN, WebSocket, VISA) dropped. The runner reconnects and retries."""


class StepFailed(EvacError):
    """A step did its job but the charger didn't do what was asked (charging didn't start...).
    Inside repeat/for_each it fails that iteration; elsewhere it makes the test FAIL."""


class Rejected(EvacError):
    """The charger rejected a command (BLE reply D4..D7 = FF FF FF FF)."""


class NotSupported(EvacError):
    """The selected driver cannot do this operation (e.g. BLE FOTA through a manual driver)."""


class TestAborted(EvacError):
    """The engineer pressed Abort -> ERROR."""
    __test__ = False


class TestSkipped(EvacError):
    """The engineer pressed Skip -> SKIPPED."""
    __test__ = False


class Cancelled(EvacError):
    """The test was cancelled (timeout, Stop, watchdog)."""


class PromptTimeout(EvacError):
    """Nobody answered a prompt in time -> ERROR."""


class SafetyTrip(EvacError):
    """The watchdog tripped during the test -> ERROR."""
