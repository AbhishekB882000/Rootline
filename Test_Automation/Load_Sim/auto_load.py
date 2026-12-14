"""Automatic load: the module's DC sink current follows the charger's rated current (BLE).

Every interval (default 500 ms):
  1. read the charger's rated current over BLE: by default the DYNAMIC rated current
     10 AC 86 00, which falls as the charger heats up (or the fixed 10AC4F,
     chosen on screen); e.g. 42 00 00 00 = 32.0 A, 41 D0 00 00 = 26.0 A
  2. read its AC phase voltage(s) over BLE       10 AC 0A 00 (R); three-phase also 0B (Y), 0C (B)
  3. read the charger's MEASURED AC current over BLE   10 AC 14 00 (R); three-phase also A7 (Y), A9 (B)
  4. take the module's own DC voltage and current (CAN 11 01 / 11 02, polled by smr_can), fresh
  5. calculate the DC current that makes the same power as the rated AC current
  6. send it to the module and wait until the module CONFIRMS the value (its reply to 11 02)

The load is adjusted ONLY from the rated current (operator, 2026-11-14): nothing cuts it back.
The measured currents are safety checks that can only stop the run (once the module is ON):
  AC trip      measured AC current above rated by more than the trip margin, TRIP_CYCLES cycles
               in a row, judged only SETTLE_S after the set-point or the rated current last
               changed (the charger needs time to follow): stop, module OFF.
  DC trip      the module's measured DC current above its confirmed set-point by more than the
               trip margin (and DC_TRIP_MARGIN_A), TRIP_CYCLES cycles in a row: stop, module OFF.

Power
  Single-phase:  P_AC = V_R * I * PF
  Three-phase:   P_AC = PF * I * (V_R + V_Y + V_B)          phase by phase
  The charger's BLE protocol reports phase-to-neutral voltages only (10AC0A/0B/0C) and no
  line-to-line voltage, so sqrt(3) * V_LL is never formed from a phase voltage. For balanced
  phases the sum equals sqrt(3) * V_LL * I * PF; for unbalanced phases it stays correct.
  I is the rated current, taken as the current of every phase.
DC current
  P_DC = P_AC * efficiency - auxiliary power,   I_DC = P_DC / V_DC
  The set-point is I_DC rounded down to 10 mA and capped at the limit (and the module's maximum).

Like the AC test, the automatic load owns the module while it runs: load mode and the cut-off
first, the first current, then ON. The current is sent when it changes, and at least every
REFRESH_S. Any missing / stale / invalid reading, a BLE or CAN failure, a module alarm, an
unconfirmed current or an unexpected exception switches the module OFF (confirmed) and HOLDS the
run; recovery.py repairs the cause and resumes it, or latches it when the fault is critical (the
over-current trips are). Only the operator ends the run.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
import math
import threading
import time
import traceback
from typing import Any, Dict, List, Optional

import can_hold
import recovery as R
import smr_can as SMR
from ble_link import (DEFAULT_RATED, PHASE_CURRENTS, PHASE_VOLTAGES, RATED_COMMANDS, REQUEST_RETRIES,
                      REQUEST_TIMEOUT_S, BleError)

log = logging.getLogger(__name__)

SINGLE_PHASE, THREE_PHASE = "single", "three"
PHASE_NAMES = {SINGLE_PHASE: "Single-phase", THREE_PHASE: "Three-phase"}

# Plausibility limits for the charger readings. A value outside them stops the load.
RATED_CURRENT_RANGE = (1.0, 80.0)        # A, per phase
PHASE_VOLTAGE_RANGE = (80.0, 300.0)      # V, phase-to-neutral
AC_CURRENT_RANGE = (0.0, 100.0)          # A, measured per phase
DC_VOLTAGE_FALLBACK = (50.0, 1000.0)     # V, until the module reports its own range (11 30 / 11 31)

# The current checks (module ON).
TRIP_CYCLES = 3           # a trip needs this many over-limit cycles in a row (one noisy sample is ignored)
SETTLE_S = 1.5            # after the set-point or the rated current CHANGES, wait this long for the
                          # AC current to follow before the AC trip judges it (to tune on hardware)
DC_TRIP_MARGIN_A = 0.5    # DC trip margin is the larger of trip % of the set-point and this
DC_CURRENT_RANGE = (-100.0, 100.0)  # A, the module's measured DC current (negative in inverter mode)

# Editable settings: (minimum, maximum, default)
INTERVAL_MS = (200, 10000, 500)
POWER_FACTOR = (0.5, 1.0, 0.99)
EFFICIENCY_PCT = (50.0, 100.0, 100.0)
AUX_POWER_W = (0.0, 10000.0, 0.0)
CURRENT_LIMIT_A = (0.0, 90.0, 73.0)
CUTOFF_V = (1.0, 1000.0, 200.0)
TRIP_PCT = (1.0, 50.0, 10.0)

CONFIRM_S = R.CONFIRM_S   # the module must confirm a current / ON / OFF within this
# The real module (bench, 2026-11-13) works in 10 mA steps and may answer 1 count low:
# asked 25.335 A -> confirmed 25.330 A; 10 02 25.335 -> 25.334 A; cut-off 200 V -> 199.999 V.
SETPOINT_STEP = Decimal("0.01")   # A: set-points go out in the module's 10 mA steps (rounded down)
CONFIRM_TOLERANCE_A = 0.02        # A: a confirmation within this of what was sent counts
REFRESH_S = 5.0           # resend an unchanged current at least this often


class MeasurementError(ValueError):
    """A reading or result is missing, stale or out of range: the load must not be updated."""

    category, cause = R.COMMUNICATION, "reading"     # for recovery.classify()


class AutoFault(R.RunFault):
    """The module must be switched OFF; `category` says how the run may go on (recovery.py)."""


@dataclass(frozen=True)
class AutoSettings:
    phases: Optional[str]
    interval_s: float = INTERVAL_MS[2] / 1000
    power_factor: float = POWER_FACTOR[2]
    efficiency: float = EFFICIENCY_PCT[2] / 100
    aux_power_w: float = AUX_POWER_W[2]
    current_limit_a: float = CURRENT_LIMIT_A[2]
    cutoff_v: float = CUTOFF_V[2]
    trip_pct: float = TRIP_PCT[2]
    rated_cmd: str = DEFAULT_RATED          # which BLE command gives the rated current

    @property
    def stale_after_s(self) -> float:
        """Readings older than this are refused. The module's DC voltage is polled about
        every 0.8 s (so at least 2 s), plus the time BLE retries can add to one cycle."""
        return max(2 * self.interval_s, 2.0) + REQUEST_TIMEOUT_S * REQUEST_RETRIES

    def validate(self) -> "AutoSettings":
        checks = (
            (self.phases in PHASE_NAMES, "Select the charger configuration: single-phase or three-phase."),
            (INTERVAL_MS[0] <= self.interval_s * 1000 <= INTERVAL_MS[1],
             f"Polling interval must be {INTERVAL_MS[0]}-{INTERVAL_MS[1]} ms."),
            (POWER_FACTOR[0] <= self.power_factor <= POWER_FACTOR[1],
             f"Power factor must be {POWER_FACTOR[0]:g}-{POWER_FACTOR[1]:g}."),
            (EFFICIENCY_PCT[0] <= self.efficiency * 100 <= EFFICIENCY_PCT[1],
             f"Efficiency must be {EFFICIENCY_PCT[0]:g}-{EFFICIENCY_PCT[1]:g} %."),
            (AUX_POWER_W[0] <= self.aux_power_w <= AUX_POWER_W[1],
             f"Auxiliary power must be {AUX_POWER_W[0]:g}-{AUX_POWER_W[1]:g} W."),
            (CURRENT_LIMIT_A[0] < self.current_limit_a <= CURRENT_LIMIT_A[1],
             f"Current limit must be above 0 and at most {CURRENT_LIMIT_A[1]:g} A."),
            (CUTOFF_V[0] <= self.cutoff_v <= CUTOFF_V[1],
             f"Cut-off voltage must be {CUTOFF_V[0]:g}-{CUTOFF_V[1]:g} V."),
            (TRIP_PCT[0] <= self.trip_pct <= TRIP_PCT[1],
             f"Over-current trip margin must be {TRIP_PCT[0]:g}-{TRIP_PCT[1]:g} %."),
            (self.rated_cmd in RATED_COMMANDS, "Choose where the rated current comes from."),
        )
        for ok, message in checks:
            if not ok:
                raise ValueError(message)
        return self


@dataclass(frozen=True)
class Reading:
    value: Any
    at: float  # time.monotonic() when it was received


@dataclass(frozen=True)
class Result:
    ac_power_w: float
    dc_power_w: float
    dc_current_a: float  # before the limit
    setpoint_a: float    # what is sent to the module
    limited: bool
    imbalance_pct: float


def _checked(name, reading, low, high, unit, now, stale_after_s) -> float:
    if reading is None or reading.value is None:
        raise MeasurementError(f"{name} is missing.")
    value = reading.value
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        raise MeasurementError(f"{name} is not a number ({value!r}).")
    if now - reading.at > stale_after_s:
        raise MeasurementError(f"{name} is stale ({now - reading.at:.1f} s old, limit {stale_after_s:g} s).")
    if not low <= value <= high:
        raise MeasurementError(f"{name} {value:g} {unit} is outside {low:g}-{high:g} {unit}.")
    return float(value)


def calculate(settings: AutoSettings, rated_current: Reading, phase_voltages: List[Reading],
              dc_voltage: Reading, now: float, dc_range=DC_VOLTAGE_FALLBACK,
              current_cap: Optional[float] = None, target_a: Optional[float] = None,
              rated_range=RATED_CURRENT_RANGE) -> Result:
    """Raises MeasurementError instead of returning a current that must not be sent.

    The AC current per phase is the rated current, or `target_a` when given (the EV
    simulator's profile current, which may be 0 A); the rated reading is still checked."""
    stale = settings.stale_after_s
    current = _checked("Rated current", rated_current, *rated_range, "A", now, stale)
    if target_a is not None:
        current = _checked("Target current", Reading(target_a, now), *AC_CURRENT_RANGE, "A", now, stale)
    expected = 1 if settings.phases == SINGLE_PHASE else 3
    if len(phase_voltages) != expected:
        raise MeasurementError(f"{PHASE_NAMES[settings.phases]} needs {expected} phase voltage(s), "
                               f"got {len(phase_voltages)}.")
    volts = [_checked(f"{phase}-phase voltage", reading, *PHASE_VOLTAGE_RANGE, "V", now, stale)
             for phase, reading in zip("RYB", phase_voltages)]
    dc = _checked("DC voltage", dc_voltage, dc_range[0], dc_range[1], "V", now, stale)

    ac_power = settings.power_factor * current * sum(volts)
    dc_power = max(0.0, ac_power * settings.efficiency - settings.aux_power_w)
    dc_current = dc_power / dc
    if not math.isfinite(dc_current) or dc_current < 0:
        raise MeasurementError(f"Calculated DC current {dc_current!r} is invalid.")
    limit = settings.current_limit_a if current_cap is None else min(settings.current_limit_a, current_cap)
    limited = dc_current > limit
    target = min(dc_current, limit)
    setpoint = float(Decimal(repr(target)).quantize(SETPOINT_STEP, rounding=ROUND_DOWN))
    mean = sum(volts) / len(volts)
    imbalance = max(abs(v - mean) for v in volts) / mean * 100
    return Result(ac_power, dc_power, dc_current, setpoint, limited, imbalance)


def module_dc_range(values: Dict[str, Any]):
    """The module's own DC range once it has reported it, else the fallback."""
    lo = values.get("min_v") if isinstance(values.get("min_v"), float) and values["min_v"] > 0 else DC_VOLTAGE_FALLBACK[0]
    hi = values.get("max_v") if isinstance(values.get("max_v"), float) and values["max_v"] > 0 else DC_VOLTAGE_FALLBACK[1]
    return lo, hi


class AutoLoad(R.HeldRun):
    """One running (or finished) automatic load. The app keeps the last one for the screen.

    Hooks for a subclass (the EV simulator, ev_sim.py); the defaults are this class's own
    behaviour: `_target()` (the AC current to make, None = the rated current),
    `_trip_reference()` (what the AC trip compares the measured current with, None = no AC
    check this cycle), `rated_range` and `ac_trip_extra_a`."""

    rated_range = RATED_CURRENT_RANGE   # plausible rated-current readings; outside = stop
    ac_trip_extra_a = 0.0               # absolute margin added to the AC trip limit
    _ac_ref_name = "rated"              # how the AC trip message names its reference
    log_prefix = "Automatic load: "
    session_kind = "auto"

    def __init__(self, sim: Any, settings: AutoSettings, ble: Any, definitions: Dict[str, Any],
                 restore: Optional[Dict[str, Any]] = None) -> None:
        self.sim, self.settings, self.ble, self.definitions = sim, settings, ble, definitions
        self.state = "starting"          # starting / running / can_lost / recovering / stopped / aborted
        self._init_recovery(restore)
        self.message = ""
        saved = restore or {}
        self.cycles = int(saved.get("cycles", 0))
        self.overruns = int(saved.get("overruns", 0))
        self.ble_retries = int(saved.get("ble_retries", 0))    # GETs that needed to be sent again
        self.last: Dict[str, Any] = {}
        self.powered = False
        self._ac_over = self._dc_over = 0
        self._sent_a: Optional[float] = None
        self._sent_prev: Optional[float] = None
        self._sent_at = 0.0              # last send (changes and refreshes)
        self._changed_at = 0.0           # last time the set-point (or the rated current) CHANGED
        self._rated_seen: Optional[float] = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="auto-load", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=10)

    # -- the run ------------------------------------------------------------
    def _run(self) -> None:
        s = self.settings
        armed, next_due, last_start = False, time.monotonic(), None
        try:
            self._record(f"{'resumed' if self.restore is not None else 'started'}: {PHASE_NAMES[s.phases]}, "
                         f"every {s.interval_s * 1000:g} ms, PF {s.power_factor:g}, "
                         f"efficiency {s.efficiency * 100:g} %, aux {s.aux_power_w:g} W, limit {s.current_limit_a:g} A, "
                         f"cut-off {s.cutoff_v:g} V, over-current trip {s.trip_pct:g} %, rated current from {s.rated_cmd}")
            if self.restore is not None and not self._hold(R.Fault(R.COMMUNICATION, "restart", "Going on after a restart.")):
                return
            self.state = "running"
            next_due = time.monotonic()
            while not self._stop.is_set():
                if self._stop.wait(max(0.0, next_due - time.monotonic())):
                    break
                started = time.monotonic()
                # fixed rate; an overrun is followed straight away by the next cycle, never a burst
                next_due = max(next_due + s.interval_s, started)
                try:
                    if not armed:                    # load mode and cut-off first, while OFF
                        self._arm()
                        armed = True
                    sample = self._cycle()
                    if sample is None:               # Stop pressed mid-cycle: nothing was sent
                        break
                    if not self.powered:             # first current confirmed: now ON, once
                        self._switch(True)
                        self.powered = True
                except Exception as exc:             # ANY failure: OFF, repair, go on (recovery.py)
                    if self._stop.is_set():
                        break
                    fault = R.classify(exc, can_hold.down(self.sim.bus))
                    end = self._ending(fault)
                    if end is not None:              # it was finishing anyway: OFF is all that is left
                        self._record(f"FAULT ({fault.category}) while ending: {fault.text}", fault.detail)
                        self._finish(*end)
                        break
                    if not self._hold(fault):
                        break                        # ended by the operator while held
                    armed, next_due, last_start = False, time.monotonic(), None
                    continue
                sample["cycle_ms"] = round((time.monotonic() - started) * 1000)
                sample["period_ms"] = round((started - last_start) * 1000) if last_start is not None else None
                if sample["cycle_ms"] > s.interval_s * 1000:
                    self.overruns += 1
                last_start = started
                self.cycles += 1
                self.last = sample
                self._commit()
            self._finish("stopped", self._stopped_text())
        except Exception as exc:                     # a bug in the recovery itself: the app starts the run again
            self._finish("aborted", f"{type(exc).__name__}: {exc}")
            self.sim.events.write(self.session_kind, self.where(), "Unexpected exception", traceback.format_exc())
        finally:
            # Switch off FIRST, then publish the end: the screen never shows "stopped"
            # while the module is still on.
            self.outcome = self._safe_off()
            self._back_to_load()
            self._publish_end()

    def _arm(self) -> None:
        """Load mode and cut-off, module OFF; the next current is sent as if it were the first."""
        self.powered = False
        self._sent_a = self._sent_prev = None
        self._ac_over = self._dc_over = 0
        self._rated_seen = None
        self.sim.bus.set_mode(SMR.MODE_INVERTER)
        self.sim.bus.set_cutoff(self.settings.cutoff_v)
        self._changed_at = time.monotonic()

    def _ending(self, fault: R.Fault) -> Optional[tuple]:
        """Hook: (state, message) when the run was already ending as the fault came, else None."""
        return None

    def _commit(self) -> None:
        """Hook: a cycle is complete; remember the point a restart goes on from."""

    def _hold(self, fault: R.Fault) -> bool:
        self.powered = False                         # before the OFF: no soft stop on a dead module
        return super()._hold(fault)

    def _not_ready(self) -> str:
        dc_v = self.sim.bus.values.get("dc_v")
        low, high = module_dc_range(self.sim.bus.values)
        if not isinstance(dc_v, float) or not low <= dc_v <= high:
            return f"the DC voltage ({dc_v} V) is outside {low:g}-{high:g} V"
        if dc_v <= self.settings.cutoff_v:
            return f"the DC voltage {dc_v:g} V is not above the cut-off {self.settings.cutoff_v:g} V (DC source off?)"
        return ""

    def repair_link(self, stop: threading.Event) -> tuple:
        """The charger must answer with a plausible rated current; if not, reconnect BLE once."""
        why = ""
        for _ in range(2):
            self.ble = self.sim.ble
            if self.ble is None or not self.ble.connected:
                why = self.sim.ble_reconnect(stop)
                if why:
                    return False, why
                self.ble = self.sim.ble
            if stop.is_set():
                return False, "stopped"
            try:
                reading = Reading(self.ble.read_float(self.definitions["rated"]), time.monotonic())
                _checked("Rated current", reading, *self.rated_range, "A", reading.at, self.settings.stale_after_s)
                return True, ""
            except MeasurementError as exc:          # it answers, but is not ready to charge
                return False, str(exc)
            except BleError as exc:                  # connected, but silent: start the link afresh
                why = str(exc)
                self.sim.ble_drop()
        return False, why

    def _cycle(self) -> Optional[Dict[str, Any]]:
        s, bus, defs = self.settings, self.sim.bus, self.definitions
        self._health()
        rated = Reading(self._read(defs["rated"]), time.monotonic())
        headers = PHASE_VOLTAGES[:1] if s.phases == SINGLE_PHASE else PHASE_VOLTAGES
        volts = []
        for header in headers:
            if self._stop.is_set():
                return None
            volts.append(Reading(self._read(defs[header]), time.monotonic()))
        currents = []
        for header in (PHASE_CURRENTS[:1] if s.phases == SINGLE_PHASE else PHASE_CURRENTS):
            if self._stop.is_set():
                return None
            currents.append(Reading(self._read(defs[header]), time.monotonic()))
        if self._stop.is_set():
            return None
        now = time.monotonic()
        values = dict(bus.values)
        rated_a = _checked("Rated current", rated, *self.rated_range, "A", now, s.stale_after_s)
        amps = [_checked(f"{p}-phase current", r, *AC_CURRENT_RANGE, "A", now, s.stale_after_s)
                for p, r in zip("RYB", currents)]
        dc_meas = None
        if self.powered:                     # the module's own DC current, needed for the DC check
            dc_meas = abs(_checked("Measured DC current",
                                   Reading(values.get("dc_a"), bus.values_at.get("dc_a", 0.0)) if "dc_a" in values else None,
                                   *DC_CURRENT_RANGE, "A", now, s.stale_after_s))
        self._check_currents(self._trip_reference(rated_a), max(amps), dc_meas, now)
        if self.powered:
            self._check_load_on(self._sent_a)
        dc = Reading(values.get("dc_v"), bus.values_at.get("dc_v", 0.0)) if "dc_v" in values else None
        module_max = values.get("max_a") if isinstance(values.get("max_a"), float) and values["max_a"] > 0 else None
        phase_v = [_checked(f"{p}-phase voltage", r, *PHASE_VOLTAGE_RANGE, "V", now, s.stale_after_s)
                   for p, r in zip("RYB", volts)]
        target = self._target(rated_a, amps, phase_v, values, now)
        result = calculate(s, rated, volts, dc, time.monotonic(), module_dc_range(values), module_max,
                           target_a=target, rated_range=self.rated_range)
        if dc is not None and s.cutoff_v >= dc.value:
            raise AutoFault(f"Cut-off {s.cutoff_v:g} V is not below the DC voltage {dc.value:g} V: "
                            "the module would sink nothing. Set the cut-off a little below the DC source.",
                            cause="supply")
        sample = {"rated_a": rated.value, "volts": [r.value for r in volts], "dc_v": dc.value,
                  "ac_currents": amps, "ac_max_a": max(amps), "rated_cmd": s.rated_cmd,
                  "ac_power_w": round(result.ac_power_w, 1), "dc_power_w": round(result.dc_power_w, 1),
                  "dc_current_a": round(result.dc_current_a, 4), "setpoint_a": result.setpoint_a,
                  "confirmed_a": None, "limited": result.limited,
                  "imbalance_pct": round(result.imbalance_pct, 2), "measured_a": values.get("dc_a"),
                  "target_a": target}
        self.last = dict(sample)          # on screen even if the confirmation below fails
        sample["confirmed_a"] = self._send_current(result.setpoint_a)
        return sample

    # -- hooks (see the class docstring) ------------------------------------
    def _target(self, rated_a: float, ac_amps: List[float], phase_volts: List[float],
                values: Dict[str, Any], now: float) -> Optional[float]:
        return None                       # the automatic load makes the rated current

    def _trip_reference(self, rated_a: float) -> Optional[float]:
        return rated_a

    def _check_currents(self, rated: Optional[float], ac_a: float, dc_meas: Optional[float], now: float) -> None:
        """The two over-current trips (they only stop the run; nothing is cut back). Module ON only.
        `rated` is the AC reference (the rated current, or the EV simulator's last target)."""
        if not self.powered:
            return
        s = self.settings
        margin = s.trip_pct / 100
        # The AC current follows a change with a delay: judge it only once settled. A new rated
        # current counts as a change too, or a drop (32 -> 16 A) would read as an over-current
        # while the load is still at the old value.
        if rated is not None:
            if self._rated_seen is not None and abs(rated - self._rated_seen) > 0.01:
                self._changed_at = now
            self._rated_seen = rated
            settled = now - self._changed_at >= SETTLE_S
            if settled:
                self._ac_over = self._ac_over + 1 if ac_a > rated * (1 + margin) + self.ac_trip_extra_a else 0
                if self._ac_over >= TRIP_CYCLES:
                    raise AutoFault(f"AC current {ac_a:.2f} A stayed above the {self._ac_ref_name} {rated:g} A by "
                                    f"more than {s.trip_pct:g} % for {TRIP_CYCLES} cycles.", R.CRITICAL, "trip")
        if dc_meas is not None and self._sent_a is not None:
            # just after the set-point dropped, the module may still carry the previous value
            recent = now - self._changed_at < 2.0 and self._sent_prev is not None
            ref = max(self._sent_a, self._sent_prev) if recent else self._sent_a
            allowed = ref + max(ref * margin, DC_TRIP_MARGIN_A)
            self._dc_over = self._dc_over + 1 if dc_meas > allowed else 0
            if self._dc_over >= TRIP_CYCLES:
                raise AutoFault(f"Measured DC current {dc_meas:.2f} A stayed above the set-point {ref:.3f} A "
                                f"(allowed {allowed:.2f} A) for {TRIP_CYCLES} cycles.", R.CRITICAL, "trip")

    def _read(self, definition) -> float:
        """One BLE GET (one at a time), retried by the link when no reply comes; each retry is
        logged and counted. Only a GET that fails every attempt interrupts the load."""
        def retried(attempt: int, error: Exception) -> None:
            self.ble_retries += 1
            self._note(f"BLE: {error} Retry {attempt}/{REQUEST_RETRIES} ({definition.name}).")
        return self.ble.read_float(definition, on_retry=retried)

    def _health(self) -> None:
        snap = self.sim.bus.snapshot()
        if not snap["connected"]:
            raise AutoFault("The CAN channel was closed (Disconnect pressed?).")
        if not snap["answering"]:
            raise AutoFault("The module stopped answering on CAN.")
        bad = [f["label"] for f in snap["flags"] if f["sev"] == "critical"]
        if bad:
            raise AutoFault(f"Module alarm: {', '.join(bad)}.", R.alarm_category(bad), "alarm")

    def _send_current(self, amps: float) -> Optional[float]:
        """Send when changed (or every REFRESH_S) and wait for the module's confirmation."""
        bus = self.sim.bus
        now = time.monotonic()
        if self._sent_a is not None and abs(amps - self._sent_a) < 0.0005 and now - self._sent_at < REFRESH_S:
            return bus.values.get("limit_set")
        # A reply is NEW when the driver's confirmation count has gone up (timestamps can't tell:
        # the module answers within one tick of Windows' monotonic clock).
        seen = bus.replies.get("limit_set", 0)
        sent_at = time.monotonic()
        bus.set_current(amps)
        deadline = sent_at + CONFIRM_S
        while time.monotonic() < deadline:
            if self._stop.wait(0.02):
                break
            if (bus.replies.get("limit_set", 0) > seen
                    and abs((bus.values.get("limit_set") or 0) - amps) <= CONFIRM_TOLERANCE_A + 1e-9):
                if self._sent_a is None or abs(amps - self._sent_a) >= 0.0005:   # a change, not a refresh
                    self._sent_prev, self._changed_at = self._sent_a, sent_at
                self._sent_a, self._sent_at = amps, sent_at
                return bus.values["limit_set"]
        if self._stop.is_set():
            return None
        got = bus.values.get("limit_set") if bus.replies.get("limit_set", 0) > seen else None
        raise AutoFault(f"The module did not confirm the current {amps:.2f} A within {CONFIRM_S:g} s "
                        + (f"(it answered {got:.3f} A, more than {CONFIRM_TOLERANCE_A * 1000:g} mA off)."
                           if isinstance(got, float) else "(no reply to 11 02)."))

    def _switch(self, on: bool) -> None:
        bus = self.sim.bus
        seen = bus.replies.get("onoff_set", 0)
        bus.power(on)
        if not self._confirmed_onoff("ON" if on else "OFF", seen):
            raise AutoFault(f"The module did not confirm {'ON' if on else 'OFF'} within {CONFIRM_S:g} s.")

    def _back_to_load(self) -> None:
        """Forget the set-points, so a later manual Power ON needs a fresh Apply."""
        bus = self.sim.bus
        bus.commanded_mode = None
        bus.setpoints = {}

    def _note(self, text: str) -> None:
        try:
            self.sim.bus._note(self.log_prefix + text, "SYS")
        except Exception:
            log.debug("the note is for the screen log only", exc_info=True)  # reviewed

    # -- state --------------------------------------------------------------
    def where(self) -> str:
        return f"cycle {self.cycles}"

    def progress(self) -> Dict[str, Any]:
        return {**super().progress(), "cycles": self.cycles, "overruns": self.overruns, "ble_retries": self.ble_retries}

    def snapshot(self) -> Dict[str, Any]:
        s = self.settings
        return {"state": self.state, "active": self.active, "message": self.message, "outcome": self.outcome,
                "cycles": self.cycles, "overruns": self.overruns, "ble_retries": self.ble_retries,
                "last": dict(self.last), "recovery": self.recovery.snapshot(),
                "cfg": {"phases": s.phases, "interval_ms": round(s.interval_s * 1000), "power_factor": s.power_factor,
                        "efficiency_pct": round(s.efficiency * 100, 1), "aux_power_w": s.aux_power_w,
                        "current_limit_a": s.current_limit_a, "cutoff_v": s.cutoff_v, "trip_pct": s.trip_pct,
                        "rated_cmd": s.rated_cmd}}
