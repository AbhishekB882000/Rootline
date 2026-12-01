"""CP state inference (docs/IEC61851_TEST_SPEC.md §2). The state is *inferred* from measured
levels; V_high, V_low, frequency and duty are *measured*. Both are reported separately."""
from __future__ import annotations

from dataclasses import dataclass

from oscilloscope.iec61851.cp_analysis import CpAnalysis
from oscilloscope.iec61851.limits import LimitSet

STATES = ("A", "B", "C", "D", "E", "F")


@dataclass(frozen=True)
class StateResult:
    state: str                  # A–F, INDETERMINATE or UNKNOWN
    nearest: str | None
    confidence: float           # 0–1
    measured_level: float
    pwm: bool
    reason: str = ""
    limit_verified: bool = False

    @property
    def known(self) -> bool:
        return self.state in STATES


def detect_state(analysis: CpAnalysis, limits: LimitSet) -> StateResult:
    level = analysis.v_high
    if not analysis.quality.ok:
        return StateResult("UNKNOWN", None, 0.0, level, analysis.pwm_present,
                           "invalid signal: " + "; ".join(analysis.quality.reasons))
    # with PWM only A–D are possible (E and F have no oscillator output)
    candidates = ("A", "B", "C", "D") if analysis.pwm_present else STATES
    windows = {s: limits.state_limit(s) for s in candidates}
    if not analysis.pwm_present and level < 0:
        candidates = ("F",)          # DC −12 V with no PWM is state F
        windows = {"F": limits.state_limit("F")}
    nearest = min(windows, key=lambda s: abs(windows[s].nominal - level))
    lim = windows[nearest]
    if not lim.contains(level):
        return StateResult("INDETERMINATE", nearest, 0.0, level, analysis.pwm_present,
                           f"{level:.2f} V is outside every state window; nearest is {nearest} ({lim.criterion})",
                           lim.verified)
    half = (lim.max - lim.min) / 2
    confidence = max(0.0, 1 - abs(level - lim.nominal) / half) if half > 0 else 1.0
    note = "" if nearest != "E" else "0 V: confirm the probe is connected (ground-lead check)"
    return StateResult(nearest, nearest, round(confidence, 3), level, analysis.pwm_present, note, lim.verified)
