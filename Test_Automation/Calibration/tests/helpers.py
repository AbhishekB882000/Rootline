"""Shared test plumbing: a fake clock, the simulated charger behind a real CommandService."""
from __future__ import annotations

import heapq
import itertools
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from calibration import paths  # noqa: E402

paths.add_sibling_tools()

from ble_ate.command_function import registry as registry_module  # noqa: E402
from ble_ate.command_function.service import CommandService, Outcome  # noqa: E402
from ble_ate.command_function.settings import Settings as LinkSettings  # noqa: E402

from calibration import mapping  # noqa: E402
from calibration.engine import Engine, Settings  # noqa: E402
from calibration.simulation import SimulatedCharger, meter_values  # noqa: E402

REG = registry_module.load()
CMAP = mapping.load(registry=REG)
LINK = LinkSettings(response_timeout_ms=2000, frame_gap_ms=100, retries=0)
FAST = Settings(samples=2, sample_interval_s=0.5, settle_s=1.0)


class Clock:
    def __init__(self) -> None:
        self.t = 0.0
        self._queue: list = []
        self._seq = itertools.count()

    def now(self) -> float:
        return self.t

    def call_later(self, seconds: float, fn: Callable[[], None]):
        cell = [fn]
        heapq.heappush(self._queue, (self.t + seconds, next(self._seq), cell))

        class Handle:
            def cancel(self_inner) -> None:
                cell[0] = None
        return Handle()

    def run(self, until: float = 1e9) -> None:
        while self._queue and self._queue[0][0] <= until:
            due, _s, cell = heapq.heappop(self._queue)
            self.t = max(self.t, due)
            if cell[0] is not None:
                cell[0]()


class Rig:
    """Simulated charger + CommandService on a fake clock + a reference that tracks the true values."""

    def __init__(self, single_phase: bool = False, settings: Settings = FAST, fault: str = "",
                 errors: dict[str, float] | None = None, reference: Callable[[], dict[str, float]] | None = None,
                 supported: set[str] | None = None, **charger_kw) -> None:
        self.clock = Clock()
        self.charger = SimulatedCharger(CMAP, single_phase=single_phase, fault=fault, **charger_kw)
        if errors is not None:
            self.charger = SimulatedCharger(CMAP, single_phase=single_phase, fault=fault, errors=errors, **charger_kw)
        self.outcomes: list[Outcome] = []
        self.service = CommandService(REG, self._write, self.clock, LINK, on_finished=self.outcomes.append)
        self.charger.on_disconnect = lambda: self.service.on_link(False)
        self.service.on_link(True)
        self.values = meter_values(single_phase, no_load=fault == "no_load")
        self.reference = reference or (lambda: dict(self.values))
        self.engine = Engine(self.service, REG, CMAP, self.reference, supported or set(self.values), settings,
                             mode="simulation", charger={"name": "SIM"})

    def _write(self, frame: bytes) -> None:
        reply = self.charger.respond(frame)
        if reply is not None:
            self.clock.call_later(0.02, lambda: self.service.on_rx(reply))

    def run(self, verify_only: bool = False, until: float = 1e9) -> Outcome | None:
        error = self.service.run("Calibration", self.engine.job(verify_only))
        assert error == "", error
        self.clock.run(until)
        return self.outcomes[-1] if self.outcomes else None
