"""Fail-safe core: what a run (AC test, automatic load, EV simulator) does when something fails.

A fault never ends a run by itself any more. The run HOLDS:
  1. module OFF at once (confirmed, or re-sent until it is confirmed), the clock and SOC stop;
  2. the cause is repaired: the CAN adapter is reopened, the charger's BLE link reconnected, an
     alarm is waited out -- with a growing pause between attempts (Policy), never a fast loop;
  3. once the module answers, is confirmed OFF and has no alarm, and the charger answers with a
     plausible value, the run RESUMES from where it was, re-armed exactly like a start.
Only Stop / End / Power OFF ends it.

Every fault has a category (classify(), ALARM_CATEGORY):
  communication   CAN or BLE lost, stale / missing readings            resume by itself, no limit
  recoverable     mains or DC supply gone, a set-point not confirmed,  resume by itself, no limit
                  an implausible reading, a software exception
  hardware        module fault / protection, over-temperature, fan...  resume by itself after the alarm
                  stayed away for hw_stable_s, at most hw_max_per_hour times an hour; then latched
  critical        over-current trip, DC short circuit / over-voltage,  LATCHED: module OFF until the
                  emergency stop, module OFF not confirmed, an         operator presses Acknowledge
                  unknown alarm                                        and resume AND the alarm is gone
A latched run stays latched across a restart of the app. Nothing here bypasses an interlock: a
run never switches ON with an alarm present.
"""
from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass, fields
import logging
import threading
import time
import traceback
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from rootline_common import timeutil

import can_hold
import logfile

log = logging.getLogger("load_sim.events")

COMMUNICATION, RECOVERABLE, HARDWARE, CRITICAL = "communication", "recoverable", "hardware", "critical"
_SEVERITY = (COMMUNICATION, RECOVERABLE, HARDWARE, CRITICAL)        # least to most serious

#: The module's alarms (smr_can STATUS_BITS / INV_BITS, severity "critical" there = not allowed to
#: run). An alarm missing here counts as CRITICAL.
ALARM_CATEGORY: Dict[str, str] = {
    "CAN communication lost": COMMUNICATION,
    "AC input phase lost": RECOVERABLE, "AC input under-voltage": RECOVERABLE,
    "AC grid fail": RECOVERABLE, "PLL fault": RECOVERABLE,
    "AC input over-voltage": HARDWARE, "Islanding detected": HARDWARE,
    "Module fault": HARDWARE, "Module protection": HARDWARE, "Fan fault": HARDWARE,
    "Over-temperature": HARDWARE, "Discharge abnormal": HARDWARE,
    "DC over-voltage": CRITICAL, "DC short circuit": CRITICAL, "Emergency stop": CRITICAL,
    "Module ID repeated": CRITICAL, "Off-grid AC overload": CRITICAL, "Off-grid mode with grid present": CRITICAL,
}

CONFIRM_S = 1.5             # the module must confirm ON / OFF / a current within this
OFF_TRIES = 5               # OFF not confirmed this many times while CAN works = critical
DEAD_LOAD_S = 10.0          # ON was confirmed, but the module is off and draws nothing for this long
DEAD_LOAD_MIN_A = 2.0       # ... judged only at a set-point of at least this
HEALTHY_S = 300.0           # a run this long without a fault starts again at the shortest retry pause


def alarm_category(labels: List[str]) -> str:
    """The most serious category among these alarms."""
    return max((ALARM_CATEGORY.get(label, CRITICAL) for label in labels), key=_SEVERITY.index)


class RunFault(RuntimeError):
    """The run must switch the module OFF. `category` decides how it may go on."""

    def __init__(self, text: str, category: str = RECOVERABLE, cause: str = "module") -> None:
        super().__init__(text)
        self.category, self.cause = category, cause


@dataclass(frozen=True)
class Fault:
    category: str
    cause: str                  # can / ble / reading / alarm / supply / module / trip / software / restart
    text: str
    detail: str = ""            # traceback of an unexpected exception


def classify(exc: BaseException, can_down: bool) -> Fault:
    """Any exception of a run -> Fault. Exceptions without a category are software errors."""
    category, text = getattr(exc, "category", None), str(exc) or type(exc).__name__
    if category == CRITICAL:                        # never downgraded, CAN or no CAN
        return Fault(CRITICAL, exc.cause, text)
    if can_down:                                    # whatever it looked like, CAN is the cause
        return Fault(COMMUNICATION, "can", text)
    if category is not None:
        return Fault(category, exc.cause, text)
    return Fault(RECOVERABLE, "software", f"Unexpected {type(exc).__name__}: {exc}",
                 "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))


#: name: (minimum, maximum, default)
POLICY_LIMITS: Dict[str, Tuple[float, float, float]] = {
    "retry_min_s": (1, 600, 5), "retry_max_s": (5, 3600, 60),
    "hw_stable_s": (5, 3600, 60), "hw_max_per_hour": (0, 60, 3),
    "can_reopen_s": (5, 3600, 30), "checkpoint_s": (1, 60, 5),
    "resume_delay_s": (0, 600, 15), "resume_max_age_h": (0, 720, 72),
}


@dataclass(frozen=True)
class Policy:
    retry_min_s: float = 5.0         # first pause before a recovery attempt; doubles up to ...
    retry_max_s: float = 60.0        # ... this
    hw_stable_s: float = 60.0        # a hardware alarm must be gone this long
    hw_max_per_hour: float = 3       # more hardware faults than this in an hour = latched
    can_reopen_s: float = 30.0       # module silent this long: close and reopen the CAN adapter
    checkpoint_s: float = 5.0        # how often the session file is written
    resume_delay_s: float = 15.0     # countdown before an interrupted run resumes when the app starts
    resume_max_age_h: float = 72.0   # interrupted longer ago than this: ask instead of resuming
    auto_resume_start: bool = True   # resume an interrupted run when the app starts

    @classmethod
    def from_dict(cls, raw: Dict[str, Any], strict: bool = False) -> "Policy":
        """`strict` (the screen): a bad value raises ValueError. Otherwise it becomes the default."""
        out: Dict[str, Any] = {}
        for f in fields(cls):
            if f.name not in raw:
                continue
            if f.name == "auto_resume_start":
                out[f.name] = raw[f.name] is not False
                continue
            low, high, default = POLICY_LIMITS[f.name]
            try:
                value = float(raw[f.name])
                if not low <= value <= high:
                    raise ValueError
            except (TypeError, ValueError):
                if strict:
                    raise ValueError(f"{f.name} must be {low:g} to {high:g}.") from None
                value = default
            out[f.name] = value
        policy = cls(**out)
        if policy.retry_max_s < policy.retry_min_s:
            if strict:
                raise ValueError("The longest retry pause must not be shorter than the first one.")
            return cls(**{**out, "retry_min_s": 5.0, "retry_max_s": 60.0})
        return policy

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class EventLog:
    """events.log in the Rootline session folder: starts, stops, alarms, exceptions, recovery
    attempts and resumes, one line each (ISO time with offset), with the step the run was at.
    Small, and (unlike the bus log) never deleted by the size cap. Every entry also goes to the
    app log (LOAD-SIM.log). Entries made while no session is open (app start, "a run was cut off,
    resuming in 30 s") are held and written at the top of the next session's events.log (flush()).
    A write error is counted by logfile [B3-001]."""

    HELD_MAX = 500

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held: Deque[str] = deque(maxlen=self.HELD_MAX)

    def flush(self) -> None:
        """A session has just opened: the entries held since the last one go into it."""
        with self._lock:
            while self._held and logfile.event(self._held[0]):
                self._held.popleft()

    def write(self, who: str, where: str, text: str, detail: str = "") -> None:
        line = f"{timeutil.iso(timeutil.now())}  {who:<5}  {where:<34}  {text}\n"
        if detail:
            line += "".join(f"    {part}\n" for part in detail.rstrip().splitlines())
        log.info("%s  %s  %s%s", who, where, text, f"\n{detail.rstrip()}" if detail else "")
        with self._lock:
            if self._held:              # keep the order: older held entries first
                while self._held and logfile.event(self._held[0]):
                    self._held.popleft()
            if self._held or not logfile.event(line):     # never raises: a write error is counted
                self._held.append(line)


class Recovery:
    """The hold state of one run. `wait()` runs on the run's own thread; latch(), request_resume()
    and snapshot() on any thread."""

    def __init__(self, policy: Policy, saved: Optional[Dict[str, Any]] = None,
                 on_latch: Callable[[str], None] = lambda text: None) -> None:
        self.policy, self._on_latch = policy, on_latch
        self.auto_resume = True
        self.holding = self.latched = False
        self.fault: Optional[Fault] = None
        self.since: Optional[float] = None
        self.since_wall = ""
        self.waiting_for = ""                       # why it has not resumed yet
        self.attempts = 0                           # recovery attempts in this hold
        self.stable_s = can_hold.STABLE_S
        self._next_try = 0.0
        self._delay = 0.0
        self._resumed_at: Optional[float] = None
        self._resume = threading.Event()
        saved = saved or {}
        self.count = int(saved.get("can_count", 0))        # how many times CAN was lost
        self.can_s = float(saved.get("can_s", 0.0))
        self.total_s = float(saved.get("total_s", 0.0))    # time held, any cause
        self.counts: Dict[str, int] = dict(saved.get("counts") or {})
        self._hw_times: Deque[float] = deque(saved.get("hw_times") or [], maxlen=100)    # wall clock

    def export(self) -> Dict[str, Any]:
        """What must survive a restart."""
        return {"can_count": self.count, "can_s": self.can_s, "total_s": self.total_s,
                "counts": dict(self.counts), "hw_times": list(self._hw_times)}

    def latch(self, text: str, note: Callable[..., None]) -> None:
        if not self.latched:
            self.latched = True
            self.fault = Fault(CRITICAL, self.fault.cause if self.fault else "alarm", text)
            self._resume.clear()
            self._on_latch(text)                    # on disk first: a crash must not turn it into a resume
            note(f"LATCHED (critical): {text} The module stays OFF until the operator acknowledges it.")

    def _begin(self, fault: Fault, note: Callable[..., None]) -> None:
        now, p = time.monotonic(), self.policy
        self._resume.clear()
        self.waiting_for = "the module"              # until the first look at it: never "ready" by default
        self.holding, self.latched, self.fault, self.attempts = True, False, fault, 0
        self.since, self.since_wall = now, timeutil.now().strftime("%d %b %H:%M:%S")
        self.stable_s = p.hw_stable_s if fault.category == HARDWARE else can_hold.STABLE_S
        if fault.cause == "can":
            self.count += 1
        self.counts[fault.cause] = self.counts.get(fault.cause, 0) + 1
        # The first fault (or the first after a long healthy stretch) gets the shortest pause.
        if self._resumed_at is None or now - self._resumed_at >= HEALTHY_S:
            self._delay = 0.0 if fault.cause in ("can", "restart") else p.retry_min_s
        else:
            self._delay = min(p.retry_max_s, max(p.retry_min_s, self._delay * 2))
        self._next_try = now + self._delay
        if fault.category == HARDWARE:
            wall = time.time()
            while self._hw_times and wall - self._hw_times[0] > 3600:
                self._hw_times.popleft()
            self._hw_times.append(wall)
            if len(self._hw_times) > p.hw_max_per_hour:
                self.latch(f"{fault.text} ({len(self._hw_times)} hardware faults within an hour, "
                           f"limit {p.hw_max_per_hour:g})", note)
        elif fault.category == CRITICAL:
            self.latch(fault.text, note)

    def wait(self, run: "HeldRun", stop: threading.Event, fault: Fault, note: Callable[..., None]) -> bool:
        """Hold until the run may go on (True) or `stop` is set (False: end the run)."""
        self._begin(fault, note)
        good_since: Optional[float] = None
        try:
            while not stop.wait(can_hold.POLL_S):
                now = time.monotonic()
                critical = run.critical_alarms()
                if critical:
                    self.latch(f"Module alarm: {', '.join(critical)}.", note)
                ok, why = run.ready()
                good_since = (good_since or now) if ok else None
                asked = self._resume.is_set()
                if self.latched:
                    if not (asked and ok):
                        self.waiting_for = "the operator (Acknowledge and resume)" + (f"; also {why}" if why else "")
                        self._resume.clear()
                        continue
                    self.latched = False
                    self._hw_times.clear()
                    note("Acknowledged by the operator.")
                self.waiting_for = why
                if not ok:
                    self._resume.clear()
                    run.repair_can()
                    continue
                if not asked and not (self.auto_resume and now - good_since >= self.stable_s and now >= self._next_try):
                    continue
                self._resume.clear()
                self.attempts += 1
                try:
                    repaired, why = run.repair_link(stop)
                except Exception as exc:
                    repaired, why = False, f"{type(exc).__name__}: {exc}"
                if stop.is_set():
                    return False
                if repaired:
                    self._resumed_at = time.monotonic()
                    back = "CAN back" if fault.cause == "can" else "Recovered"
                    note(f"{back} after {self._resumed_at - self.since:.0f} s (attempt {self.attempts}): resuming "
                         f"({'asked by the operator' if asked else 'automatically'}).")
                    return True
                self.waiting_for = why
                self._delay = min(self.policy.retry_max_s, max(self.policy.retry_min_s, self._delay * 2))
                self._next_try = time.monotonic() + self._delay
                if self.attempts <= 5 or self.attempts % 10 == 0:       # days without a charger: no log flood
                    note(f"Recovery attempt {self.attempts} failed: {why} Next in {self._delay:g} s.")
            return False
        finally:
            held = time.monotonic() - (self.since or time.monotonic())
            self.total_s += held
            if fault.cause == "can":
                self.can_s += held
            self.holding, self.since, self.waiting_for = False, None, ""

    def request_resume(self, run: "HeldRun") -> Tuple[bool, str]:
        if not self.holding:
            return False, "It is not waiting."
        ok, why = run.ready()
        if not ok:
            return False, f"Cannot resume yet: {why}." + ("" if self.latched else " It resumes by itself once that is fixed.")
        self._resume.set()
        return True, "Resuming: load mode, cut-off, current, then ON."

    def snapshot(self) -> Dict[str, Any]:
        now, f = time.monotonic(), self.fault
        since = self.since
        return {"holding": self.holding, "latched": self.holding and self.latched,
                "category": f.category if f else "", "cause": f.cause if f else "", "reason": f.text if f else "",
                "since": self.since_wall, "held_s": round(now - since) if since is not None else 0,
                "waiting_for": self.waiting_for, "attempts": self.attempts,
                "next_try_s": max(0, round(self._next_try - now)) if self.holding else 0,
                "count": self.count, "counts": dict(self.counts), "total_s": round(self.total_s),
                "auto_resume": self.auto_resume, "stable_s": self.stable_s}

    def summary(self) -> str:
        """CAN, one line for the run's summary / PDF."""
        if not self.count:
            return "never lost"
        return f"lost {self.count} time(s), {self.can_s:.0f} s held in total (module OFF while held)"

    def faults_summary(self) -> str:
        """Every interruption, one line for the run's summary / PDF."""
        if not self.counts:
            return "none"
        return (", ".join(f"{n} x {cause}" for cause, n in sorted(self.counts.items()))
                + f"; {self.total_s:.0f} s held in total")


class HeldRun:
    """What the AC test, the automatic load and the EV simulator share: the hold, the confirmed OFF
    and the bookkeeping that lets the app save and restore them. A subclass sets session_kind,
    sim, state and _stop, and implements _note(), where(), progress()."""

    session_kind = ""                # load_sim's name for it: test / auto / ev
    sim: Any
    state: str
    _stop: threading.Event

    def _init_recovery(self, restore: Optional[Dict[str, Any]]) -> None:
        self.restore = restore                       # None = a fresh start; {} / {...} = resumed by the app
        self.recovery = Recovery(self.sim.policy, (restore or {}).get("recovery"),
                                 on_latch=lambda text: self.sim.checkpoint("latched", self, text))
        self.can = self.recovery                     # the name the reports and the screen grew up with
        self.suspending = False                      # the app is closing: this run is resumed next time
        self.outcome = ""                            # how the last switch-off went
        self._result: Optional[Tuple[str, str]] = None
        self._off_confirmed = False
        self._off_fails = 0
        self._off_tried = 0.0
        self._can_tried = time.monotonic()
        self._dead_since: Optional[float] = None

    # -- for the app ----------------------------------------------------------
    @property
    def held(self) -> bool:
        return self.state in ("can_lost", "recovering")

    @property
    def active(self) -> bool:
        return self.state in ("starting", "running") or self.held

    def where(self) -> str:
        return ""

    def progress(self) -> Dict[str, Any]:
        """The last committed execution point, for the session file."""
        return {"recovery": self.recovery.export()}

    def _record(self, text: str, detail: str = "") -> None:
        """Into the bus log and the event log."""
        self._note(text)
        self.sim.events.write(self.session_kind, self.where(), text, detail)

    def _finish(self, state: str, msg: str) -> None:
        """Record how the run ended; it is published after the module was switched off."""
        if self._result is None:
            self._result = (state, msg)

    def _stopped_text(self) -> str:
        return ("Interrupted: the app was closed. It resumes when Load_Sim starts again." if self.suspending
                else "Stopped by the operator.")

    def _publish_end(self) -> None:
        """Last step of every run: the final state, the event log, the session file."""
        state, msg = self._result or ("aborted", "ended without a result")
        self.state, self.message = state, msg
        self._record(f"Run ended, {state}: {msg} {self.outcome}".rstrip())
        self.sim.run_ended(self)

    # -- the hold ---------------------------------------------------------------
    def _hold(self, fault: Fault) -> bool:
        """Module OFF, repair, wait. True = go on (re-arm first). False = the operator ended it."""
        self.recovery.fault = fault                  # on screen while OFF is still being confirmed
        self.state = "can_lost" if fault.cause == "can" else "recovering"
        self._off_confirmed, self._off_fails, self._dead_since = False, 0, None
        self.outcome = self._safe_off()
        if fault.cause == "can":
            text = (f"CAN lost ({fault.text}). {self.outcome} Holding; resumes by itself once the module "
                    f"answers for {can_hold.STABLE_S:g} s.")
        elif fault.cause == "restart":
            text = f"{fault.text} Reconnecting the module and the charger first."
        else:
            text = f"FAULT ({fault.category}, {fault.cause}): {fault.text} {self.outcome} Holding."
        self._record(text, fault.detail)
        self._on_interrupted(fault)
        self.sim.checkpoint_soon()
        if not self.recovery.wait(self, self._stop, fault, self._record):
            self._finish("stopped", self._stopped_text() if self.suspending else
                         f"Ended by the operator while waiting for CAN ({fault.text})" if fault.cause == "can" else
                         f"Ended by the operator while recovering ({fault.text})")
            return False
        self.state = "running"
        self._on_resumed(fault)
        self.sim.checkpoint_soon()
        return True

    def _on_interrupted(self, fault: Fault) -> None:
        """Hook: the module is OFF, the run starts waiting."""

    def _on_resumed(self, fault: Fault) -> None:
        """Hook: the run goes on; it re-arms the module next."""

    def _check_load_on(self, set_a: Optional[float]) -> None:
        """The module switched itself off (a short CAN or supply dip) while the run believes it is ON:
        the test would go on for days without a load. Two signs together, so neither an unverified
        status bit nor a weak DC source alone can interrupt a run."""
        bus, now = self.sim.bus, time.monotonic()
        dead = ((set_a or 0.0) >= DEAD_LOAD_MIN_A and abs(bus.values.get("dc_a") or 0.0) < 0.2
                and any(label == "DC side off" for label, _sev in list(bus.flags)))
        self._dead_since = (self._dead_since or now) if dead else None
        if dead and now - self._dead_since >= DEAD_LOAD_S:
            raise RunFault(f"The module is off and draws nothing, although ON was confirmed and {set_a:g} A are set "
                           f"(for {DEAD_LOAD_S:g} s).")

    def critical_alarms(self) -> List[str]:
        bus = self.sim.bus
        if can_hold.down(bus):
            return []                            # old flags; ready() asks for fresh ones first
        return [label for label, sev in list(bus.flags)
                if sev == "critical" and ALARM_CATEGORY.get(label, CRITICAL) == CRITICAL]

    def ready(self) -> Tuple[bool, str]:
        """(True, '') when the module may be driven again: answering, confirmed OFF, no alarm."""
        bus, now = self.sim.bus, time.monotonic()
        if not self._off_confirmed and not can_hold.down(bus, now):
            if now - self._off_tried >= 1.0 and self.recovery.holding:
                self.outcome = self._safe_off()
                self._off_fails += not self._off_confirmed
                if self._off_fails >= OFF_TRIES:
                    self.recovery.latch(f"The module did not confirm OFF after {OFF_TRIES} tries. "
                                        "Check it before touching the setup.", self._record)
            if not self._off_confirmed:
                return False, "the module has not confirmed OFF"
        ok, why = can_hold.ready(bus, now)
        if not ok:
            return False, why
        why = self._not_ready()
        return not why, why

    def _not_ready(self) -> str:
        """Hook: more conditions before the run may go on ('' = none open)."""
        return ""

    def repair_can(self) -> None:
        """CAN is not usable: reopen a closed channel, or an adapter whose module stays silent."""
        bus, now = self.sim.bus, time.monotonic()
        if not can_hold.down(bus, now):
            return
        pause = self.recovery.policy.retry_min_s if not bus.connected else self.recovery.policy.can_reopen_s
        if now - max(self._can_tried, self.recovery.since or 0.0) < pause:
            return
        self._can_tried = now
        if bus.connected:
            self._record("The module is still silent: reopening the CAN adapter.")
            bus.request_reopen()
        else:
            why = self.sim.reopen_can()
            if why is not None:
                self._record(why or "CAN channel reopened.")
        self._can_tried = time.monotonic()

    def repair_link(self, stop: threading.Event) -> Tuple[bool, str]:
        """Hook: whatever else the run needs (the charger's BLE link). May take seconds."""
        return True, ""

    # -- module OFF ---------------------------------------------------------------
    def _safe_off(self) -> str:
        """OFF now, and wait for the module to confirm it (_off_confirmed). What happened, in words."""
        bus = self.sim.bus
        self._off_confirmed, self._off_tried = False, time.monotonic()
        if not bus.connected:
            return ("OFF could not be sent: the CAN channel is closed. The module switches itself off "
                    "within 10 s without CAN frames.")
        seen = bus.replies.get("onoff_set", 0)
        try:
            bus.off_now()
        except Exception as exc:
            return f"OFF NOT sent ({exc}). Check the module before touching the setup."
        if can_hold.down(bus):
            return ("CAN is down: OFF is queued for when it returns, and the module switches itself "
                    "off within 10 s without CAN frames. Check the module before touching the setup.")
        if self._confirmed_onoff("OFF", seen):
            self._off_confirmed = True
            return "Module OFF confirmed."
        return "Module OFF NOT confirmed within 1.5 s. Check the module before touching the setup."

    def _confirmed_onoff(self, want: str, seen: int) -> bool:
        """True once a NEW on/off confirmation (count above `seen`) says `want`."""
        bus = self.sim.bus
        deadline = time.monotonic() + CONFIRM_S
        while time.monotonic() < deadline:
            if bus.replies.get("onoff_set", 0) > seen and bus.values.get("onoff_set") == want:
                return True
            time.sleep(0.02)
        return False
