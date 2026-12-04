"""Control Pilot analysis (docs/IEC61851_TEST_SPEC.md §2, §5; MEASUREMENT_ALGORITHMS.md §6).

``analyse`` turns one CP record into measured quantities (V_high, V_low, frequency, duty, pulse
widths, edge times, interruptions) plus a signal-quality verdict. It is pure: nothing here talks to
an instrument, and nothing here decides PASS/FAIL.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from oscilloscope.iec61851.limits import LimitSet
from oscilloscope.measurements.core import (
    EdgeTimes,
    Levels,
    MeasurementConfig,
    PwmResult,
    find_edges,
    levels,
    pwm,
    transition_times,
)
from oscilloscope.models.waveform import Waveform
from oscilloscope.waveform.processor import check_record


@dataclass(frozen=True)
class Interruption:
    start: float        # s, record time of the last edge before the gap
    duration: float     # s
    recovered_at: float | None      # first edge after the gap


@dataclass(frozen=True)
class Quality:
    ok: bool
    reasons: tuple[str, ...] = field(default_factory=tuple)
    acquisition_problem: bool = False       # True → ERROR, False → NOT_TESTED


@dataclass(frozen=True)
class CpAnalysis:
    waveform: Waveform
    levels: Levels
    pwm: PwmResult
    pwm_present: bool
    v_high: float               # positive plateau (PWM) or DC level
    v_low: float | None         # negative plateau (PWM only)
    dc_level: float | None      # median level when there is no PWM
    rise: EdgeTimes
    fall: EdgeTimes
    noise_v: float | None
    interruptions: tuple[Interruption, ...]
    quality: Quality


#: The part of each plateau (mid crossing to mid crossing) where noise is measured: after the signal
#: has settled, and before the next edge begins.
SETTLED_FROM, SETTLED_TO = 0.5, 0.95


def _settled(t: np.ndarray, v: np.ndarray, lv: Levels, cfg: MeasurementConfig) -> np.ndarray:
    """Mask of the settled samples of every complete plateau."""
    mask = np.zeros(v.size, dtype=bool)
    edges = find_edges(t, v, lv, cfg)
    for a, b in zip(edges[:-1], edges[1:]):
        width = b.t_mid - a.t_mid
        i, j = np.searchsorted(t, (a.t_mid + SETTLED_FROM * width, a.t_mid + SETTLED_TO * width))
        mask[i:j] = True
    return mask


def _plateau_noise(t: np.ndarray, v: np.ndarray, lv: Levels, cfg: MeasurementConfig) -> float:
    """RMS around the mean level, the worse of high and low. Slow edges and the creep after them (cable
    capacitance, probe compensation) are the signal's shape, not noise, so only settled samples count.
    All plateaus of a side are pooled: hum that moves the level from period to period still counts."""
    amp = lv.amplitude
    mask = _settled(t, v, lv, cfg)
    flat = v[mask] if mask.any() else v
    near_top = flat[np.abs(flat - lv.top) < 0.15 * amp]
    near_base = flat[np.abs(flat - lv.base) < 0.15 * amp]
    parts = [float(np.std(x)) for x in (near_top, near_base) if x.size > 10]
    return max(parts) if parts else 0.0


def _interruptions(t: np.ndarray, v: np.ndarray, lv: Levels, cfg: MeasurementConfig, k: float,
                   ) -> tuple[Interruption, ...]:
    """Gaps with no edges for more than k × the *median* period (the mean would be inflated by the
    interruption itself)."""
    edges = find_edges(t, v, lv, cfg)
    rises = np.array([e.t_mid for e in edges if e.rising])
    if rises.size < 3:
        return ()
    period = float(np.median(np.diff(rises)))
    times = np.array([e.t_mid for e in edges])
    gaps = np.diff(times)
    out = []
    for i in np.flatnonzero(gaps > k * period):
        out.append(Interruption(float(times[i]), float(gaps[i]), float(times[i + 1])))
    return tuple(out)


def analyse(wf: Waveform, limits: LimitSet) -> CpAnalysis:
    eng = limits.engineering
    cfg = MeasurementConfig(min_samples_per_edge=int(eng.get("min_samples_per_edge", 5)),
                            min_periods=int(eng.get("min_periods", 5)))
    t, v = wf.times(), wf.samples
    record = check_record(wf, clip_max_fraction=eng.get("clip_max_fraction", 0.01))
    lv = levels(v, cfg.histogram_bins, wf.resolution) if record.ok or np.all(np.isfinite(v)) else Levels(0.0, 0.0, False)
    p = pwm(t, v, lv, cfg) if np.all(np.isfinite(v)) else PwmResult(False, "NaN in record")
    # a PWM is "present" when edges exist at a plausible CP frequency, even if too few periods were captured
    plausible = p.valid and p.frequency is not None and 100.0 <= p.frequency <= 10_000.0
    pwm_present = plausible or (lv.bimodal and lv.amplitude > 3.0 and len(find_edges(t, v, lv, cfg)) >= 2)
    reasons = list(record.reasons)
    acquisition_problem = not np.all(np.isfinite(v)) or wf.n < 100
    noise = None
    if pwm_present:
        if not p.valid:
            reasons.append(f"PWM present but not measurable: {p.reason}")
        elif p.periods < cfg.min_periods:
            reasons.append(f"only {p.periods} complete periods (need {cfg.min_periods})")
        if p.valid and p.jitter is not None and p.jitter > eng.get("jitter_max", 0.01):
            reasons.append(f"period jitter {p.jitter:.2%} above {eng.get('jitter_max', 0.01):.0%}")
        if not lv.bimodal:
            reasons.append("no clear high and low levels (histogram not bimodal)")
        noise = _plateau_noise(t, v, lv, cfg)
        v_high, v_low, dc = lv.top, lv.base, None
    else:
        dc = float(np.median(v))
        noise = float(np.std(v))
        v_high, v_low = dc, None
    if noise is not None and noise > eng.get("noise_max_v", 0.2):
        reasons.append(f"noise {noise:.3f} V RMS above {eng.get('noise_max_v', 0.2)} V")
    rise = transition_times(t, v, True, lv, cfg) if pwm_present else EdgeTimes(False, "no PWM")
    fall = transition_times(t, v, False, lv, cfg) if pwm_present else EdgeTimes(False, "no PWM")
    gaps = _interruptions(t, v, lv, cfg, eng.get("interruption_k", 3.0)) if pwm_present else ()
    quality = Quality(not reasons, tuple(reasons), acquisition_problem)
    return CpAnalysis(wf, lv, p, pwm_present, v_high, v_low, dc, rise, fall, noise, gaps, quality)
