"""The bench: every link of the station, their health, loss handling and safe state.

Use it as a context manager. Every way out of the `with` block, including an
exception and an operator cancel, runs the safe state (spec section 6):

    with Bench(settings, devices, run_dir) as bench:
        bench.health_all()
        ...

Safe state, each step attempted even if the one before failed:
1. Regenerative load current to zero, if fitted.
2. Stop charging: CP to the stop level (9V, as a vehicle that stops).
3. CP to 12V.
4. Save the logs and the report.

This software does not replace hardware protection (E-stop, overcurrent,
earth leakage).
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Any, Callable

from . import policy
from .errors import LinkError, LinkUnavailable
from .journal import Journal
from .link import Device, Health, Link
from .settings import ConnectionSettings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class StepResult:
    step: str
    ok: bool
    detail: str


class RealHardwareRefused(RuntimeError):
    """Real hardware is used only when the user asks for it in that session."""


class Bench:
    def __init__(
        self,
        settings: ConnectionSettings,
        devices: dict[str, Device],
        run_dir: Path,
        allow_real: bool = False,
    ) -> None:
        if settings.mode != "sim" and not allow_real:
            raise RealHardwareRefused(
                f"settings mode is {settings.mode!r}: real hardware needs an "
                "explicit request "
                "(allow_real=True); while developing, use mode 'sim'"
            )
        self.settings = settings
        self.run_dir = run_dir
        self.journal = Journal()
        self.cancel_event = threading.Event()
        self.links = {
            name: Link(ls, devices.get(name), self.journal, self.cancel_event)
            for name, ls in settings.links.items()
        }
        self.on_save: list[Callable[[Path], Any]] = []
        self.decisions: list[policy.LossDecision] = []
        self.safe_state_results: list[StepResult] = []
        self.run_result = ""  # "ATE_ERROR" once a lost link has ended the run

    # ---- context manager: safe state on every exit ---------------------------------
    def __enter__(self) -> "Bench":
        self.journal.add("bench_start", mode=self.settings.mode)
        self.open_all()
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        reason = "end of run" if kind is None else f"{kind.__name__}: {value}"
        self.safe_state(reason)
        self.close_all()
        self._save_journal_again()

    # ---- links -------------------------------------------------------------------
    def open_all(self) -> None:
        for link in self.links.values():
            try:
                link.open()
            except LinkError as exc:
                self.journal.add(
                    "open_failed", link.name, error=exc.message, side=exc.side
                )

    def close_all(self) -> None:
        for link in self.links.values():
            link.close()

    def link(self, name: str) -> Link:
        if name not in self.links:
            raise LinkUnavailable(name, "no such link in settings")
        return self.links[name]

    def available(self, name: str) -> bool:
        return name in self.links and self.links[name].usable

    def health_all(self) -> dict[str, Health]:
        """Health check of every link (the basis of TC01)."""
        return {name: link.health_check() for name, link in self.links.items()}

    def cancel(self) -> None:
        """Operator cancel: waits stop at once.

        The `with` block then ends in safe state."""
        self.journal.add("cancel")
        self.cancel_event.set()

    # ---- loss -------------------------------------------------------------------
    def on_link_lost(
        self, name: str, drawing_current: bool = False
    ) -> policy.LossDecision:
        """Apply the spec's loss rule for a lost link and return what it means."""
        link = self.link(name)
        decision = policy.decide(link.s, link.lost_error, drawing_current)
        self.decisions.append(decision)
        self.journal.add(
            "loss_decision",
            name,
            action=decision.action,
            result=decision.result,
            side=decision.side,
            message=decision.message,
        )
        if decision.action == "stop_charging_then_safe":
            self._step(
                "stop_charging_now",
                self._cp_to(self.settings.safe_state.stop_charging_cp),
            )
        if decision.ends_run:
            self.run_result = "ATE_ERROR"
            self.safe_state(decision.message)
        return decision

    # ---- safe state ----------------------------------------------------------------
    def safe_state(self, reason: str) -> list[StepResult]:
        cfg = self.settings.safe_state
        self.journal.add("safe_state_start", reason=reason)
        steps = [
            ("load_current_zero", self._load_to_zero),
            ("stop_charging", self._cp_to(cfg.stop_charging_cp)),
            ("cp_idle", self._cp_to(cfg.idle_cp)),
            ("save_logs", self._save),
        ]
        results = [self._step(name, fn) for name, fn in steps]
        self.safe_state_results = results
        self.journal.add("safe_state_end", ok=all(r.ok for r in results))
        self._save_journal_again()
        return results

    def _save_journal_again(self) -> None:
        """Step 4 saved the journal before the last entries; write it once more."""
        try:
            self.journal.save(self.run_dir / "connections.jsonl")
        except OSError:
            log.exception("saving the journal after the safe state")

    def _step(self, name: str, fn: Callable[[], str]) -> StepResult:
        try:
            result = StepResult(name, True, fn())
        except LinkError as exc:
            result = StepResult(name, False, str(exc))
        # Every safe-state step must run even if this one failed in an unexpected way.
        except Exception as exc:  # noqa: BLE001
            log.exception("safe state step %s", name)
            result = StepResult(name, False, f"{type(exc).__name__}: {exc}")
        self.journal.add(
            "safe_state_step", step=name, ok=result.ok, detail=result.detail
        )
        return result

    def _load_to_zero(self) -> str:
        link = self.links.get(self.settings.safe_state.load_link)
        if link is None or link.device is None or not link.s.enabled:
            return "no regenerative load fitted"
        device: Any = link.device
        link.command(
            "set_current 0 A",
            lambda: device.set_current(0.0),
            confirm=lambda: abs(float(device.read_set_current())) < 1e-6,
            timeout_s=self.settings.safe_state.step_timeout_s,
            force=True,
        )
        return "load current set to 0 A"

    def _cp_to(self, level: str) -> Callable[[], str]:
        def step() -> str:
            link = self.links.get(self.settings.safe_state.io_link)
            if link is None or link.device is None or not link.s.enabled:
                raise LinkUnavailable(
                    self.settings.safe_state.io_link, "no IO card to set CP"
                )
            device: Any = link.device
            link.command(
                f"CP {level}",
                lambda: device.set_cp(level),
                confirm=lambda: device.read_cp() == level,
                timeout_s=self.settings.safe_state.step_timeout_s,
                force=True,
            )
            return f"CP {level}"

        return step

    def _save(self) -> str:
        path = self.journal.save(self.run_dir / "connections.jsonl")
        for hook in self.on_save:
            hook(self.run_dir)
        return str(path)
