"""EV Simulator: the pure parts (no hardware, no UI, no clock), so they can be unit-tested.

  * the current target: I_target = min(charger offer, vehicle limit, load hardware maximum),
    and which side is limiting;
  * the charge profile: target_current(soc, elapsed_real_s, i_target, params) -> (A, phase);
  * the battery: SOC and energy per tick;
  * the end-of-run verdict.

Currents are AC amps PER PHASE (what the EV draws from the charger). ev_sim.py turns them into
the module's DC set-point through auto_load.calculate(), like the automatic load.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

RAMP_UP, BULK, TAPER, RAMP_DOWN, COMPLETE = "ramp-up", "bulk", "taper", "ramp-down", "complete"
RAMPUP_TIME, RAMPUP_SOC = "time", "soc"
RAMPUP_MODES = (RAMPUP_TIME, RAMPUP_SOC)
TIME_FACTORS = (1, 10, 60, 600)

#: IEC 61851-1: an EV may not be offered (and does not draw) less than 6 A. Used as the
#: charger "pause" threshold, and as the first step of the SOC-based ramp-up, which would
#: otherwise never start (0 A -> the SOC never moves -> still 0 A).
IEC_MIN_A = 6.0
#: The linear ramp-down to 0 A at 100 % makes the SOC approach 100 % ever more slowly; the
#: session counts as complete from here (shown as 100.0 %).
COMPLETE_SOC = 99.95

LIMIT_VEHICLE = "Limited by vehicle OBC"
LIMIT_CHARGER = "Limited by charger"
LIMIT_HARDWARE = "Limited by load hardware"


@dataclass(frozen=True)
class ProfileParams:
    start_soc: float = 0.0
    rampup_mode: str = RAMPUP_TIME
    rampup_time_s: float = 10.0          # real seconds
    rampup_end_soc: float = 2.0
    rampdown_start_soc: float = 99.0
    taper: bool = False
    taper_start_soc: float = 95.0
    taper_end_fraction: float = 0.10

    def validate(self) -> "ProfileParams":
        checks = (
            (0 <= self.start_soc < 100, "Start SOC must be 0 to under 100 %."),
            (self.rampup_mode in RAMPUP_MODES, "Ramp-up mode must be time-based or SOC-based."),
            (0 < self.rampup_time_s <= 600, "Ramp-up time must be above 0 and at most 600 s."),
            (0 < self.rampup_end_soc < 100, "Ramp-up end SOC must be between 0 and 100 %."),
            (50 <= self.rampdown_start_soc < 100, "Ramp-down start SOC must be 50 to under 100 %."),
            (50 <= self.taper_start_soc < 100, "Taper start SOC must be 50 to under 100 %."),
            (0 <= self.taper_end_fraction <= 1, "Taper end fraction must be 0 to 1."),
        )
        for ok, message in checks:
            if not ok:
                raise ValueError(message)
        return self


# -- the current target ------------------------------------------------------
def phases_used(obc_phases: int, charger_phases: int) -> int:
    """Phases the EV draws on: 3 only for a three-phase OBC on a three-phase charger."""
    return 3 if obc_phases == 3 and charger_phases == 3 else 1


def vehicle_limit(max_a_per_phase: float, max_a_on_1ph_charger: float, charger_phases: int) -> float:
    return max_a_per_phase if charger_phases == 3 else max_a_on_1ph_charger


def i_target(charger_a: float, vehicle_a: float, hardware_a: Optional[float] = None) -> Tuple[float, str]:
    """(I_target, what limits it). On a tie the vehicle is named (it is what the EV asks for)."""
    options = [(vehicle_a, LIMIT_VEHICLE), (charger_a, LIMIT_CHARGER)]
    if hardware_a is not None:
        options.append((hardware_a, LIMIT_HARDWARE))
    amps, why = min(options, key=lambda option: option[0])
    return max(0.0, amps), why


def hardware_max_ac(dc_limit_a: float, dc_v: float, phase_volts: Sequence[float], power_factor: float,
                    efficiency: float, aux_power_w: float) -> float:
    """The AC current per phase that needs exactly the module's DC limit: the inverse of
    auto_load.calculate() (P_DC = PF x I x sum(V) x efficiency - aux; I_DC = P_DC / V_DC)."""
    denominator = power_factor * efficiency * sum(phase_volts)
    if denominator <= 0 or dc_v <= 0:
        return 0.0
    return max(0.0, (dc_limit_a * dc_v + aux_power_w) / denominator)


# -- the charge profile ------------------------------------------------------
def target_current(soc: float, elapsed_real_s: float, i_target_a: float,
                   params: ProfileParams) -> Tuple[float, str]:
    """The EV's current (A per phase) at this SOC, `elapsed_real_s` after charging (re)started.

      ramp-up    0 A -> I_target over rampup_time_s REAL seconds (time mode), or from the
                 start SOC to rampup_end_soc (SOC mode, first step IEC_MIN_A)
      bulk       I_target
      ramp-down  linear I_target at rampdown_start_soc -> 0 A at 100 %          (taper off)
      taper      linear I_target at taper_start_soc -> taper_end_fraction x I_target at 100 %
      complete   from COMPLETE_SOC: 0 A, the session ends
    """
    if soc >= COMPLETE_SOC:
        return 0.0, COMPLETE
    i_target_a = max(0.0, i_target_a)
    p = params
    if p.taper and soc >= p.taper_start_soc:
        fraction = (soc - p.taper_start_soc) / (100.0 - p.taper_start_soc)
        amps, phase = i_target_a * (1.0 - fraction * (1.0 - p.taper_end_fraction)), TAPER
    elif not p.taper and soc >= p.rampdown_start_soc:
        amps, phase = i_target_a * (100.0 - soc) / (100.0 - p.rampdown_start_soc), RAMP_DOWN
    else:
        amps, phase = i_target_a, BULK
    ramp = _rampup(soc, elapsed_real_s, i_target_a, p)
    if ramp is not None and ramp < amps:
        amps, phase = ramp, RAMP_UP
    return max(0.0, min(amps, i_target_a)), phase


def _rampup(soc: float, elapsed_real_s: float, i_target_a: float, p: ProfileParams) -> Optional[float]:
    if p.rampup_mode == RAMPUP_TIME:
        if elapsed_real_s < p.rampup_time_s:
            return i_target_a * max(0.0, elapsed_real_s) / p.rampup_time_s
        return None
    if p.start_soc < p.rampup_end_soc and soc < p.rampup_end_soc:
        fraction = max(0.0, soc - p.start_soc) / (p.rampup_end_soc - p.start_soc)
        return max(i_target_a * fraction, min(IEC_MIN_A, i_target_a))
    return None


# -- the battery -------------------------------------------------------------
def phase_power_w(phase_volts: Sequence[float], phase_amps: Sequence[float]) -> float:
    """Grid-side power: sum of V x I over the phases used (= V x I x n when balanced)."""
    return sum(v * i for v, i in zip(phase_volts, phase_amps))


def soc_step(soc: float, power_w: float, efficiency: float, dt_sim_s: float,
             usable_kwh: float) -> Tuple[float, float]:
    """(new SOC %, grid energy in kWh) after `dt_sim_s` simulated seconds at `power_w`:
    dSOC % = P x efficiency x dt / (usable kWh x 3.6e6) x 100. Stops at 100 %: the energy of
    a step that would pass it is cut to what fills the battery."""
    grid_j = max(0.0, power_w) * max(0.0, dt_sim_s)
    dsoc = grid_j * efficiency / (usable_kwh * 3.6e6) * 100.0
    if dsoc > 0 and soc + dsoc > 100.0:
        scale = max(0.0, 100.0 - soc) / dsoc
        dsoc, grid_j = dsoc * scale, grid_j * scale
    return min(100.0, soc + dsoc), grid_j / 3.6e6


def expected_energy_kwh(usable_kwh: float, start_soc: float, efficiency: float, end_soc: float = 100.0) -> float:
    """Grid energy to charge from start_soc to end_soc."""
    return usable_kwh * max(0.0, end_soc - start_soc) / 100.0 / efficiency


def remaining_sim_s(soc: float, usable_kwh: float, efficiency: float, power_w: float) -> Optional[float]:
    """Simulated seconds to 100 % at the present power (None when nothing flows)."""
    if power_w <= 1.0:
        return None
    return expected_energy_kwh(usable_kwh, soc, efficiency) * 3.6e6 / power_w


# -- the verdict -------------------------------------------------------------
@dataclass(frozen=True)
class Tolerances:
    accuracy_pct: float = 5.0        # bulk: |measured - commanded| within this % ...
    accuracy_min_a: float = 0.5      # ... or this many A, whichever is larger
    rampup_margin_s: float = 5.0     # ramp-up: 95 % of I_target may be reached this much later

    def allowed_a(self, commanded_a: float) -> float:
        return max(abs(commanded_a) * self.accuracy_pct / 100.0, self.accuracy_min_a)


MAX_EVENTS = 1000


@dataclass
class VerdictTracker:
    """Collects what the verdict needs, one call per control tick."""
    tol: Tolerances
    rampup_expected_s: Optional[float]           # time mode: 0.95 x ramp time; SOC mode: None
    samples: int = 0                              # settled bulk-phase deviations: count, sum, largest
    dev_sum: float = 0.0
    dev_max: float = 0.0
    worst_excess_a: float = float("-inf")         # max(deviation - allowed); > 0 = a failure
    worst: Tuple[float, float, float] = (0.0, 0.0, 0.0)   # (deviation, commanded, allowed)
    t_cmd95: Optional[float] = None
    t_meas95: Optional[float] = None
    first_ramp_open: bool = True                  # until the first pause, or 95 % reached
    events: List[Tuple[str, str]] = field(default_factory=list)

    def add(self, t_real_s: float, phase: str, commanded_a: float, measured_a: Sequence[float],
            i_target_a: float, settled: bool) -> None:
        if self.first_ramp_open and i_target_a > 0:
            goal = 0.95 * i_target_a
            if self.t_cmd95 is None and commanded_a >= goal - 1e-9:
                self.t_cmd95 = t_real_s
            if self.t_meas95 is None and measured_a and min(measured_a) >= goal - 1e-9:
                self.t_meas95 = t_real_s
            if self.t_cmd95 is not None and self.t_meas95 is not None:
                self.first_ramp_open = False
        if phase == BULK and settled and measured_a:
            deviation = max(abs(m - commanded_a) for m in measured_a)
            allowed = self.tol.allowed_a(commanded_a)
            self.samples += 1
            self.dev_sum += deviation
            self.dev_max = max(self.dev_max, deviation)
            if deviation - allowed > self.worst_excess_a:
                self.worst_excess_a, self.worst = deviation - allowed, (deviation, commanded_a, allowed)

    def interrupted(self) -> None:
        """A pause before the first ramp-up finished: the ramp-up check is not judged."""
        if self.t_cmd95 is None or self.t_meas95 is None:
            self.first_ramp_open = False

    def event(self, wall_time: str, text: str) -> None:
        self.events.append((wall_time, text))
        if len(self.events) > MAX_EVENTS:             # weeks of recoveries: keep the first and the newest
            del self.events[50:50 + MAX_EVENTS // 4]

    def export(self) -> Dict[str, Any]:
        """Everything judged so far, for the session file."""
        return {"samples": self.samples, "dev_sum": self.dev_sum, "dev_max": self.dev_max,
                "worst": [self.worst_excess_a if self.samples else None, *self.worst],
                "t_cmd95": self.t_cmd95, "t_meas95": self.t_meas95, "first_ramp_open": self.first_ramp_open,
                "events": [list(e) for e in self.events]}

    def restore(self, d: Dict[str, Any]) -> None:
        self.samples, self.dev_sum, self.dev_max = int(d["samples"]), float(d["dev_sum"]), float(d["dev_max"])
        if d["worst"][0] is not None:
            self.worst_excess_a, self.worst = d["worst"][0], tuple(d["worst"][1:])
        self.t_cmd95, self.t_meas95, self.first_ramp_open = d["t_cmd95"], d["t_meas95"], bool(d["first_ramp_open"])
        self.events = [(t, x) for t, x in d["events"]]

    def result(self, complete: bool, start_soc: float, end_soc: float, delivered_kwh: float,
               usable_kwh: float, efficiency: float, time_factor: float, est_full_h: float,
               elapsed_real_s: float, i_target_a: float) -> Dict[str, Any]:
        checks: Dict[str, Any] = {}
        if self.samples:
            ok = self.worst_excess_a <= 1e-9
            dev, cmd, allowed = self.worst
            checks["accuracy"] = {
                "verdict": "PASS" if ok else "FAIL", "samples": self.samples,
                "max_dev_a": round(self.dev_max, 3),
                "mean_dev_a": round(self.dev_sum / self.samples, 3),
                "tolerance": f"±{self.tol.accuracy_pct:g} % or ±{self.tol.accuracy_min_a:g} A, whichever is larger "
                             f"(±{self.tol.allowed_a(i_target_a):.2f} A at {i_target_a:.2f} A)",
                "worst": f"{dev:.3f} A off at {cmd:.2f} A commanded (allowed {allowed:.2f} A)"}
        else:
            checks["accuracy"] = {"verdict": "N/A", "samples": 0, "tolerance": "",
                                  "worst": "no settled bulk-phase samples"}
        expected = self.rampup_expected_s if self.rampup_expected_s is not None else self.t_cmd95
        if self.t_meas95 is not None and expected is not None:
            limit = expected + self.tol.rampup_margin_s
            checks["rampup"] = {"verdict": "PASS" if self.t_meas95 <= limit else "FAIL",
                                "actual_s": round(self.t_meas95, 2), "expected_s": round(expected, 2),
                                "limit_s": round(limit, 2)}
        else:
            checks["rampup"] = {"verdict": "N/A", "actual_s": None,
                                "expected_s": None if expected is None else round(expected, 2), "limit_s": None,
                                "why": "95 % of I_target was not reached before the run ended or paused"}
        expected_full = expected_energy_kwh(usable_kwh, start_soc, efficiency)
        expected_reached = expected_energy_kwh(usable_kwh, start_soc, efficiency, end_soc)
        checks["energy"] = {"verdict": "INFO", "delivered_kwh": round(delivered_kwh, 3),
                            "expected_kwh": round(expected_full, 3),
                            "expected_for_soc_reached_kwh": round(expected_reached, 3),
                            "diff_pct": round((delivered_kwh / expected_full - 1) * 100, 2) if expected_full else None}
        if time_factor == 1:
            est_s = est_full_h * 3600 * (100 - start_soc) / 100
            checks["duration"] = {"verdict": "INFO", "actual_h": round(elapsed_real_s / 3600, 3),
                                  "est_h": round(est_s / 3600, 3)}
        verdicts = [checks["accuracy"]["verdict"], checks["rampup"]["verdict"]]
        overall = "FAIL" if "FAIL" in verdicts else ("PASS" if complete else "INCOMPLETE")
        return {"overall": overall, "complete": complete, "checks": checks,
                "events": [{"time": t, "text": x} for t, x in self.events]}
