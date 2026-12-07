"""SCPI drivers over a :class:`Transport`.

:class:`ScpiOscilloscopeDriver` holds what IEEE 488.2 guarantees (``*IDN?``, ``*OPC?``, ``*CLS``),
the error queue, capability probing and helpers. Vendor adapters (``manufacturer_adapters/``)
override only what differs.

:class:`GenericScpiDriver` is the fallback when no adapter matches the ``*IDN?`` reply: it can
identify and ping, and reports every other feature as unsupported ("Unsupported model: generic
mode"), so nothing is ever guessed for an unknown instrument.
"""
from __future__ import annotations

import logging
import math
import re
import time
from collections.abc import Callable
from typing import Any, ClassVar, Literal

import numpy as np

from oscilloscope.communication.ieee488 import parse_error
from oscilloscope.communication.transport import Transport, TransportFactory, open_transport
from oscilloscope.drivers.base_driver import BaseOscilloscopeDriver
from oscilloscope.drivers.errors import (
    CommunicationError,
    InvalidResponse,
    NotConnected,
    OscilloscopeError,
    UnsupportedFeature,
)
from oscilloscope.models.instrument import Capabilities, InstrumentInfo, InterfaceType, parse_idn
from oscilloscope.models.measurement import MeasurementResult, MeasurementSource, MeasurementStatus
from oscilloscope.models.session import now
from oscilloscope.models.settings import ChannelSettings
from oscilloscope.models.waveform import Waveform

LOGGER = logging.getLogger(__name__)

#: Autoscale takes seconds (DSOX1204A: about 2 to 3 s), longer than the usual 2 s reply time-out.
AUTOSCALE_TIMEOUT_S = 10.0

#: Many scopes answer a measurement they can't make with 9.9E37 ("no value").
NO_VALUE = 9.9e37
MEASUREMENT_UNITS = {"FREQ": "Hz", "PERIOD": "s", "VPP": "V", "VMAX": "V", "VMIN": "V", "VAVG": "V", "VRMS": "V",
                     "DUTY": "%", "RISE": "s", "FALL": "s", "PWIDTH": "s", "NWIDTH": "s"}
_FOUR_DIGITS = re.compile(r"(\d{4})")


def interface_of(resource: str) -> InterfaceType:
    """Interface type from a VISA resource string."""
    head = resource.upper()
    if head.startswith("USB"):
        return "USBTMC"
    if head.startswith("TCPIP"):
        return "LAN"
    if head.startswith("ASRL"):
        return "SERIAL"
    if head.startswith("GPIB"):
        return "GPIB"
    return "USB"


def channel_index(ch: str) -> int:
    """'CH3' → 3. Raises ValueError for anything else."""
    match = re.fullmatch(r"CH([1-9]\d?)", ch.strip().upper())
    if not match:
        raise ValueError(f"Not a channel name: {ch!r} (expected CH1, CH2, …)")
    return int(match.group(1))


class ScpiOscilloscopeDriver(BaseOscilloscopeDriver):
    """Common SCPI plumbing. Subclasses set the class attributes and override the operations."""

    display_name = "SCPI oscilloscope"
    #: Regular expressions matched (case-insensitively) against the *IDN? manufacturer and model.
    manufacturer_re: ClassVar[str] = r"$^"         # matches nothing
    model_re: ClassVar[str] = r".*"
    error_query: ClassVar[str | None] = ":SYST:ERR?"
    default_channels: ClassVar[int] = 4
    #: Notes shown for features this adapter knows it doesn't support.
    unsupported_notes: ClassVar[dict[str, str]] = {}
    #: Safe queries that confirm a feature works on the connected model.
    capability_probes: ClassVar[dict[str, str]] = {}
    #: Features assumed for this family before probing.
    assumed_features: ClassVar[frozenset[str]] = frozenset()
    measurement_names: ClassVar[frozenset[str]] = frozenset()
    #: Set on adapters built from programmer manuals but not yet run on real hardware.
    hardware_validated: ClassVar[bool] = False

    def __init__(self, transport_factory: TransportFactory | None = None) -> None:
        super().__init__()
        self._transport_factory: TransportFactory = transport_factory or open_transport
        self._t: Transport | None = None
        self._channel_count: int | None = None
        self._probe_atten: dict[str, float] = {}
        self._settings: dict[str, ChannelSettings] = {}
        self._sleep: Callable[[float], None] = time.sleep

    # ---- adapter selection -------------------------------------------------------------

    @classmethod
    def matches(cls, idn: str) -> bool:
        manufacturer, model, _, _ = parse_idn(idn)
        return bool(re.search(cls.manufacturer_re, manufacturer, re.I) and re.search(cls.model_re, model, re.I))

    # ---- link --------------------------------------------------------------------------

    @property
    def transport(self) -> Transport:
        if self._t is None:
            raise NotConnected("No instrument connected")
        return self._t

    def connect(self, resource: str, timeout_ms: int) -> None:
        self._t = self._transport_factory(resource, timeout_ms)
        self._opened(resource, timeout_ms)
        try:
            self.write("*CLS")
        except CommunicationError:
            self.disconnect()
            raise

    def disconnect(self) -> None:
        transport, self._t = self._t, None
        self._closed()
        if transport is not None:
            transport.close()

    def write(self, command: str) -> None:
        LOGGER.debug("> %s", command)
        self.transport.write(command)

    def query(self, command: str) -> str:
        reply = self.transport.query(command).strip()
        LOGGER.debug("< %s -> %s", command, reply[:200])
        return reply

    def query_float(self, command: str) -> float:
        reply = self.query(command)
        try:
            value = float(reply.split(",")[0].strip().strip('"'))
        except ValueError:
            raise InvalidResponse(f"Unexpected response to '{command}': '{reply}'") from None
        if not math.isfinite(value):
            raise InvalidResponse(f"Non-finite response to '{command}': '{reply}'")
        return value

    def query_block(self, command: str) -> bytes:
        return self.transport.query_block(command)

    # ---- identity, health, errors ------------------------------------------------------

    def identify(self) -> InstrumentInfo:
        idn = self.query("*IDN?")
        manufacturer, model, serial, firmware = parse_idn(idn)
        if not manufacturer or not model:
            raise InvalidResponse(f"Unexpected response to '*IDN?': '{idn}'")
        self._info = InstrumentInfo(manufacturer=manufacturer, model=model, serial=serial, firmware=firmware,
                                    interface=interface_of(self.resource or ""), resource=self.resource or "",
                                    channels=self.channel_count(model))
        return self._info

    def channel_count(self, model: str) -> int:
        """Channels from the model number (the last of the first four-digit group is the channel count
        for most families, e.g. DS1104Z, DSOX1204G, RTB2004, TBS1052B) or the adapter default."""
        if self._channel_count is None:
            match = _FOUR_DIGITS.search(model)
            digit = int(match.group(1)[-1]) if match else 0
            self._channel_count = digit if digit in (1, 2, 4, 8) else self.default_channels
        return self._channel_count

    def ping(self) -> None:
        reply = self.query("*OPC?")
        if reply.strip().lstrip("+") != "1":
            raise InvalidResponse(f"Unexpected response to '*OPC?': '{reply}'")

    def read_errors(self) -> list[str]:
        """Drain the error queue (at most 20 entries). Falls back to ``*ESR?`` without one."""
        if self.error_query is None:
            esr = int(self.query_float("*ESR?"))
            return [f"*ESR? = {esr} (error bits set)"] if esr & 0b0011_1100 else []
        errors: list[str] = []
        for _ in range(20):
            reply = self.query(self.error_query)
            code, text = parse_error(reply)
            if code == 0:
                break
            errors.append(f"{code},{text}")
        return errors

    def check(self, context: str) -> None:
        """Raise if the instrument queued an error since the last check (after configuration)."""
        errors = self.read_errors()
        if errors:
            raise OscilloscopeError(f"Instrument rejected {context}", instrument_errors=errors)

    # ---- capabilities ------------------------------------------------------------------

    def detect_capabilities(self) -> Capabilities:
        """Assumed family features, each confirmed by a safe probe query when one is defined."""
        self.read_errors()                                   # start from a clean queue
        features = set(self.assumed_features)
        notes = dict(self.unsupported_notes)
        if not self.hardware_validated:
            notes.setdefault("_validation", "Adapter built from the programmer manual; not yet validated on "
                                            "this model. Treat results with care.")
        for feature, command in self.capability_probes.items():
            if feature not in features:
                continue
            ok, reason = self._probe(command)
            if not ok:
                features.discard(feature)
                notes[feature] = f"Probe '{command}' failed: {reason}"
        channels = self.channel_count(self._info.model if self._info else "")
        return Capabilities(
            live_waveform="live_waveform" in features,
            multi_channel=channels > 1 and "multi_channel" in features,
            auto_measurements="auto_measurements" in features,
            trigger_config="trigger_config" in features,
            screenshot="screenshot" in features,
            waveform_export="waveform_export" in features,
            single_trigger="single_trigger" in features,
            autoscale="autoscale" in features,
            supported_measurements=frozenset(self.measurement_names) if "auto_measurements" in features
            else frozenset(),
            notes=notes,
        )

    def _probe(self, command: str) -> tuple[bool, str]:
        try:
            self.query(command)
        except CommunicationError as exc:
            # A timeout after an unknown query leaves nothing behind on SCPI instruments; clear it anyway.
            try:
                self.write("*CLS")
            except CommunicationError:
                pass
            return False, str(exc)
        errors = self.read_errors()
        return (not errors), "; ".join(errors)

    # ---- shared helpers for adapters ---------------------------------------------------

    def wait_complete(self, timeout_s: float) -> None:
        """``*OPC?`` with a longer time-out than usual, for a command that takes seconds (autoscale).

        The normal time-out comes back afterwards, also when the wait fails."""
        transport = self.transport
        normal = transport.timeout_ms
        transport.timeout_ms = max(normal, int(timeout_s * 1000))
        try:
            self.query("*OPC?")
        finally:
            transport.timeout_ms = normal

    def wait_until(self, done: Callable[[], bool], timeout_s: float, poll_s: float = 0.02) -> bool:
        """Poll ``done`` until it is true or ``timeout_s`` passes."""
        deadline = time.monotonic() + timeout_s
        while True:
            if done():
                return True
            if time.monotonic() >= deadline:
                return False
            self._sleep(poll_s)

    def make_waveform(self, ch: str, volts: np.ndarray, t0: float, dt: float, raw: np.ndarray | None,
                      preamble: dict[str, Any]) -> Waveform:
        """Wrap acquired samples with the identity and the last applied channel settings."""
        if self._info is None:
            self.identify()
        assert self._info is not None
        settings = self._settings.get(ch) or ChannelSettings(ch, probe_atten=self._probe_atten.get(ch, 1.0))
        return Waveform(channel=ch, t0=t0, dt=dt, samples=volts, raw=raw, preamble=preamble, instrument=self._info,
                        settings=settings, origin="HARDWARE", acquired_at=now())

    def remember_channel(self, ch: str, enabled: bool, volts_per_div: float, offset: float, coupling: str,
                         probe_atten: float, bw_limit: bool) -> None:
        self._settings[ch] = ChannelSettings(ch, enabled, volts_per_div, offset, coupling,  # type: ignore[arg-type]
                                             probe_atten, bw_limit)
        self._probe_atten[ch] = probe_atten

    def measurement_value(self, ch: str, name: str, reply_value: float | None, error: str = "") -> MeasurementResult:
        """MeasurementResult from an instrument reply; 9.9E37 and failures become INVALID/ERROR."""
        unit = MEASUREMENT_UNITS.get(name, "")
        if reply_value is None:
            return MeasurementResult.invalid(name, unit, ch, error or "no reply", MeasurementSource.INSTRUMENT,
                                             MeasurementStatus.ERROR)
        if abs(reply_value) >= NO_VALUE * 0.99:
            return MeasurementResult.invalid(name, unit, ch, "instrument has no value for this measurement",
                                             MeasurementSource.INSTRUMENT)
        return MeasurementResult(name, reply_value, unit, ch, MeasurementSource.INSTRUMENT, MeasurementStatus.VALID)

    @staticmethod
    def slope_word(slope: str, rise: str = "POS", fall: str = "NEG") -> str:
        if slope not in ("RISE", "FALL"):
            raise ValueError(f"slope must be RISE or FALL, not {slope!r}")
        return rise if slope == "RISE" else fall

    # ---- defaults for an adapter that doesn't implement a feature ------------------------

    def configure_channel(self, ch: str, enabled: bool, volts_per_div: float, offset: float, coupling: str,
                          probe_atten: float, bw_limit: bool = False) -> None:
        raise UnsupportedFeature("channel configuration", self._generic_reason())

    def configure_timebase(self, sec_per_div: float, position: float) -> None:
        raise UnsupportedFeature("timebase configuration", self._generic_reason())

    def configure_trigger(self, source: str, level: float, slope: Literal["RISE", "FALL"],
                          mode: Literal["AUTO", "NORMAL", "SINGLE"]) -> None:
        raise UnsupportedFeature("trigger configuration", self._generic_reason())

    def run(self) -> None:
        raise UnsupportedFeature("run", self._generic_reason())

    def stop(self) -> None:
        raise UnsupportedFeature("stop", self._generic_reason())

    def single(self, timeout_s: float) -> bool:
        raise UnsupportedFeature("single acquisition", self._generic_reason())

    def acquire_waveform(self, ch: str) -> Waveform:
        raise UnsupportedFeature("waveform transfer", self._generic_reason())

    def _generic_reason(self) -> str:
        return f"not implemented for {self.display_name}"


class GenericScpiDriver(ScpiOscilloscopeDriver):
    """Fallback for any instrument no adapter recognises: identify and ping only."""

    display_name = "Unsupported model: generic mode"
    priority = -1000
    unsupported_notes = {f: "Unsupported model: generic mode (IEEE 488.2 commands only)"
                         for f in Capabilities.FEATURES}

    @classmethod
    def matches(cls, idn: str) -> bool:
        return True

    def read_errors(self) -> list[str]:
        """``SYST:ERR?`` isn't universal; an unknown instrument gets the IEEE 488.2 ``*ESR?`` only."""
        esr = int(self.query_float("*ESR?"))
        return [f"*ESR? = {esr} (error bits set)"] if esr & 0b0011_1100 else []

    def detect_capabilities(self) -> Capabilities:
        return Capabilities(notes=dict(self.unsupported_notes))
