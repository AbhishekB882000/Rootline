"""Run-level and test-level contexts: what steps and judges see.

``RunContext`` holds the catalogue, profile, drivers, clock, event bus, prompts, the simulated
world (dry runs) and the results so far. ``TestContext`` is created for every test: its own
variables, the loop bindings, the cancel flag, the step log, recorded series and tables."""
from __future__ import annotations

import logging
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from ..catalogue import Catalogue, TestDef
from ..expr import Arg, Call, Symbol, TestRef, looks_like_var
from ..util import as_number, fmt
from . import registry
from .errors import (Cancelled, ExprError, InstrumentUnavailable, MissingConfig, NotMeasured,
                     SafetyTrip)
from .model import TestResult, Verdict

log = logging.getLogger(__name__)

DRIVER_NAMESPACES = {"session", "csms", "ble", "uart", "meter", "ev", "prog", "rms", "scope", "load", "leak",
                     "io", "mains", "acsrc", "manual", "config"}
DATA_NAMESPACES = {"cfg", "limits", "variant", "run_start"}


class RunContext:
    def __init__(self, catalogue: Catalogue, profile: dict[str, Any], *, clock: Any, bus: Any, prompts: Any,
                 drivers: Any = None, world: Any = None, run_dir: Any = None) -> None:
        from ..profile import effective_limits
        self.catalogue = catalogue
        self.profile = profile
        self.variant = profile.get("variant", "")
        self.flags = catalogue.variant_flags(self.variant)
        self.limits = effective_limits(profile, catalogue)
        self.cfg: dict[str, Any] = dict(profile.get("cfg") or {})
        self.run_cfg: dict[str, Any] = dict(profile.get("run") or {})
        self.clock = clock
        self.bus = bus
        self.prompts = prompts
        self.drivers = drivers
        self.world = world
        self.run_dir = run_dir
        self.simulated = profile.get("mode") == "sim"
        self.stop_event = threading.Event()
        self.pause_event = threading.Event()       # set = paused
        self.safety = threading.Event()            # set = the watchdog tripped
        self.safety_reason = ""
        self.results: list[TestResult] = []
        self.current: "TestContext | None" = None
        self.alarms_run: list[str] = []
        self.uart_run_mark = 0
        self.session = None                        # SessionTracker, set by the runner
        self.rl_session: Any = None                # the run's Rootline session (set by the runner)
        self.lock = threading.RLock()
        self.expected_outage_until = 0.0           # mains.cut etc.: links may drop until then
        self.config_backup: dict[str, Any] = {}    # BLE values changed by tests: restored at cleanup
        # where the charger's OCPP connection points (server URL): set once for the mock CSMS and kept for
        # the whole run, the charger's own value written back when the run ends (Runner._restore_run_config)
        self.run_config_backup: dict[str, Any] = {}
        self.ocpp_pointed_url = ""
        self.notes: list[str] = []

    # ----------------------------------------------------------------- helpers
    def param(self, key: str, default: Any = None) -> Any:
        return self.run_cfg.get(key, default)

    def latest(self, test_id: str) -> TestResult | None:
        with self.lock:
            for r in reversed(self.results):
                if r.id == test_id:
                    return r
        return None

    def publish(self, channel: str, data: Any) -> None:
        if self.bus is not None:
            self.bus.publish(channel, data)

    def run_folder(self) -> Path:
        """The run's session folder. No run (an instrument test from the setup page): EvacError,
        never another folder [A1-002]."""
        if self.run_dir is None:
            from .errors import EvacError
            raise EvacError("no run folder: files are kept only during a run",
                            fix="Start a run to capture into its folder.")
        return Path(self.run_dir)

    def alert(self, text: str, level: str = "warning") -> None:
        log.warning("ALERT: %s", text)
        self.publish("alert", {"level": level, "text": text})

    def expect_outage(self, seconds: float) -> None:
        self.expected_outage_until = max(self.expected_outage_until, self.clock.now() + seconds)

    def in_expected_outage(self) -> bool:
        return self.clock.now() < self.expected_outage_until


class TestContext:
    """Everything a step or judge function receives as ``ctx``."""
    __test__ = False

    def __init__(self, run: RunContext, test: TestDef, result: TestResult, *, parent: "TestContext | None" = None,
                 deadline: float | None = None) -> None:
        self.run = run
        self.test = test
        self.result = result
        self.parent = parent
        self.vars: dict[str, Any] = parent.vars if parent is not None else {}
        self.meta: dict[str, Any] = parent.meta if parent is not None else {"loopvar": {}, "capture_re": {}}
        self.series: dict[str, list[Any]] = parent.series if parent is not None else {}
        self.tables: dict[str, Any] = parent.tables if parent is not None else {}
        self.subresults: dict[str, Verdict] = parent.subresults if parent is not None else {}
        self.alarms: list[str] = parent.alarms if parent is not None else []
        self.cancel = parent.cancel if parent is not None else threading.Event()
        self.cancel_reason = ""
        self.bind: dict[str, Any] = dict(parent.bind) if parent is not None else {}
        self.loop_stack: list[str] = []
        self.params: dict[str, Any] = dict(parent.params) if parent is not None else {}
        self.started = run.clock.now()
        self.deadline = deadline
        self.step_index = 0
        self.uart_mark: int | None = parent.uart_mark if parent is not None else None
        self.scope_armed: dict[str, Any] = {}
        self.depth = (parent.depth + 1) if parent is not None else 0

    # ----------------------------------------------------------------- shortcuts
    @property
    def clock(self) -> Any:
        return self.run.clock

    @property
    def world(self) -> Any:
        return self.run.world

    def now(self) -> float:
        return self.run.clock.now()

    def drv(self, name: str) -> Any:
        if self.run.drivers is None:
            raise InstrumentUnavailable(f"no drivers configured ({name})")
        return self.run.drivers.get(name)

    def has(self, name: str) -> bool:
        return self.run.drivers is not None and self.run.drivers.available(name)

    def cfg(self, key: str, default: Any = ...) -> Any:
        v = self.run.cfg.get(key)
        if v is None:
            if default is not ...:
                return default
            raise MissingConfig(f"cfg.{key} is not set in the profile")
        return v

    def limit(self, key: str) -> Any:
        if key not in self.run.limits:
            raise ExprError(f"unknown limit key 'limits.{key}'")
        v = self.run.limits[key]
        if v is None:
            lim = self.run.catalogue.limits.get(key)
            src = f" ({lim.src})" if lim and lim.src else ""
            raise MissingConfig(f"limits.{key} is null{src}: set it in the profile")
        return v

    def param(self, key: str, default: Any = None) -> Any:
        return self.run.param(key, default)

    def log(self, text: str, level: str = "info") -> None:
        getattr(log, level if level in ("debug", "info", "warning", "error") else "info")("%s: %s", self.test.id, text)
        self.result.notes.append(text) if level in ("warning", "note") else None
        self.run.publish("log", {"test": self.test.id, "level": level, "text": text})

    def note(self, text: str) -> None:
        if text not in self.result.notes:
            self.result.notes.append(text)

    def observe(self, nature: str, cause: str, fix: str) -> None:
        """A problem seen while the test goes on (it may still PASS): reported as nature / cause / fix."""
        obs = {"nature": nature, "cause": cause, "fix": fix}
        if obs not in self.result.observations:
            self.result.observations.append(obs)
        self.note(nature)

    # ----------------------------------------------------------------- flow control
    def check(self) -> None:
        if self.cancel.is_set():
            raise Cancelled(self.cancel_reason or "cancelled")
        if self.run.safety.is_set():
            raise SafetyTrip(self.run.safety_reason or "safety watchdog tripped")
        while self.run.pause_event.is_set():
            if self.cancel.is_set() or self.run.stop_event.is_set():
                raise Cancelled(self.cancel_reason or "stopped")
            time.sleep(0.05)
        if self.run.stop_event.is_set():
            raise Cancelled("run stopped by the engineer")

    def sleep(self, seconds: float) -> None:
        end = self.now() + max(0.0, float(seconds))
        while True:
            self.check()
            left = end - self.now()
            if left <= 0:
                return
            self.clock.sleep(min(left, max(0.05, left / 20)), self.cancel)

    def wait_until(self, predicate: Any, timeout_s: float, poll_s: float = 0.2) -> bool:
        end = self.now() + timeout_s
        while True:
            self.check()
            try:
                if predicate():
                    return True
            except (NotMeasured, KeyError):
                pass
            if self.now() >= end:
                return False
            self.clock.sleep(poll_s, self.cancel)

    def ask(self, kind: str, text: str, **kw: Any) -> dict[str, Any]:
        kw.setdefault("timeout_s", self.param("prompt_timeout_s", 600))
        return self.run.prompts.ask(kind, self.render(text), test_id=self.test.id, stop=self.cancel, **kw)

    def render(self, text: str) -> str:
        """Prompt text: ``{var}`` and ``limits.x`` / ``cfg.x`` replaced by their values."""
        import re

        def lim(m: Any) -> str:
            try:
                return fmt(self.run.limits.get(m.group(1))) if m.group(0).startswith("limits") else fmt(self.run.cfg.get(m.group(1)))
            except Exception:
                return m.group(0)
        out = re.sub(r"\b(?:limits|cfg)\.([A-Za-z_]\w*)", lim, str(text))

        def var(m: Any) -> str:
            k = m.group(1)
            if k in self.bind:
                return fmt(self.bind[k])
            if k in self.vars:
                return fmt(self.vars[k])
            return m.group(0)
        return re.sub(r"\{([A-Za-z_]\w*)\}", var, out)

    # ----------------------------------------------------------------- variables
    def set(self, target: Arg | str, value: Any) -> None:
        if isinstance(target, Arg):
            name, key = target.target(self)
        else:
            name, key = target, None
        if key is None:
            self.vars[name] = value
        else:
            bucket = self.vars.get(name)
            if not isinstance(bucket, dict):
                bucket = {}
                self.vars[name] = bucket
            bucket[key] = value
            if self.loop_stack:
                self.meta["loopvar"][name] = self.loop_stack[-1]
        self.run.publish("step", {"test": self.test.id, "var": name if key is None else f"{name}[{key}]",
                                  "value": fmt(value)})

    def get(self, name: str, default: Any = ...) -> Any:
        if name in self.bind:
            return self.bind[name]
        if name in self.vars:
            return self.vars[name]
        if default is not ...:
            return default
        raise NotMeasured(f"'{name}' was never measured")

    def record_series(self, name: str, t: float, value: Any) -> None:
        self.series.setdefault("time_s", [])
        self.series.setdefault(name, [])
        self.series[name].append(value)

    # ----------------------------------------------------------------- evaluator hooks
    def is_namespace(self, name: str, bind: dict[str, Any]) -> bool:
        if name in bind or name in self.bind or name in self.vars:
            return False
        return name in DATA_NAMESPACES or name in DRIVER_NAMESPACES

    def ns_attr(self, ns: str, attr: str, bind: dict[str, Any]) -> Any:
        if ns == "cfg":
            return self.cfg(attr)
        if ns == "limits":
            return self.limit(attr)
        if ns == "variant":
            if attr not in self.run.flags:
                raise ExprError(f"variant has no field '{attr}'")
            return self.run.flags[attr]
        if ns == "run_start":
            return self.run_start(attr)
        key = f"{ns}.{attr}"
        if key in self.vars:
            return self.vars[key]
        spec = registry.PROPS.get(key)
        if spec is not None:
            return spec.fn(self)
        raise NotMeasured(f"{key} was never measured")

    def get_attr(self, base: Any, attr: str) -> Any:
        if isinstance(base, dict):
            if attr in base:
                return base[attr]
            raise NotMeasured(f"no field '{attr}' in {fmt(base)}")
        if isinstance(base, TestRef):
            res = self.run.latest(base.id)
            if res is None or attr not in res.vars:
                raise NotMeasured(f"{base.id}.{attr} was never measured")
            return res.vars[attr]
        if isinstance(base, Symbol):
            raise NotMeasured(f"{base}.{attr} was never measured")
        if hasattr(base, attr):
            return getattr(base, attr)
        raise NotMeasured(f"{fmt(base)} has no '{attr}'")

    def resolve(self, name: str, bind: dict[str, Any]) -> Any:
        if name in bind:
            return bind[name]
        if name in self.bind:
            return self.bind[name]
        if name in self.vars:
            return self.vars[name]
        if name in ("true", "True"):
            return True
        if name in ("false", "False"):
            return False
        if name in ("null", "None", "none"):
            return None
        if name.endswith("_ms"):
            base = name[:-3]
            if base in self.vars:
                return _scale(self.vars[base], 1000.0)
        spec = registry.VALUES.get(name)
        if spec is not None and spec.extra.get("bare"):
            return spec.fn(self) if not spec.lazy else spec.fn(self, bind=bind)
        if name == "variant":
            return dict(self.run.flags)
        if name == "cfg":
            return dict(self.run.cfg)
        if name == "limits":
            return dict(self.run.limits)
        return Symbol(name)

    def call_value(self, name: str, args: list[Any], kwargs: dict[str, Any], argnodes: list[Arg],
                   bind: dict[str, Any]) -> Any:
        spec = registry.VALUES.get(name)
        if spec is None:
            raise ExprError(f"unknown function '{name}'")
        if spec.lazy:
            return spec.fn(self, *argnodes, bind=bind)
        return spec.fn(self, *args, **kwargs)

    def run_start(self, attr: str) -> Any:
        """``run_start.x``: the value the capture regex used for ``x`` had at the start of the run
        (the first match in the run's UART log)."""
        rx = self.meta["capture_re"].get(attr)
        if rx is None:
            raise NotMeasured(f"run_start.{attr}: no capture of '{attr}' in this test")
        uart = self.drv("uart")
        hit = uart.parser.search(rx, since=self.run.uart_run_mark, last=False)
        if hit is None:
            raise NotMeasured(f"run_start.{attr}: the pattern never matched in this run's UART log")
        from ..util import coerce
        return coerce(hit[0].group(1) if hit[0].groups() else hit[0].group(0))

    def num(self, value: Any, what: str = "value") -> float:
        if isinstance(value, Symbol) and looks_like_var(value):
            raise NotMeasured(f"'{value}' was never measured")
        try:
            return as_number(value)
        except TypeError:
            raise NotMeasured(f"{what} {fmt(value)} is not a number") from None

    # ----------------------------------------------------------------- step execution
    def run_steps(self, calls: list[Call], section: str = "steps") -> None:
        for call in calls:
            self.run_call(call, section)

    def run_call(self, call: Call, section: str = "steps") -> Any:
        self.check()
        spec = registry.STEPS.get(call.name)
        if spec is None:
            raise ExprError(f"unknown step '{call.name}'")
        self.step_index += 1
        t0 = self.now()
        entry: dict[str, Any] = {"section": section, "src": call.src, "t": round(t0 - self.started, 3),
                                 "depth": self.depth, "ok": True}
        self.run.publish("step", {"test": self.test.id, "step": call.src, "section": section,
                                  "index": self.step_index})
        try:
            out = spec.fn(self, *call.args, **call.kwargs)
            return out
        except Exception as exc:
            entry["ok"] = False
            entry["error"] = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            entry["dt"] = round(self.now() - t0, 3)
            if len(self.result.steps) < 5000:
                self.result.steps.append(entry)

    def trace(self) -> str:
        return traceback.format_exc()


def _scale(value: Any, k: float) -> Any:
    if isinstance(value, dict):
        return {key: _scale(v, k) for key, v in value.items()}
    if isinstance(value, list):
        return [_scale(v, k) for v in value]
    try:
        return as_number(value) * k
    except TypeError:
        return value
