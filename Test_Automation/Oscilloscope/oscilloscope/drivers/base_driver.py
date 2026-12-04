"""The one interface every oscilloscope driver implements (docs/DRIVER_DEVELOPMENT.md §1).

Nothing above the driver layer knows which vendor or model is connected. Unsupported features
raise :class:`UnsupportedFeature`; they never fail silently.

Drivers are **not** thread-safe on their own. All access goes through
:class:`oscilloscope.communication.comms_manager.CommunicationManager`, which serialises it.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, ClassVar, Literal

from oscilloscope.drivers.errors import UnsupportedFeature
from oscilloscope.models.instrument import Capabilities, InstrumentInfo
from oscilloscope.models.measurement import MeasurementResult
from oscilloscope.models.settings import FrontPanel
from oscilloscope.models.waveform import Waveform


class BaseOscilloscopeDriver(ABC):
    """Abstract oscilloscope driver."""

    #: Shown in the instrument list and logs.
    display_name: ClassVar[str] = "Oscilloscope"
    #: True only for the simulator. Everything it produces is labelled SIMULATED.
    simulated: ClassVar[bool] = False
    #: Higher is tried first when several adapters match the same *IDN? reply.
    priority: ClassVar[int] = 0

    def __init__(self) -> None:
        self._resource: str | None = None          # set while the link is open
        self._last_resource: str | None = None     # kept after disconnect, for reconnect()
        self._timeout_ms: int = 2000
        self._info: InstrumentInfo | None = None

    def _opened(self, resource: str, timeout_ms: int) -> None:
        """Subclasses call this at the end of a successful :meth:`connect`."""
        self._resource = self._last_resource = resource
        self._timeout_ms = timeout_ms

    def _closed(self) -> None:
        """Subclasses call this in :meth:`disconnect` (the address is kept for reconnect)."""
        self._resource = None

    # ---- lifecycle ---------------------------------------------------------------------

    @classmethod
    @abstractmethod
    def matches(cls, idn: str) -> bool:
        """True when this driver handles the instrument that answered ``idn`` to ``*IDN?``."""

    @abstractmethod
    def connect(self, resource: str, timeout_ms: int) -> None:
        """Open the link to ``resource``. Raises CommunicationError or BackendUnavailable."""

    @abstractmethod
    def disconnect(self) -> None:
        """Close the link. Safe to call when already disconnected."""

    def reconnect(self) -> None:
        """Close (if open) and reopen the last resource. Works again after a failed attempt.
        Identity is re-checked by the ConnectionManager."""
        if self._last_resource is None:
            raise UnsupportedFeature("reconnect", "never connected")
        if self._resource is not None:
            self.disconnect()
        self.connect(self._last_resource, self._timeout_ms)

    @abstractmethod
    def identify(self) -> InstrumentInfo:
        """Query the identity (``*IDN?`` or SDK). Capabilities may still be empty here."""

    @abstractmethod
    def detect_capabilities(self) -> Capabilities:
        """Confirm features by probing safe queries, not only by trusting a model table."""

    def ping(self) -> None:
        """Cheap liveness check for the heartbeat. Raises CommunicationError when the link is dead."""
        self.identify()

    @property
    def is_connected(self) -> bool:
        return self._resource is not None

    @property
    def resource(self) -> str | None:
        return self._resource

    # ---- configuration -----------------------------------------------------------------

    @abstractmethod
    def configure_channel(self, ch: str, enabled: bool, volts_per_div: float, offset: float, coupling: str,
                          probe_atten: float, bw_limit: bool = False) -> None:
        """Vertical settings of one channel (volts at the probe tip)."""

    @abstractmethod
    def configure_timebase(self, sec_per_div: float, position: float) -> None:
        """Horizontal scale (s/div) and delay (s)."""

    @abstractmethod
    def configure_trigger(self, source: str, level: float, slope: Literal["RISE", "FALL"],
                          mode: Literal["AUTO", "NORMAL", "SINGLE"]) -> None:
        """Edge trigger."""

    def configure_acquisition(self, mode: str, record_length: int | None, sample_rate: float | None) -> None:
        """Acquisition mode, record length and sample rate."""
        raise UnsupportedFeature("acquisition settings")

    # ---- acquisition -------------------------------------------------------------------

    @abstractmethod
    def run(self) -> None:
        """Continuous acquisition."""

    @abstractmethod
    def stop(self) -> None:
        """Stop acquiring (memory frozen)."""

    @abstractmethod
    def single(self, timeout_s: float) -> bool:
        """Arm one acquisition and wait for it. True when it triggered within ``timeout_s``."""

    def autoscale(self) -> None:
        raise UnsupportedFeature("autoscale")

    @abstractmethod
    def acquire_waveform(self, ch: str) -> Waveform:
        """Fetch the current record of ``ch``, scaled to volts, with raw codes and preamble."""

    # ---- extras ------------------------------------------------------------------------

    def read_measurement(self, ch: str, name: str) -> MeasurementResult:
        """The instrument's built-in measurement (cross-check only, never used for verdicts)."""
        raise UnsupportedFeature(f"instrument measurement '{name}'")

    def screenshot(self) -> bytes:
        raise UnsupportedFeature("screenshot")

    @abstractmethod
    def read_errors(self) -> list[str]:
        """Drain the instrument's error queue (``SYST:ERR?`` or equivalent). Empty list when clean."""

    def read_front_panel(self) -> FrontPanel | None:
        """The instrument's present channel, timebase and trigger settings, so the screen can show them
        after connecting. None when the adapter can't read them."""
        return None

    def get_settings(self) -> dict[str, Any]:
        """Current instrument settings, for "Save instrument settings"."""
        raise UnsupportedFeature("read settings")
