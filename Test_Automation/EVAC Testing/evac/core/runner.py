"""The test runner.

Lifecycle of one test (spec 6.4):
  requires -> enabled -> depends_on -> config/limits present -> instruments -> pre -> steps
  -> judge -> cleanup (always) -> result written to disk

* Every test runs in its own worker thread with a timeout; any exception becomes that test's
  verdict (traceback kept) and the run goes on. A failed test never stops the run.
* A link error (serial, BLE, CAN, WebSocket, VISA) reconnects the drivers and retries the test
  (``defaults.retries_on_link_error``) before it is marked ERROR.
* Cleanup always runs: the test's own cleanup plus the catalogue defaults (load off, EV to A,
  leakage off, IO restored, session stopped, changed config restored), each step guarded.
* The safety watchdog stops the load and fails the current test if current or temperature go
  above the absolute limits, or a link the test uses is lost for too long.
* Results are written after every test; ``run_state.json`` lets a crashed run resume.
* Retest (failed/error, all, selected) appends new attempts next to the originals.
"""
from __future__ import annotations

import ast
import logging
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable

from .. import netmode, paths
from ..catalogue import Catalogue, TestDef, compile_test
from ..clock import Clock
from ..expr import Call, Parsed, evaluate, source
from ..profile import SIM_DEFAULTS
from ..util import fmt
from . import registry
from .context import RunContext, TestContext
from .errors import (Cancelled, CatalogueError, EvacError, ExprError, InstrumentUnavailable, LinkError,
                     MissingConfig, NotMeasured, NotSupported, PromptTimeout, Rejected, SafetyTrip, StepFailed,
                     TestAborted, TestSkipped)
from .events import EventBus
from .model import JudgeResult, TestResult, Verdict
from .prompts import PromptBroker
from .results import RawLogs, ResultStore, close_if_crashed, now_iso

log = logging.getLogger(__name__)

NOT_RUN_ERRORS = (MissingConfig, InstrumentUnavailable, NotSupported)


# ============================================================================ judges
def eval_judge(ctx: TestContext, parsed: Parsed) -> JudgeResult:
    node = parsed.node
    top = None
    if isinstance(node, (ast.Call, ast.Name, ast.Attribute)):
        try:
            top = Call.from_node(node, parsed)
        except ExprError:
            top = None
    if top is not None and top.name in registry.JUDGES:
        out = registry.JUDGES[top.name].fn(ctx, *top.args, **top.kwargs)
        if isinstance(out, JudgeResult):
            out.src = parsed.src
            return out
        return JudgeResult(parsed.src, bool(out), out)
    measured = None
    limit = ""
    if isinstance(node, ast.Compare):
        measured = evaluate(node.left, parsed, ctx)
        limit = " ".join(f"{_op(op)} {source(c, parsed)}" for op, c in zip(node.ops, node.comparators))
        try:
            limit += f" (= {fmt(evaluate(node.comparators[-1], parsed, ctx))})"
        except EvacError:
            pass
    value = evaluate(node, parsed, ctx)
    return JudgeResult(parsed.src, bool(value), measured if measured is not None else value, limit)


def _op(op: ast.cmpop) -> str:
    return {ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">=", ast.Eq: "==", ast.NotEq: "!="}.get(type(op), "?")


def evaluate_judges(ctx: TestContext, test: TestDef) -> list[JudgeResult]:
    out = []
    for parsed in test.judges:
        ctx.check()
        try:
            out.append(eval_judge(ctx, parsed))
        except (NotMeasured, ExprError, Rejected, StepFailed, LinkError, TypeError, ValueError, KeyError) as exc:
            out.append(JudgeResult(parsed.src, None, None, "", f"{type(exc).__name__}: {exc}"))
    return out


def verdict_of(judges: list[JudgeResult]) -> tuple[Verdict, str]:
    if any(j.passed is False for j in judges):
        bad = [j.src for j in judges if j.passed is False]
        return Verdict.FAIL, "failed: " + "; ".join(bad)
    if any(j.passed is None for j in judges):
        bad = [f"{j.src} ({j.detail})" for j in judges if j.passed is None]
        return Verdict.ERROR, "not evaluable: " + "; ".join(bad)
    return Verdict.PASS, ""


# ============================================================================ sub-tests
def run_subtest(ctx: TestContext, test_id: str, judge: bool = True) -> Verdict:
    """run(X) / same_as(X) / trigger_fault(X): another test's pre + steps (+ judges) inside this one."""
    run = ctx.run
    sub = run.catalogue.by_id(test_id)
    if sub is None:
        raise ExprError(f"unknown test {test_id}")
    if sub.errors:
        raise MissingConfig(f"{test_id} has catalogue errors: {sub.errors[0].message}")
    if ctx.depth > 4:
        raise ExprError(f"run() nested too deep at {test_id}")
    mode = netmode.net_mode(run.cfg)
    if not sub.runs_in(mode):
        ctx.subresults[test_id] = Verdict.SKIPPED
        ctx.note(f"{test_id} skipped: {network_skip_reason(sub, mode)}")
        return Verdict.SKIPPED
    missing = [r for r in sub.requires_for(mode) if not run.flags.get(r)]
    if missing:
        ctx.subresults[test_id] = Verdict.SKIPPED
        ctx.note(f"{test_id} skipped: needs {', '.join(missing)}")
        return Verdict.SKIPPED
    check_config(run, sub)
    for name in instruments_needed(sub, mode):
        run.drivers.get(name)
    sub_ctx = TestContext(run, sub, ctx.result, parent=ctx)
    sub_ctx.meta["test_mark"] = ctx.meta.get("test_mark", 0)
    verdict = Verdict.PASS
    try:
        sub_ctx.run_steps(sub.calls("pre"), f"{test_id}.pre")
        sub_ctx.run_steps(sub.calls("steps"), f"{test_id}.steps")
        if judge:
            judges = evaluate_judges(sub_ctx, sub)
            verdict, reason = verdict_of(judges)
            ctx.result.tables.setdefault("subtests", []).append(
                {"key": test_id, "measured": verdict.value, "ok": verdict == Verdict.PASS,
                 "judges": [f"{'PASS' if j.passed else 'FAIL' if j.passed is False else 'ERROR'} {j.src} = {fmt(j.measured)}"
                            for j in judges]})
    except (StepFailed, Rejected) as exc:
        verdict = Verdict.FAIL
        ctx.note(f"{test_id}: {exc}")
    except NotMeasured as exc:
        verdict = Verdict.ERROR
        ctx.note(f"{test_id}: {exc}")
    ctx.subresults[test_id] = verdict
    return verdict


# ============================================================================ timeouts
#: step -> index of its duration argument (seconds); kw: keyword holding it
_DURATION_ARGS = {"wait": 0, "record": 0, "hold_no_trip": 1, "observe": 1, "session.run": 0, "poll": 0,
                  "csms.go_offline": 0, "uart.collect": 2, "uart.watch_reboot": 1, "measure_trip": 1,
                  "rms.wait_connected": 0, "rms.wait_telemetry": 0, "csms.wait_reconnect": 1, "csms.collect": 1,
                  "csms.expect": 1}
_DURATION_KW = {"uart.track": "timeout"}
#: steps whose duration is a run setting (or a typical value)
_PARAM_DURATION = {"csms.expect_tls_fail": ("tls_refuse_window_s", 60), "csms.expect_rejected_auth": ("", 60),
                   "csms.record_boot_times": ("", 90), "track_duty": ("", 180), "time_to": ("", 60),
                   "wait_expiry": ("reservation_expiry_s", 70), "csms.expect": ("", 30), "ble.fota": ("", 400),
                   "mains.cycle": ("", 30), "prog.write": ("", 30), "expect_fail": ("", 60),
                   "acsrc.ramp_up": ("", 200), "acsrc.ramp_down": ("", 200), "calibrate": ("", 60),
                   "check_charging": ("charging_wait_s", 30), "session.start": ("", 20)}


def estimate_duration(ctx: TestContext, calls: list[Call]) -> float:
    """Seconds the steps themselves ask for (waits, recordings, holds, loops), so a test's
    timeout is never shorter than its own steps. Unknown values count as 0."""
    total = 0.0
    for c in calls:
        try:
            if c.name == "repeat" and len(c.args) >= 2:
                n = float(c.args[0].value(ctx))
                total += n * (estimate_duration(ctx, c.args[1].steps()) + 30)
                continue
            if c.name == "for_each" and len(c.args) >= 3:
                items = c.args[1].value(ctx)
                n = len(items) if isinstance(items, (list, tuple)) else 1
                total += n * (estimate_duration(ctx, c.args[-1].steps()) + 60)
                continue
            if c.name in ("record",) and len(c.args) < 2:
                continue
            if c.name in ("run", "same_as", "trigger_fault") and c.args:
                sub = ctx.run.catalogue.by_id(str(c.args[0].value(ctx)))
                if sub is not None and sub.id != ctx.test.id:
                    total += estimate_duration(ctx, sub.calls("pre") + sub.calls("steps")) + 30
                continue
            if c.name in _PARAM_DURATION:
                key, default = _PARAM_DURATION[c.name]
                total += float(ctx.param(key, default)) if key else float(default)
                if c.name != "csms.expect" or len(c.args) < 2:
                    continue
            if c.name == "run_until_energy" and c.args:
                kwh = float(c.args[0].value(ctx))
                flags = ctx.run.flags
                kw = float(flags.get("i_max_a", 32)) * 230.0 * (3 if flags.get("three_phase") else 1) / 1000.0
                total += kwh / max(kw, 0.1) * 3600.0 * 1.5
                continue
            idx = _DURATION_ARGS.get(c.name)
            if idx is not None and len(c.args) > idx:
                v = c.args[idx].value(ctx)
                if isinstance(v, (int, float)):
                    if c.name == "csms.collect" and v <= 20:
                        hb = ctx.run.limits.get("heartbeat_s") or 60
                        total += float(v) * float(hb) * 1.2      # a count of periodic messages
                    else:
                        total += float(v)
            kw = _DURATION_KW.get(c.name)
            if kw and kw in c.kwargs:
                v = c.kwargs[kw].value(ctx)
                if isinstance(v, (int, float)):
                    total += float(v)
        except EvacError:
            continue
    return total


# ============================================================================ gates
def network_skip_reason(test: TestDef, mode: str) -> str:
    only = " / ".join(netmode.LABELS[m] for m in test.network)
    return (f"runs on {only} only; the OCPP network for this run is {netmode.LABELS[mode]} (cfg.net_mode), "
            "so it is skipped")


def instruments_needed(test: TestDef, mode: str | None = None) -> list[str]:
    """The instruments a test opens: its own, those of the steps it calls, and (given the OCPP
    network mode) the ones its ``network:`` section adds for that mode only."""
    names = test.instruments_for(mode) if mode else list(test.instruments)

    def walk(calls: list[Call]) -> None:
        for c in calls:
            inst = registry.instrument_for(c.name)
            if inst and inst not in names:
                names.append(inst)
            spec = registry.STEPS.get(c.name)
            if spec is None:
                continue
            nested = {i if i >= 0 else len(c.args) + i for i in spec.steps_args}
            for i, a in enumerate(c.args):
                if i in nested and a.is_list:
                    try:
                        walk(a.steps())
                    except ExprError:
                        pass
    for section in ("pre", "steps"):
        walk(test.calls(section))
    return [n for n in names if n != "manual" or "manual" in test.instruments or any(
        c.name.startswith("manual.") for c in test.calls("steps"))]


def check_config(run: RunContext, test: TestDef) -> None:
    for key in sorted(test.cfg_keys):
        if run.cfg.get(key) is None:
            raise MissingConfig(f"cfg.{key} is not set in the profile")
    for key in sorted(test.limit_keys):
        if key in run.limits and run.limits[key] is None:
            lim = run.catalogue.limits.get(key)
            raise MissingConfig(f"limits.{key} is null ({lim.src if lim else 'to fill'}): set it in the profile")


# ============================================================================ watchdog
class Watchdog(threading.Thread):
    def __init__(self, runner: "Runner") -> None:
        super().__init__(name="safety-watchdog", daemon=True)
        self.runner = runner
        self.stop_event = threading.Event()
        self.lost: dict[str, float] = {}
        self.trips: list[dict[str, Any]] = []
        self._last_meter = 0.0

    def run(self) -> None:
        rc = self.runner.rc
        while not self.stop_event.is_set():
            try:
                self.check()
            except Exception:
                log.exception("watchdog check failed")
            rc.clock.sleep(float(rc.param("watchdog_interval_s", 0.5)), self.stop_event)

    def readings(self) -> tuple[float | None, float | None]:
        rc = self.runner.rc
        current = temp = None
        w = rc.world
        if w is not None:
            w.update()
            cur = w.currents_true()
            current = max(cur) if cur else 0.0
            temp = w.ntc_reading()
        else:
            loaded = rc.drivers.loaded()
            uart = loaded.get("uart")
            if uart is not None:
                tt = uart.parser.state.get("track_temp") or {}
                temp = tt.get("ntc")
                i = tt.get("I_RPH")
                current = i if i is not None else current
            meter = loaded.get("modbus")
            if meter is not None and rc.clock.now() - self._last_meter >= 1.0:
                self._last_meter = rc.clock.now()
                try:
                    vals = meter.read("current")
                    vals = vals if isinstance(vals, list) else [vals]
                    current = max([float(v) for v in vals] + ([current] if current is not None else []))
                except Exception:
                    log.debug("an optional meter reading: the check goes on with the values it has", exc_info=True)  # reviewed
        if temp is not None and not (-30.0 <= float(temp) <= 140.0):
            temp = None                      # an open/shorted NTC is a sensor fault, not a temperature
        return current, temp

    def check(self) -> None:
        rc = self.runner.rc
        lim = rc.limits
        current, temp = self.readings()
        i_max = lim.get("wd_current_abs_max_a")
        t_max = lim.get("wd_temp_abs_max_c")
        if current is not None and i_max is not None and current > float(i_max):
            self.trip(f"current {current:.1f} A above the absolute limit {i_max} A")
            return
        if temp is not None and t_max is not None and float(temp) > float(t_max):
            self.trip(f"temperature {float(temp):.1f} °C above the absolute limit {t_max} °C")
            return
        ctx = rc.current
        if ctx is None or rc.in_expected_outage():
            self.lost.clear()
            return
        used = self.runner.used_instruments
        loss_s = float(lim.get("wd_link_loss_s") or 10)
        for name, drv in rc.drivers.loaded().items():
            if name not in used or not hasattr(drv, "link_ok"):
                continue
            try:
                ok = drv.link_ok()
            except Exception:
                ok = False
            if ok:
                self.lost.pop(name, None)
                continue
            since = self.lost.setdefault(name, rc.clock.now())
            self._reconnect(name, drv)
            if rc.clock.now() - since > loss_s:
                self.lost.pop(name, None)
                self.trip(f"link to {name} lost for more than {loss_s:g} s (reconnect failed)", link=True)

    def _reconnect(self, name: str, drv: Any) -> None:
        """Try to bring a dropped link back, in the background (one attempt at a time per link)."""
        busy = self.__dict__.setdefault("_busy", set())
        if name in busy:
            return
        busy.add(name)

        def go() -> None:
            try:
                drv.reconnect()
                self.runner.rc.publish("log", {"test": "watchdog", "level": "info", "text": f"{name} reconnected"})
            except Exception as exc:
                log.debug("watchdog reconnect %s: %s", name, exc)
            finally:
                busy.discard(name)
        threading.Thread(target=go, name=f"reconnect-{name}", daemon=True).start()

    def trip(self, reason: str, link: bool = False) -> None:
        rc = self.runner.rc
        if rc.safety.is_set():
            return
        rc.safety_reason = f"watchdog: {reason}"
        rc.safety.set()
        self.trips.append({"t": rc.clock.now(), "reason": reason, "test": rc.current.test.id if rc.current else ""})
        load = rc.drivers.loaded().get("load")
        if load is not None:
            try:
                load.off()
            except Exception:
                log.exception("watchdog: load off failed")
        rc.alert(f"SAFETY WATCHDOG: {reason}. Load switched off.", "danger")
        if rc.current is not None:
            rc.current.cancel_reason = rc.safety_reason
            rc.current.cancel.set()


# ============================================================================ monitor (CP-13)
class Monitor(threading.Thread):
    def __init__(self, runner: "Runner", test: TestDef) -> None:
        super().__init__(name="cp-monitor", daemon=True)
        self.runner = runner
        self.test = test
        self.stop_event = threading.Event()
        runner.rc.monitor_samples = []

    def run(self) -> None:
        rc = self.runner.rc
        last_ev, changed_at = None, 0.0
        while not self.stop_event.is_set():
            try:
                ctx = rc.current
                loaded = rc.drivers.loaded()
                ev = loaded.get("ev")
                e = str(ev.state) if ev is not None else None
                if e != last_ev:                 # the EV state just changed: let the charger settle
                    last_ev, changed_at = e, rc.clock.now()
                settle = float(rc.param("monitor_settle_s", 3.0))
                if ctx is not None and ctx.test.group in ("CP", "CHG") and not rc.in_expected_outage() \
                        and rc.clock.now() - max(rc.last_ev_change, changed_at) >= settle:
                    uart = loaded.get("uart")
                    if uart is not None and e is not None and uart.parser.uart_state is not None:
                        u = uart.parser.uart_state
                        if e in ("A", "B", "C", "D", "E"):
                            rc.monitor_samples.append({"t": rc.clock.now(), "test": ctx.test.id, "uart": u, "ev": e,
                                                       "ok": u == e})
            except Exception:
                log.exception("monitor")
            rc.clock.sleep(float(rc.param("monitor_interval_s", 1.0)), self.stop_event)


# ============================================================================ the runner
class Runner:
    def __init__(self, catalogue: Catalogue, profile: dict[str, Any], *, run_dir: Path | None = None,
                 bus: EventBus | None = None) -> None:
        """A new run is a new Rootline session [A3-001] (device = the charger serial); its folder is
        the run folder. ``run_dir``: an existing run (resume / retest), no new session. Raises
        DataRootNotSet / DataRootUnavailable when there is no usable data folder: nothing is written."""
        from ..profile import merged
        self.catalogue = catalogue
        self.profile = merged(profile)
        self.sim = self.profile.get("mode") == "sim"
        sim_cfg = self.profile.get("sim") or {}
        self.clock = Clock(float(sim_cfg.get("time_scale", 1000)) if self.sim else 1.0)
        self.bus = bus or EventBus(clock=self.clock)
        self.bus.clock = self.clock
        self.prompts = PromptBroker(self.bus, self.clock, float(self.profile["run"].get("prompt_timeout_s", 600)))
        serial = str((self.profile.get("cfg") or {}).get("dut_serial") or "UNKNOWN")
        self.resumed = run_dir is not None
        self.session: Any = None
        if run_dir:
            self.run_dir = Path(run_dir)
        else:
            from rootline_common.session import Session
            self.session = Session.start(paths.CODE, serial, meta={
                "variant": self.profile.get("variant"), "mode": self.profile.get("mode"),
                "profile": self.profile.get("name"), "simulated": self.sim})
            self.run_dir = self.session.dir
        self.store = ResultStore(self.run_dir)
        self.rc = RunContext(catalogue, self.profile, clock=self.clock, bus=self.bus, prompts=self.prompts,
                             run_dir=self.run_dir)
        self.rc.results = self.store.results
        self.rc.last_ev_change = 0.0
        self.rc.monitor_samples = []
        from ..drivers.base import DriverSet
        self.rc.drivers = DriverSet(self.rc, self.profile)
        self.used_instruments: set[str] = set()
        _orig_get = self.rc.drivers.get

        def tracked_get(name: str) -> Any:
            drv = _orig_get(name)
            self.used_instruments.add(name)
            return drv
        self.rc.drivers.get = tracked_get            # type: ignore[method-assign]
        from ..steps.session_steps import SessionTracker
        self.rc.session = SessionTracker(self.rc)
        self.bench = None
        self.raw = None
        self.watchdog: Watchdog | None = None
        self.monitor: Monitor | None = None
        self.status = "idle"
        self.current_id = ""
        self.lock = threading.RLock()
        self.post_tests: list[TestDef] = []
        self.monitor_tests: list[TestDef] = []
        self.on_finish: Callable[["Runner"], None] | None = None
        self._prepared = False

    # ----------------------------------------------------------------- setup / teardown
    def prepare(self) -> None:
        if self._prepared:
            return
        from ..profile import validate
        problems = validate(self.profile, self.catalogue)
        if problems:
            raise CatalogueError("; ".join(problems))
        from ..util import atomic_write_json
        atomic_write_json(self.run_dir / "profile.json", self.profile)
        self.raw = RawLogs(self.run_dir, self.bus, self.session)
        self.rc.rl_session = self.session             # drivers that write their own file report errors to it
        if self.sim:
            from ..sim.bench import SimBench
            self.bench = SimBench(self.rc)
            self.bench.start()
        self.watchdog = Watchdog(self)
        self.watchdog.start()
        self._prepared = True
        if not self.store.state.get("started"):
            self.store.save_state(started=now_iso(),
                                  variant=self.profile.get("variant"), serial=self.profile["cfg"].get("dut_serial"),
                                  mode=self.profile.get("mode"), status="prepared", profile_name=self.profile.get("name"))
        # mark the UART log at run start (run_start.x reads from here)
        try:
            if self.rc.drivers.available("uart"):
                self.rc.uart_run_mark = 0
        except Exception:
            log.debug("no UART driver: nothing to reset", exc_info=True)  # reviewed

    def shutdown(self) -> None:
        for t in (self.watchdog, self.monitor):
            if t is not None:
                t.stop_event.set()
        try:
            load = self.rc.drivers.loaded().get("load")
            if load is not None:
                load.off()
        except Exception:
            log.debug("best-effort load OFF in cleanup: the driver logs its own errors", exc_info=True)  # reviewed
        self.rc.drivers.close_all()
        if self.bench is not None:
            self.bench.stop()
        if self.raw is not None:
            self.raw.close()

    # ----------------------------------------------------------------- plan
    def plan(self, ids: list[str] | None = None) -> list[TestDef]:
        from ..profile import is_selected
        tests = [t for t in self.catalogue.tests if not t.is_template]
        if ids is not None:
            want = set(ids)
            return [t for t in tests if t.id in want or t.parent in want]
        return [t for t in tests if is_selected(self.profile, t)]

    def gate(self, test: TestDef) -> tuple[Verdict, str] | None:
        rc = self.rc
        if test.errors:
            return Verdict.NOT_RUN, "catalogue: " + "; ".join(i.message for i in test.errors)
        try:
            mode = netmode.net_mode(rc.cfg)
        except MissingConfig as exc:
            return Verdict.NOT_RUN, str(exc)
        if not test.runs_in(mode):
            return Verdict.SKIPPED, network_skip_reason(test, mode)
        missing = [r for r in test.requires_for(mode) if not rc.flags.get(r)]
        if missing:
            return Verdict.SKIPPED, f"not applicable to {rc.variant}: needs {', '.join(missing)}"
        for dep in test.depends_on:
            res = rc.latest(dep)
            if res is None:
                return Verdict.SKIPPED, f"depends on {dep}, which has not run"
            if res.verdict != Verdict.PASS:
                return Verdict.SKIPPED, f"depends on {dep} ({res.verdict.value})"
        try:
            check_config(rc, test)
        except MissingConfig as exc:
            return Verdict.NOT_RUN, str(exc)
        for name in instruments_needed(test, mode):
            try:
                rc.drivers.get(name)
            except InstrumentUnavailable as exc:
                return Verdict.NOT_RUN, str(exc)
        return None

    # ----------------------------------------------------------------- one test
    def execute(self, test: TestDef, *, retest: bool = False, trigger: str = "",
                trigger_alarms: list[str] | None = None, note: str = "") -> TestResult:
        rc = self.rc
        res = TestResult(test.id, test.name, test.group, test.level, description=test.description, attempt=self.store.next_attempt(test.id),
                         retest=retest, parent=test.parent, trigger=trigger, simulated=self.sim)
        if note:
            res.notes.append(note)
        res.started = self.clock.wall()
        t0 = self.clock.now()
        self.current_id = test.id
        self.used_instruments = set()
        if self.sim:
            # a saved profile's per-group scales add to the defaults (a group added later keeps its scale)
            scales = {**SIM_DEFAULTS["time_scale_by_group"],
                      **((self.profile.get("sim") or {}).get("time_scale_by_group") or {})}
            self.clock.set_scale(float(scales.get(test.group, (self.profile.get("sim") or {}).get("time_scale", 1000))))
        self.bus.publish("run", {"event": "test_start", "id": test.id, "name": test.name, "group": test.group,
                                 "level": test.level, "attempt": res.attempt})
        self.store.save_state(current=test.id)
        ctx: TestContext | None = None
        try:
            gate = self.gate(test)
            if gate is not None:
                res.verdict, res.reason = gate
            else:
                retries = test.link_retries if getattr(test, "link_retries", None) is not None else \
                    int(self.catalogue.defaults.get("retries_on_link_error", 2))
                for attempt in range(retries + 1):
                    res.judges, res.steps = [], []
                    ctx = TestContext(rc, test, res)
                    if trigger_alarms is not None:
                        ctx.vars["_trigger_alarms"] = list(trigger_alarms)
                    outcome = self._guarded(ctx, test)
                    if outcome == "link" and attempt < retries and not rc.stop_event.is_set():
                        res.notes.append(f"link error, reconnecting and retrying ({attempt + 1}/{retries}): {res.reason}")
                        self._cleanup(ctx, test)
                        rc.drivers.reconnect(sorted(self.used_instruments))
                        continue
                    break
        except Exception as exc:                  # the runner itself must never die
            res.verdict = Verdict.ERROR
            res.reason = f"internal error: {type(exc).__name__}: {exc}"
            res.error = traceback.format_exc()
            log.exception("test %s", test.id)
        finally:
            if ctx is not None:
                self._cleanup(ctx, test)
            res.vars = _jsonable_vars(ctx.vars if ctx else {})
            res.series = dict(ctx.series) if ctx else {}
            res.tables = {**(ctx.tables if ctx else {}), **res.tables}
            res.alarms = list(dict.fromkeys(ctx.alarms)) if ctx else []
            res.plot = test.plot
            res.finished = self.clock.wall()
            res.duration_s = round(self.clock.now() - t0, 3)
            rc.current = None
            rc.safety.clear()
            rc.safety_reason = ""
            self.store.add(res)
            self.bus.publish("result", {"id": res.id, "verdict": res.verdict.value, "reason": res.reason,
                                        "attempt": res.attempt, "retest": res.retest, "trigger": res.trigger,
                                        "duration_s": res.duration_s, "diagnosis": res.diagnosis,
                                        "observations": res.observations})
        return res

    def _guarded(self, ctx: TestContext, test: TestDef) -> str:
        """Run pre + steps + judges in a worker thread with the test's timeout. Returns
        'ok' | 'link' | 'error'. The verdict is written into ctx.result."""
        rc = self.rc
        res = ctx.result
        box: dict[str, Any] = {}

        def body() -> None:
            rc.current = ctx
            try:
                if rc.drivers.loaded().get("uart") is not None:
                    ctx.meta["test_mark"] = rc.drivers.loaded()["uart"].parser.mark
                csms = rc.drivers.loaded().get("csms")
                if csms is not None and csms.server is not None:
                    ctx.meta["csms_mark"] = csms.server.last_seq()
                ctx.run_steps(test.calls("pre"), "pre")
                ctx.run_steps(test.calls("steps"), "steps")
                judges = evaluate_judges(ctx, test)
                box["judges"] = judges
            except BaseException as exc:          # noqa: BLE001 - everything becomes a verdict
                box["exc"] = exc
                box["tb"] = traceback.format_exc()

        worker = threading.Thread(target=body, name=f"test-{test.id}", daemon=True)
        timeout = float(test.timeout_s or self.catalogue.defaults.get("timeout_s", 120))
        need = estimate_duration(ctx, test.calls("pre") + test.calls("steps"))
        if need > 0 and need * 1.2 + 30 > timeout:
            res.notes.append(f"timeout raised from {timeout:g} s to {need * 1.2 + 120:.0f} s: the steps themselves "
                             f"take about {need:.0f} s")
            timeout = need * 1.2 + 120
        start = self.clock.now()
        paused = 0.0
        worker.start()
        while worker.is_alive():
            worker.join(0.05)
            if rc.pause_event.is_set():
                p0 = self.clock.now()
                while rc.pause_event.is_set() and not rc.stop_event.is_set():
                    time.sleep(0.05)
                paused += self.clock.now() - p0
            if self.clock.now() - start - paused > timeout and worker.is_alive():
                ctx.cancel_reason = f"timeout after {timeout:g} s"
                ctx.cancel.set()
                self.prompts.cancel_all()
                worker.join(5.0)
                if worker.is_alive():
                    res.notes.append("a step did not stop after the timeout; it was abandoned")
                box.setdefault("exc", Cancelled(ctx.cancel_reason))
                break
        exc = box.get("exc")
        if exc is None:
            res.judges = box.get("judges", [])
            res.verdict, res.reason = verdict_of(res.judges)
            if not res.judges:
                res.verdict, res.reason = Verdict.PASS, "steps completed (no judge)"
            return "ok"
        return self._classify(exc, box.get("tb", ""), ctx)

    def _classify(self, exc: BaseException, tb: str, ctx: TestContext) -> str:
        res, rc = ctx.result, self.rc
        known = {k: getattr(exc, k, "") for k in ("cause", "fix")}
        if any(known.values()):
            res.diagnosis = {k: v for k, v in known.items() if v}
        if isinstance(exc, NOT_RUN_ERRORS):
            res.verdict, res.reason = Verdict.NOT_RUN, str(exc)
            return "error"
        if isinstance(exc, TestSkipped):
            res.verdict, res.reason = Verdict.SKIPPED, str(exc)
            return "error"
        if isinstance(exc, (StepFailed, Rejected)):
            res.verdict, res.reason = Verdict.FAIL, f"{type(exc).__name__}: {exc}"
            return "error"
        if isinstance(exc, LinkError):
            res.verdict, res.reason, res.error = Verdict.ERROR, f"link error: {exc}", tb
            return "link"
        if isinstance(exc, (Cancelled, SafetyTrip)):
            if rc.stop_event.is_set() and not rc.safety.is_set() and "timeout" not in str(exc):
                res.verdict, res.reason = Verdict.NOT_RUN, "run stopped by the engineer"
            else:
                res.verdict, res.reason = Verdict.ERROR, rc.safety_reason or str(exc)
            return "error"
        if isinstance(exc, (TestAborted, PromptTimeout, NotMeasured, ExprError)):
            res.verdict, res.reason = Verdict.ERROR, f"{type(exc).__name__}: {exc}"
            res.error = tb
            return "error"
        res.verdict, res.reason, res.error = Verdict.ERROR, f"{type(exc).__name__}: {exc}", tb
        log.error("test %s raised %s\n%s", ctx.test.id, exc, tb)
        return "error"

    def _cleanup(self, ctx: TestContext, test: TestDef) -> None:
        """The test's cleanup + catalogue defaults, each step guarded; instrument steps only run
        for instruments this test used. Then the implicit restores (AC source, CSMS baseline)."""
        rc = self.rc
        used = set(self.used_instruments)
        cctx = TestContext(rc, test, ctx.result)
        cctx.vars = ctx.vars
        cctx.meta = ctx.meta
        rc.current = cctx
        calls = list(test.calls("cleanup")) + list(self.catalogue.default_cleanup)
        # a test that asked the engineer to change the bench (heat gun, EPO, cable...) gets io.restore too
        prompted = any(str(s.get("src", "")).startswith("prompt(") for s in ctx.result.steps)

        def body() -> None:
            for call in calls:
                if cctx.cancel.is_set():
                    break
                inst = registry.instrument_for(call.name)
                if inst and inst not in used and not (inst == "io" and prompted):
                    continue
                try:
                    cctx.run_call(call, "cleanup")
                except Exception as exc:
                    ctx.result.notes.append(f"cleanup {call.src}: {type(exc).__name__}: {exc}")
            if "acsrc" in used:
                try:
                    rc.drivers.get("acsrc").nominal()
                except Exception as exc:
                    ctx.result.notes.append(f"cleanup acsrc: {exc}")
            if "csms" in used:
                self._csms_baseline(cctx)

        worker = threading.Thread(target=body, name=f"cleanup-{test.id}", daemon=True)
        rc.safety.clear()
        worker.start()
        limit = float(rc.param("cleanup_timeout_s", 60)) + (180 if "csms" in used else 0)
        start = self.clock.now()
        while worker.is_alive() and self.clock.now() - start < limit:
            worker.join(0.05)
        if worker.is_alive():
            cctx.cancel.set()
            self.prompts.cancel_all()
            worker.join(5.0)
            ctx.result.notes.append("cleanup did not finish in time")
            rc.alert(f"{test.id}: cleanup did not finish - check the bench", "danger")
            load = rc.drivers.loaded().get("load")
            if load is not None:
                try:
                    load.off()
                except Exception:
                    log.debug("best-effort load OFF in cleanup: the driver logs its own errors", exc_info=True)  # reviewed
        rc.current = None

    def _csms_baseline(self, ctx: TestContext) -> None:
        srv = self.rc.drivers.loaded().get("csms")
        if srv is None or srv.server is None:
            return
        s = srv.server
        s.clear_scripts()
        if s.offline:
            s.go_online()
        base_profile = int((self.profile["instruments"].get("csms") or {}).get("security_profile") or 0)
        if s.running and (s.profile != base_profile or s.scheme != ("wss" if base_profile >= 2 else "ws")):
            try:
                s.start("wss" if base_profile >= 2 else "ws", base_profile, "", "test_ca")
            except Exception as exc:
                ctx.result.notes.append(f"CSMS baseline restart: {exc}")
        if s.running and self.rc.flags.get("ocpp"):
            ctx.wait_until(lambda: s.connected, float(self.rc.param("ocpp_reconnect_wait_s", 150)), 0.5)
        from ..steps.csms_steps import undo_all
        if s.connected:
            ctx.result.notes.extend(undo_all(self.rc, s, float(self.rc.param("ocpp_reply_s", 30))))
        elif self.rc.__dict__.get("csms_undo"):
            ctx.result.notes.append("CSMS cleanup skipped (charger not connected): "
                                    + ", ".join(a for a, _ in self.rc.csms_undo))
            self.rc.csms_undo.clear()

    # ----------------------------------------------------------------- the whole run
    def run(self, ids: list[str] | None = None, *, resume: bool = False) -> None:
        rc = self.rc
        try:
            self.prepare()
        except Exception as exc:
            self.status = "error"
            rc.alert(f"run not started: {exc}", "danger")
            self.store.save_state(status="error", error=str(exc))
            self.shutdown()
            self.end_session(f"run not started: {exc}")
            raise
        plan = self.plan(ids)
        done_ids = {r.id for r in self.store.results if r.reason != "not selected"} if resume else set()
        in_progress = self.store.state.get("current") if resume else None
        self.status = "running"
        self.store.save_state(status="running", plan=[t.id for t in plan])
        self.bus.publish("run", {"event": "run_start", "dir": str(self.run_dir), "tests": len(plan),
                                 "simulated": self.sim})
        try:
            self._setup_ocpp()
            self.monitor_tests = [t for t in plan if t.kind == "monitor"]
            self.post_tests = [t for t in plan if t.kind == "post"]
            for m in self.monitor_tests:
                if not self.gate(m):
                    self.monitor = Monitor(self, m)
                    self.monitor.start()
                    break
            triggered: set[str] = set()
            if not resume:
                self._record_unselected(plan)
            for test in plan:
                if rc.stop_event.is_set():
                    break
                if test.kind in ("monitor", "post"):
                    continue
                if test.id in done_ids and test.id != in_progress:
                    continue
                note = "resumed after an interrupted run" if resume and test.id == in_progress else ""
                sessions_before = len(rc.session.sessions)
                res = self.execute(test, note=note)
                triggered |= self._run_posts(test, res, sessions_before)
            self._finish_posts(triggered)
            self._finish_monitors()
            if rc.stop_event.is_set():
                self._mark_rest(plan, "run stopped by the engineer")
            self.status = "stopped" if rc.stop_event.is_set() else "done"
        except Exception as exc:
            log.exception("run loop")
            rc.alert(f"run loop error: {exc}", "danger")
            self.status = "error"
        finally:
            self._restore_run_config()
            self.store.save_state(status=self.status, current="")
            self._write_reports()
            self.end_session()
            self.bus.publish("run", {"event": "run_end", "status": self.status})
            if self.on_finish:
                try:
                    self.on_finish(self)
                except Exception:
                    log.exception("on_finish")

    def _restore_run_config(self) -> None:
        """Write back the charger's own run-level settings (its OCPP server) when the run ends."""
        rc = self.rc
        backup = rc.run_config_backup
        if not backup:
            return
        try:
            ble = rc.drivers.get("ble")
        except Exception as exc:
            rc.alert(f"the charger's OCPP server was not restored (BLE: {exc}); set it back by hand: {backup}")
            return
        for item, original in list(backup.items()):
            try:
                ble.write(item, original)
                backup.pop(item, None)
            except Exception as exc:
                rc.alert(f"could not restore {item} = {original!r} on the charger: {exc}")
        rc.ocpp_pointed_url = ""
        if not backup:
            rc.publish("log", {"test": "run", "level": "info", "text": "the charger's OCPP server setting was restored"})

    def _setup_ocpp(self) -> None:
        """Optional (run.ocpp_during_run): start the mock CSMS and point the charger at it, so every
        session's transactions are recorded (MTR-06, CHG-04/05 remote start/stop)."""
        rc = self.rc
        if not (rc.flags.get("ocpp") and rc.param("ocpp_during_run", False)):
            return
        setup = TestDef(id="SETUP", name="Run set-up: mock CSMS", group="SETUP", level="A",
                        steps=["csms.start(ws, profile=0)", "ble.set_ocpp_url(csms.url)"])
        compile_test(self.catalogue, setup)
        res = TestResult("SETUP", setup.name, "SETUP", "A", simulated=self.sim)
        ctx = TestContext(rc, setup, res)
        rc.current = ctx
        try:
            ctx.run_steps(setup.calls("steps"))
            srv = rc.drivers.get("csms").server
            if not ctx.wait_until(lambda: srv.connected, float(rc.param("ocpp_expect_s", 120)), 0.5):
                rc.alert("run set-up: the charger did not connect to the mock CSMS")
        except Exception as exc:
            rc.alert(f"run set-up (OCPP) failed: {exc}")
        finally:
            rc.current = None
            # the baseline URL must not be 'restored' away by config.restore later
            rc.config_backup.clear()

    def _record_unselected(self, plan: list[TestDef]) -> None:
        planned = {t.id for t in plan}
        for t in self.catalogue.tests:
            if t.is_template or t.id in planned or any(r.id == t.id for r in self.store.results):
                continue
            res = TestResult(t.id, t.name, t.group, t.level, description=t.description, verdict=Verdict.NOT_RUN, reason="not selected",
                             parent=t.parent, simulated=self.sim)
            res.started = res.finished = self.clock.wall()
            self.store.results.append(res)
        self.store.write()

    def _run_posts(self, test: TestDef, res: TestResult, sessions_before: int) -> set[str]:
        fired: set[str] = set()
        for post in self.post_tests:
            if post.group != test.group or post.id == test.id or self.rc.stop_event.is_set():
                continue
            if post.id.startswith("PROT") or "alarm" in " ".join(post.judge):
                if not res.alarms:
                    continue
                self.execute(post, trigger=test.id, trigger_alarms=res.alarms)
            else:
                if len(self.rc.session.sessions) <= sessions_before:
                    continue
                self.execute(post, trigger=test.id)
            fired.add(post.id)
        return fired

    def _finish_posts(self, triggered: set[str]) -> None:
        for post in self.post_tests:
            if post.id in triggered or any(r.id == post.id for r in self.store.results):
                continue
            gate = self.gate(post)
            res = TestResult(post.id, post.name, post.group, post.level, description=post.description, simulated=self.sim,
                             attempt=self.store.next_attempt(post.id))
            res.verdict, res.reason = gate if gate else (Verdict.NOT_RUN, "no test in its group triggered it")
            res.started = res.finished = self.clock.wall()
            self.store.add(res)

    def _finish_monitors(self) -> None:
        if self.monitor is not None:
            self.monitor.stop_event.set()
        for m in self.monitor_tests:
            gate = self.gate(m)
            res = TestResult(m.id, m.name, m.group, m.level, description=m.description, simulated=self.sim, attempt=self.store.next_attempt(m.id))
            res.started = self.clock.wall()
            if gate:
                res.verdict, res.reason = gate
            else:
                ctx = TestContext(self.rc, m, res)
                res.judges = evaluate_judges(ctx, m)
                res.verdict, res.reason = verdict_of(res.judges)
                res.tables = dict(ctx.tables)
            res.finished = self.clock.wall()
            self.store.add(res)

    def _mark_rest(self, plan: list[TestDef], reason: str) -> None:
        have = {r.id for r in self.store.results}
        for t in plan:
            if t.id not in have:
                res = TestResult(t.id, t.name, t.group, t.level, description=t.description, verdict=Verdict.NOT_RUN, reason=reason,
                                 parent=t.parent, simulated=self.sim)
                res.started = res.finished = self.clock.wall()
                self.store.results.append(res)
        self.store.write()

    def end_session(self, reason: str = "") -> None:
        """End the run's Rootline session from the run status: done -> completed, stopped -> aborted,
        anything else -> failed. A later retest in the same folder adds results, not a session."""
        s = self.session
        if s is None or s.finished:
            return
        counts: dict[str, int] = {}
        for r in self.store.latest().values():
            counts[r.verdict.value] = counts.get(r.verdict.value, 0) + 1
        summary = {"runStatus": self.status, "verdicts": counts}
        try:
            if self.status == "done":
                s.finish("completed", summary)
            elif self.status == "stopped":
                s.abort(reason or "run stopped by the engineer")
            else:
                s.mark_failed(reason or f"run ended with status {self.status!r}")
                s.finish("failed", summary)
        except OSError:
            log.exception("could not end the session %s", self.run_dir)

    def abort_session(self, reason: str) -> None:
        """EVAC is closing during a run: stop it and end the session as aborted."""
        self.stop()
        if self.session is not None and not self.session.finished:
            try:
                self.session.abort(reason)
            except OSError:
                log.exception("could not end the session %s", self.run_dir)

    def _write_reports(self) -> None:
        try:
            from ..report.html import write_report
            write_report(self.run_dir, self.catalogue, self.store.results, self.profile)
        except Exception:
            log.exception("HTML report")
        try:
            from ..report.pdf import write_pdf
            write_pdf(self.run_dir, self.catalogue, self.store.results, self.profile)
        except Exception:
            log.exception("PDF report")

    # ----------------------------------------------------------------- retest
    def retest(self, mode: str = "failed", ids: list[str] | None = None) -> list[TestResult]:
        """mode 'failed' = FAIL + ERROR, 'all', or 'selected' (ids). Appends new attempts."""
        rc = self.rc
        rc.stop_event.clear()
        self.prepare()
        latest = self.store.latest()
        if mode == "failed":
            targets = [k.split("@")[0] for k, r in latest.items() if r.verdict in (Verdict.FAIL, Verdict.ERROR)]
        elif mode == "all":
            targets = [t.id for t in self.plan(None)]
        else:
            targets = list(ids or [])
        order = [t for t in self.catalogue.tests if t.id in set(targets) and not t.is_template]
        self.status = "retesting"
        self.store.save_state(status="retesting")
        out = []
        try:
            for t in order:
                if rc.stop_event.is_set():
                    break
                if t.kind == "monitor":
                    continue
                if t.kind == "post":
                    trig = next((r for r in reversed(self.store.results) if r.id == t.id and r.trigger), None)
                    trig_res = rc.latest(trig.trigger) if trig else None
                    out.append(self.execute(t, retest=True, trigger=trig.trigger if trig else "",
                                            trigger_alarms=trig_res.alarms if trig_res else None))
                    continue
                out.append(self.execute(t, retest=True))
        finally:
            self.status = "done"
            self.store.save_state(status="done")
            self._write_reports()
            self.bus.publish("run", {"event": "run_end", "status": "done", "retest": True})
        return out

    # ----------------------------------------------------------------- control
    def pause(self) -> None:
        self.rc.pause_event.set()
        self.bus.publish("run", {"event": "paused"})

    def resume_run(self) -> None:
        self.rc.pause_event.clear()
        self.bus.publish("run", {"event": "resumed"})

    def stop(self) -> None:
        self.rc.stop_event.set()
        self.rc.pause_event.clear()
        self.prompts.cancel_all()
        cur = self.rc.current
        if cur is not None:
            cur.cancel_reason = "run stopped by the engineer"
            cur.cancel.set()
        self.bus.publish("run", {"event": "stopping"})


def _jsonable_vars(v: dict[str, Any]) -> dict[str, Any]:
    from ..util import json_default
    import json
    out = {}
    for k, x in v.items():
        if k.startswith("_snap") or k in ("_iter_ok", "_iter_subfail"):
            if not k.startswith("_snap"):
                continue
        try:
            json.dumps(x, default=json_default)
            out[k] = x
        except (TypeError, ValueError):
            out[k] = fmt(x)
    return out


def resume(run_dir: Path, catalogue: Catalogue, bus: EventBus | None = None) -> Runner:
    """A Runner for an interrupted run folder (call .run(resume=True))."""
    from ..util import read_json
    profile = read_json(Path(run_dir) / "profile.json")
    if not isinstance(profile, dict):
        raise CatalogueError(f"{run_dir}: no profile.json")
    # The interrupted run's session ended when its process did: record it as failed. The resumed
    # tests are added to the same folder (run_state.json says what was resumed).
    close_if_crashed(Path(run_dir), "EVAC closed during the run (resumed later in this folder)")
    return Runner(catalogue, profile, run_dir=Path(run_dir), bus=bus)
