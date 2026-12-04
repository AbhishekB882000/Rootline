"""Adapter selection by ``*IDN?`` (docs/DRIVER_DEVELOPMENT.md §2).

Adapters are tried most specific first (highest ``priority``); :class:`GenericScpiDriver` matches
anything and comes last, so an unknown model connects in identify-only "generic mode" instead of
being driven with guessed commands.
"""
from __future__ import annotations

from collections.abc import Callable

from oscilloscope.communication.transport import TransportFactory, open_transport
from oscilloscope.drivers.base_driver import BaseOscilloscopeDriver
from oscilloscope.drivers.manufacturer_adapters import (
    GwInstekLimitedDriver,
    KeysightInfiniiVisionDriver,
    LowCostLimitedDriver,
    RigolDriver,
    RohdeSchwarzRtbDriver,
    SiglentLimitedDriver,
    TektronixTbsDriver,
)
from oscilloscope.drivers.scpi_driver import GenericScpiDriver, ScpiOscilloscopeDriver
from oscilloscope.drivers.simulated_driver import SIM_RESOURCE, SimulatedOscilloscopeDriver

SCPI_ADAPTERS: tuple[type[ScpiOscilloscopeDriver], ...] = tuple(sorted(
    (KeysightInfiniiVisionDriver, RigolDriver, TektronixTbsDriver, RohdeSchwarzRtbDriver, SiglentLimitedDriver,
     GwInstekLimitedDriver, LowCostLimitedDriver, GenericScpiDriver),
    key=lambda cls: -cls.priority))


def adapter_for(idn: str) -> type[ScpiOscilloscopeDriver]:
    """The most specific SCPI adapter for an ``*IDN?`` reply (GenericScpiDriver if none)."""
    for cls in SCPI_ADAPTERS:
        if cls.matches(idn):
            return cls
    return GenericScpiDriver


def driver_factory(resource: str, idn: str | None, *, transport_factory: TransportFactory = open_transport,
                   simulator: Callable[[], SimulatedOscilloscopeDriver] | None = None,
                   ) -> Callable[[], BaseOscilloscopeDriver]:
    """Factory for the ConnectionManager. ``idn`` comes from discovery; for a manually typed address
    pass None and the instrument is asked once with :func:`probe_idn` first."""
    if resource.strip().upper() == SIM_RESOURCE:
        return simulator or (lambda: SimulatedOscilloscopeDriver(realtime=True))
    reply = idn if idn is not None else probe_idn(resource, transport_factory)
    cls = adapter_for(reply)
    return lambda: cls(transport_factory=transport_factory)


def probe_idn(resource: str, transport_factory: TransportFactory = open_transport, timeout_ms: int = 1000) -> str:
    """Open ``resource`` briefly and return its ``*IDN?`` reply."""
    transport = transport_factory(resource, timeout_ms)
    try:
        return transport.query("*IDN?").strip()
    finally:
        transport.close()


def adapter_names() -> list[str]:
    """For the "supported instruments" list in the UI."""
    return [cls.display_name for cls in SCPI_ADAPTERS]
