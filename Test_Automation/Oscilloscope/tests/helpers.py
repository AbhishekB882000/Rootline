"""Shared test helpers: a scriptable fake driver and model factories. No hardware needed."""
from __future__ import annotations

import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from oscilloscope.drivers.base_driver import BaseOscilloscopeDriver  # noqa: E402
from oscilloscope.drivers.errors import CommunicationError, NotConnected  # noqa: E402
from oscilloscope.models.instrument import Capabilities, InstrumentInfo  # noqa: E402
from oscilloscope.models.settings import ChannelSettings  # noqa: E402
from oscilloscope.models.waveform import Waveform  # noqa: E402

UTC = timezone.utc


def make_info(serial: str = "SN0001", simulated: bool = False, model: str = "TEST-4CH") -> InstrumentInfo:
    return InstrumentInfo(manufacturer="ACME", model=model, serial=serial, firmware="1.0",
                          interface="SIM" if simulated else "USBTMC",
                          resource="SIM" if simulated else "USB0::0x1::0x2::SN::INSTR", channels=4,
                          simulated=simulated)


def make_waveform(channel: str = "CH1", n: int = 1000, simulated: bool = False, with_raw: bool = True) -> Waveform:
    info = make_info(simulated=simulated)
    t = np.arange(n) * 1e-6
    samples = np.where((t * 1000) % 1 < 0.5, 12.0, -12.0)
    raw = np.round(samples * 10).astype(np.int16) if with_raw else None
    return Waveform(channel=channel, t0=-n * 1e-6 / 2, dt=1e-6, samples=samples, raw=raw,
                    preamble={"y_inc": 0.1, "y_ref": 0}, instrument=info, settings=ChannelSettings(channel),
                    origin="SIMULATED" if simulated else "HARDWARE",
                    acquired_at=datetime(2026, 11, 26, 10, 0, 0, tzinfo=UTC))


class FakeDriver(BaseOscilloscopeDriver):
    """Scriptable driver. ``fail_with`` makes the next N calls of a method raise; ``identities`` sets
    what successive ``identify`` calls return; ``slow_s`` makes ``single`` take that long."""

    display_name = "Fake"

    def __init__(self, info: InstrumentInfo | None = None) -> None:
        super().__init__()
        self.info = info or make_info()
        self.identities: list[InstrumentInfo] = []
        self.fail_with: dict[str, list[Exception]] = {}
        self.calls: list[str] = []
        self.errors_queue: list[str] = []
        self.trigger = True
        self.slow_s = 0.0
        self.active = 0                 # calls in flight (to detect interleaving)
        self.max_active = 0
        self._count_lock = threading.Lock()

    @classmethod
    def matches(cls, idn: str) -> bool:
        return idn.startswith("ACME")

    def _enter(self, name: str) -> None:
        with self._count_lock:
            self.calls.append(name)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            queue = self.fail_with.get(name)
            if queue:
                raise queue.pop(0)
        except Exception:
            self._leave()
            raise

    def _leave(self) -> None:
        with self._count_lock:
            self.active -= 1

    def connect(self, resource: str, timeout_ms: int) -> None:
        self._enter("connect")
        self._leave()
        self._opened(resource, timeout_ms)

    def disconnect(self) -> None:
        self.calls.append("disconnect")
        self._closed()

    def identify(self) -> InstrumentInfo:
        self._enter("identify")
        self._leave()
        if self._resource is None:
            raise NotConnected("not connected")
        return self.identities.pop(0) if self.identities else self.info

    def detect_capabilities(self) -> Capabilities:
        self._enter("detect_capabilities")
        self._leave()
        return Capabilities(live_waveform=True, multi_channel=True, single_trigger=True,
                            notes={"screenshot": "not on this model"})

    def ping(self) -> None:
        self._enter("ping")
        self._leave()

    def configure_channel(self, ch: str, enabled: bool, volts_per_div: float, offset: float, coupling: str,
                          probe_atten: float, bw_limit: bool = False) -> None:
        self._enter("configure_channel")
        self._leave()

    def configure_timebase(self, sec_per_div: float, position: float) -> None:
        self._enter("configure_timebase")
        time.sleep(0.005)
        self._leave()

    def configure_trigger(self, source: str, level: float, slope: Literal["RISE", "FALL"],
                          mode: Literal["AUTO", "NORMAL", "SINGLE"]) -> None:
        self._enter("configure_trigger")
        self._leave()

    def run(self) -> None:
        self._enter("run")
        self._leave()

    def stop(self) -> None:
        self._enter("stop")
        self._leave()

    def single(self, timeout_s: float) -> bool:
        self._enter("single")
        try:
            if self.slow_s:
                time.sleep(self.slow_s)
            return self.trigger
        finally:
            self._leave()

    def acquire_waveform(self, ch: str) -> Waveform:
        self._enter("acquire_waveform")
        self._leave()
        return make_waveform(ch, n=200, simulated=self.info.simulated)

    def read_errors(self) -> list[str]:
        errors, self.errors_queue = self.errors_queue, []
        return errors


def comm_error(text: str = "VI_ERROR_IO") -> CommunicationError:
    return CommunicationError(text)


class ScriptedTransport:
    """Replays a scripted SCPI exchange (synthetic, written from the programmer manuals; not recorded
    from hardware). ``queries`` maps a command to a reply, a list of replies (consumed in order, the
    last one repeats) or an exception; ``blocks`` maps a command to binary block payloads. Unscripted
    queries fail the test loudly."""

    def __init__(self, resource: str = "USB0::0x1::0x2::SN::INSTR", timeout_ms: int = 2000, *,
                 queries: dict[str, object] | None = None, blocks: dict[str, bytes] | None = None) -> None:
        self.resource = resource
        self.timeout_ms = timeout_ms
        self.queries: dict[str, object] = {":SYST:ERR?": '+0,"No error"', "*OPC?": "1", "*ESR?": "0"}
        self.queries.update(queries or {})
        self.blocks = dict(blocks or {})
        self.written: list[str] = []
        self.asked: list[str] = []
        self.closed = False

    def write(self, command: str) -> None:
        self.written.append(command)

    def query(self, command: str) -> str:
        self.asked.append(command)
        if command not in self.queries:
            raise AssertionError(f"unscripted query {command!r}")
        reply = self.queries[command]
        if isinstance(reply, list):
            reply = reply.pop(0) if len(reply) > 1 else reply[0]
        if isinstance(reply, Exception):
            raise reply
        return str(reply)

    def query_block(self, command: str) -> bytes:
        self.asked.append(command)
        if command not in self.blocks:
            raise AssertionError(f"unscripted block query {command!r}")
        return self.blocks[command]

    def close(self) -> None:
        self.closed = True

    def factory(self):  # type: ignore[no-untyped-def]
        """A transport factory that always hands out this transport."""
        def make(resource: str, timeout_ms: int) -> "ScriptedTransport":
            self.resource, self.timeout_ms = resource, timeout_ms
            return self
        return make
