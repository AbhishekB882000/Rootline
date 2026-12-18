"""Use EVAC's real instrument drivers from the ATE.

EVAC (Test_Automation/EVAC Testing/evac/drivers/real_*.py) already wraps every
stand-alone tool: Bluetooth, EV_Simulator, Energy Meter, Load_Sim, Oscilloscope,
Serial, RMS and its own CSMS. Its drivers need a small "run" object (clock,
event bus, config, run folder, alerts). EvacRun gives them that, so the ATE
reuses the drivers unchanged instead of rewriting them (CLAUDE.md).
"""

from __future__ import annotations

import importlib
import sys
from collections import deque
from pathlib import Path
from typing import Any

EVAC_DIR = Path(__file__).resolve().parents[3] / "Test_Automation" / "EVAC Testing"


def evac_import(module: str) -> Any:
    """Import a module of the EVAC package (read-only use)."""
    if not EVAC_DIR.is_dir():
        raise ImportError(f"EVAC Testing not found at {EVAC_DIR}")
    folder = str(EVAC_DIR)
    if folder not in sys.path:
        sys.path.append(folder)
    return importlib.import_module(module)


class NoPrompts:
    """The ATE has no operator prompts inside a driver: a driver that asks fails."""

    def ask(self, kind: str, text: str, **_: Any) -> dict[str, Any]:
        raise RuntimeError(f"EVAC driver asked the operator ({kind}): {text}")


class EvacRun:
    """The parts of EVAC's run object that its real drivers use."""

    def __init__(
        self,
        run_dir: Path,
        journal: Any,
        cfg: dict[str, Any] | None = None,
        three_phase: bool = True,
    ) -> None:
        clock_mod = evac_import("evac.clock")
        events = evac_import("evac.core.events")
        self.clock = clock_mod.Clock()
        self.bus = events.EventBus(clock=self.clock)
        self.run_dir = run_dir
        self.journal = journal
        self.cfg: dict[str, Any] = dict(cfg or {})
        self.profile: dict[str, Any] = {}
        self.flags = {"three_phase": three_phase}
        self.drivers: dict[str, Any] = {}
        self.prompts = NoPrompts()
        self.current = None
        self.uart_lines: deque[str] = deque(maxlen=10000)

    def publish(self, channel: str, data: Any) -> None:
        self.bus.publish(channel, data)
        if channel == "uart" and isinstance(data, dict) and "text" in data:
            self.uart_lines.append(str(data["text"]))

    def alert(self, text: str) -> None:
        self.journal.add("evac_alert", text=text)

    def param(self, name: str, default: Any = None) -> Any:
        return default
