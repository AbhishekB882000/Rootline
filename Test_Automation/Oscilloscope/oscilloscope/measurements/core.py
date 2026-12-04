"""Measurement algorithms (docs/MEASUREMENT_ALGORITHMS.md). Pure functions on sample arrays:
no instrument or UI access, SI units, vectorised NumPy (loops run per *edge*, never per sample).

Bad data never raises: results carry ``valid=False`` and a reason, so callers can turn them into
INVALID measurements / NOT_TESTED verdicts.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass(frozen=True)
class MeasurementConfig:
    low_pct: float = 10.0          # thresholds as % of amplitude above base
    mid_pct: float = 50.0
    high_pct: float = 90.0
    min_samples_per_edge: int = 5  # below this a rise/fall time is not measurable
    min_periods: int = 2           # complete periods needed for period/duty
    histogram_bins: int = 256
    fft_tolerance: float = 0.01    # warn when FFT and edge-based frequency disagree by more

    def __post_init__(self) -> None:
        if not 0 < self.low_pct < self.mid_pct < self.high_pct < 100:
            raise ValueError("thresholds must satisfy 0 < low < mid < high < 100")


#: A record less high than this many ADC steps has no measurable top, base, frequency or duty.
MIN_SIGNAL_STEPS = 8


# ---- levels ---------------------------------------------------------------------------------

@dataclass(frozen=True)
class Levels:
    top: float
    base: float
    bimodal: bool                  # False: percentile fallback was used

    @property
    def amplitude(self) -> float:
        return self.top - self.base


def levels(v: np.ndarray, bins: int = 256, resolution: float = 0.0) -> Levels:
    """Top/base as the histogram modes of the upper/lower half (robust to overshoot), refined to the
    mean of the samples around each mode. Falls back to the 95th/5th percentiles when the histogram
    has no clear peak in both halves, or when the whole record is only a few ADC steps high
    (``resolution`` = volts per step): that is a flat line whose last digit flickers, not a signal."""
    vmin, vmax = float(np.min(v)), float(np.max(v))
    if vmax - vmin < 1e-12:
        return Levels(vmax, vmin, False)
    if vmax - vmin < MIN_SIGNAL_STEPS * resolution:
        return Levels(float(np.percentile(v, 95)), float(np.percentile(v, 5)), False)
    hist, edges = np.histogram(v, bins=bins, range=(vmin, vmax))
    centers = (edges[:-1] + edges[1:]) / 2
    width = edges[1] - edges[0]
    upper = centers >= (vmin + vmax) / 2
    min_count = 0.02 * v.size
    peaks = []
    for half in (upper, ~upper):
        counts = np.where(half, hist, -1)
        i = int(np.argmax(counts))
        if hist[i] < min_count:
            peaks.append(None)
            continue
        window = (v >= centers[i] - 2 * width) & (v <= centers[i] + 2 * width)
        peaks.append(float(np.mean(v[window])))
    if peaks[0] is None or peaks[1] is None:
        return Levels(float(np.percentile(v, 95)), float(np.percentile(v, 5)), False)
    return Levels(peaks[0], peaks[1], True)


# ---- edges -----------------------------------------------------------------------------------

@dataclass(frozen=True)
class Edge:
    rising: bool
    t_mid: float                   # interpolated mid-level crossing
    t_low: float                   # interpolated low-threshold crossing
    t_high: float                  # interpolated high-threshold crossing
    samples: int                   # samples spanning low→high (edge resolution)

    @property
    def transition_time(self) -> float:
        """10–90 % rise time (rising) or 90–10 % fall time (falling)."""
        return abs(self.t_high - self.t_low)


def _interp_cross(t: np.ndarray, v: np.ndarray, a: int, b: int, level: float, rising: bool) -> float:
    """Interpolated time where v crosses ``level`` within [a, b] (the crossing closest to the end)."""
    seg = v[a:b + 1]
    if rising:
        idx = np.flatnonzero((seg[:-1] < level) & (seg[1:] >= level))
    else:
        idx = np.flatnonzero((seg[:-1] > level) & (seg[1:] <= level))
    if idx.size == 0:
        return float(t[b])
    k = a + int(idx[-1])
    v0, v1 = v[k], v[k + 1]
    frac = 0.0 if v1 == v0 else (level - v0) / (v1 - v0)
    return float(t[k] + frac * (t[k + 1] - t[k]))


def find_edges(t: np.ndarray, v: np.ndarray, lv: Levels, cfg: MeasurementConfig = MeasurementConfig()) -> list[Edge]:
    """Edges found with a hysteresis comparator between the low and high thresholds, so noise around
    the mid level can't create false crossings."""
    amp = lv.amplitude
    if amp <= 0:
        return []
    lo = lv.base + amp * cfg.low_pct / 100
    hi = lv.base + amp * cfg.high_pct / 100
    mid = lv.base + amp * cfg.mid_pct / 100
    state = np.where(v >= hi, 1, np.where(v <= lo, -1, 0))
    nz = np.flatnonzero(state)
    if nz.size < 2:
        return []
    s = state[nz]
    change = np.flatnonzero(s[1:] != s[:-1])          # index into nz where the state flips
    edges: list[Edge] = []
    for c in change:
        a, b = int(nz[c]), int(nz[c + 1])             # last sample of old state, first of new
        rising = s[c + 1] == 1
        if rising:
            t_lo = _interp_cross(t, v, a, b, lo, True)
            t_hi = _interp_cross(t, v, a, b, hi, True)
        else:
            t_lo = _interp_cross(t, v, a, b, lo, False)
            t_hi = _interp_cross(t, v, a, b, hi, False)
        edges.append(Edge(bool(rising), _interp_cross(t, v, a, b, mid, bool(rising)), t_lo, t_hi, b - a))
    return edges


# ---- periodic measurements -------------------------------------------------------------------

@dataclass(frozen=True)
class PwmResult:
    valid: bool
    reason: str = ""
    periods: int = 0
    period: float | None = None
    period_std: float | None = None
    frequency: float | None = None
    duty_pct: float | None = None
    duty_std: float | None = None
    pos_width: float | None = None
    neg_width: float | None = None
    fft_frequency: float | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def jitter(self) -> float | None:
        if self.period is None or self.period_std is None:
            return None
        return self.period_std / self.period


def fft_frequency(t: np.ndarray, v: np.ndarray) -> float | None:
    """Dominant frequency from a Hann-windowed FFT with parabolic peak interpolation."""
    n = v.size
    if n < 16:
        return None
    dt = float(t[1] - t[0])
    spec = np.abs(np.fft.rfft((v - v.mean()) * np.hanning(n)))
    if spec.size < 3:
        return None
    k = int(np.argmax(spec[1:])) + 1
    if 0 < k < spec.size - 1:
        a, b, c = np.log(spec[k - 1:k + 2] + 1e-300)
        denom = a - 2 * b + c
        k = k + (0.5 * (a - c) / denom if denom != 0 else 0.0)
    return float(k / (n * dt))


def pwm(t: np.ndarray, v: np.ndarray, lv: Levels | None = None, cfg: MeasurementConfig = MeasurementConfig()) -> PwmResult:
    """Period, frequency, pulse widths and duty from mid-level crossings over complete periods."""
    lv = lv or levels(v, cfg.histogram_bins)
    if not lv.bimodal or lv.amplitude <= 0:
        return PwmResult(False, "no two-level (PWM) signal in the record")
    edges = find_edges(t, v, lv, cfg)
    rises = np.array([e.t_mid for e in edges if e.rising])
    falls = np.array([e.t_mid for e in edges if not e.rising])
    if rises.size < cfg.min_periods + 1:
        return PwmResult(False, f"only {max(rises.size - 1, 0)} complete period(s); need {cfg.min_periods}",
                         periods=max(rises.size - 1, 0))
    periods = np.diff(rises)
    widths = []
    for r0, r1 in zip(rises[:-1], rises[1:]):
        f = falls[(falls > r0) & (falls < r1)]
        if f.size == 0:
            return PwmResult(False, "a period has no falling edge (signal not a clean PWM)")
        widths.append(f[0] - r0)
    widths_a = np.array(widths)
    duties = widths_a / periods * 100
    period = float(periods.mean())
    freq = 1.0 / period
    fft_f = fft_frequency(t, v)
    warnings: tuple[str, ...] = ()
    if fft_f is not None and abs(fft_f - freq) / freq > cfg.fft_tolerance:
        warnings = (f"FFT peak {fft_f:.2f} Hz differs from the edge-based {freq:.2f} Hz by more than "
                    f"{cfg.fft_tolerance:.0%}",)
    return PwmResult(True, "", periods.size, period, float(periods.std()), freq, float(duties.mean()),
                     float(duties.std()), float(widths_a.mean()), period - float(widths_a.mean()), fft_f, warnings)


@dataclass(frozen=True)
class EdgeTimes:
    valid: bool
    reason: str = ""
    mean: float | None = None
    minimum: float | None = None
    maximum: float | None = None
    count: int = 0


def transition_times(t: np.ndarray, v: np.ndarray, rising: bool, lv: Levels | None = None,
                     cfg: MeasurementConfig = MeasurementConfig()) -> EdgeTimes:
    """Rise (10→90 %) or fall (90→10 %) time over all complete edges of one direction."""
    lv = lv or levels(v, cfg.histogram_bins)
    if not lv.bimodal:
        return EdgeTimes(False, "no two-level signal")
    edges = [e for e in find_edges(t, v, lv, cfg) if e.rising == rising]
    if not edges:
        return EdgeTimes(False, f"no {'rising' if rising else 'falling'} edge in the record")
    resolution = min(e.samples for e in edges)
    if resolution < cfg.min_samples_per_edge:
        return EdgeTimes(False, f"sample rate too low: {resolution} sample(s) on the edge, need "
                                f"{cfg.min_samples_per_edge}", count=len(edges))
    times = np.array([e.transition_time for e in edges])
    return EdgeTimes(True, "", float(times.mean()), float(times.min()), float(times.max()), len(edges))


def integer_period_slice(t: np.ndarray, v: np.ndarray, lv: Levels, cfg: MeasurementConfig = MeasurementConfig(),
                         ) -> slice | None:
    """Sample range covering a whole number of periods (first to last rising mid crossing)."""
    rises = [e.t_mid for e in find_edges(t, v, lv, cfg) if e.rising]
    if len(rises) < 2:
        return None
    dt = float(t[1] - t[0])
    a = int(np.ceil((rises[0] - t[0]) / dt))
    b = int(np.floor((rises[-1] - t[0]) / dt))
    return slice(a, b) if b - a > 1 else None
