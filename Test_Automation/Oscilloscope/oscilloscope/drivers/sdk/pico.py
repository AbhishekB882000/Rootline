"""Pico Technology oscilloscopes (no SCPI; vendor SDK).

Only availability is handled so far: discovery reports whether PicoSDK and its Python wrapper are
installed, and connecting explains what is missing. Acquisition through ``picosdk`` (ps2000/ps3000/…
APIs) is **not implemented yet** and needs a Pico device to develop against.
"""
from __future__ import annotations

import importlib.util
from typing import Literal

from oscilloscope.drivers.base_driver import BaseOscilloscopeDriver
from oscilloscope.drivers.errors import BackendUnavailable, UnsupportedFeature
from oscilloscope.models.instrument import Capabilities, InstrumentInfo
from oscilloscope.models.waveform import Waveform

PICO_RESOURCE_PREFIX = "PICO::"


def picosdk_status() -> tuple[bool, str]:
    """(available, message) for the instrument list."""
    if importlib.util.find_spec("picosdk") is None:
        return False, "PicoSDK not installed; Pico devices unavailable."
    return False, "PicoSDK found, but the Pico adapter is not implemented yet."


class PicoSdkDriver(BaseOscilloscopeDriver):
    display_name = "Pico Technology (SDK)"

    @classmethod
    def matches(cls, idn: str) -> bool:
        return idn.upper().startswith("PICO")

    def connect(self, resource: str, timeout_ms: int) -> None:
        raise BackendUnavailable(picosdk_status()[1])

    def disconnect(self) -> None:
        self._closed()

    def identify(self) -> InstrumentInfo:
        raise BackendUnavailable(picosdk_status()[1])

    def detect_capabilities(self) -> Capabilities:
        return Capabilities(notes={f: picosdk_status()[1] for f in Capabilities.FEATURES})

    def configure_channel(self, ch: str, enabled: bool, volts_per_div: float, offset: float, coupling: str,
                          probe_atten: float, bw_limit: bool = False) -> None:
        raise UnsupportedFeature("channel configuration", picosdk_status()[1])

    def configure_timebase(self, sec_per_div: float, position: float) -> None:
        raise UnsupportedFeature("timebase", picosdk_status()[1])

    def configure_trigger(self, source: str, level: float, slope: Literal["RISE", "FALL"],
                          mode: Literal["AUTO", "NORMAL", "SINGLE"]) -> None:
        raise UnsupportedFeature("trigger", picosdk_status()[1])

    def run(self) -> None:
        raise UnsupportedFeature("run", picosdk_status()[1])

    def stop(self) -> None:
        raise UnsupportedFeature("stop", picosdk_status()[1])

    def single(self, timeout_s: float) -> bool:
        raise UnsupportedFeature("single", picosdk_status()[1])

    def acquire_waveform(self, ch: str) -> Waveform:
        raise UnsupportedFeature("waveform transfer", picosdk_status()[1])

    def read_errors(self) -> list[str]:
        return []
