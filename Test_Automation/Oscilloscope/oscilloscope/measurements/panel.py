"""The measurement panel: every software measurement for a waveform, plus the instrument's own value
next to it for cross-checking (docs/MEASUREMENT_ALGORITHMS.md §7). Verdicts always use the software
value computed from the stored raw samples."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from oscilloscope.measurements.core import (
    MeasurementConfig,
    integer_period_slice,
    levels,
    pwm,
    transition_times,
)
from oscilloscope.models.measurement import MeasurementResult, MeasurementSource, MeasurementStatus
from oscilloscope.models.waveform import Waveform

UNITS = {"VMAX": "V", "VMIN": "V", "VPP": "V", "VAVG": "V", "VRMS": "V", "TOP": "V", "BASE": "V", "AMPL": "V",
         "FREQ": "Hz", "PERIOD": "s", "DUTY": "%", "PWIDTH": "s", "NWIDTH": "s", "RISE": "s", "FALL": "s"}
MEASUREMENTS = tuple(UNITS)


def _ok(name: str, value: float, ch: str, message: str = "") -> MeasurementResult:
    return MeasurementResult(name, float(value), UNITS[name], ch, MeasurementSource.SOFTWARE,
                             MeasurementStatus.VALID, message)


def _bad(name: str, ch: str, reason: str) -> MeasurementResult:
    return MeasurementResult.invalid(name, UNITS[name], ch, reason)


def software_measurements(wf: Waveform, names: tuple[str, ...] = MEASUREMENTS,
                          cfg: MeasurementConfig = MeasurementConfig()) -> list[MeasurementResult]:
    """All requested software measurements of one waveform (each VALID or INVALID with a reason)."""
    v, t, ch = wf.samples, wf.times(), wf.channel
    if not np.all(np.isfinite(v)):
        return [_bad(n, ch, "record contains NaN/inf samples") for n in names]
    lv = levels(v, cfg.histogram_bins, wf.resolution)
    p = pwm(t, v, lv, cfg)
    span = integer_period_slice(t, v, lv, cfg) if p.valid else None
    window = v[span] if span is not None else v
    note = "over an integer number of periods" if span is not None else "over the whole record"
    out: list[MeasurementResult] = []
    for name in names:
        if name == "VMAX":
            out.append(_ok(name, v.max(), ch))
        elif name == "VMIN":
            out.append(_ok(name, v.min(), ch))
        elif name == "VPP":
            out.append(_ok(name, np.ptp(v), ch))
        elif name == "VAVG":
            out.append(_ok(name, window.mean(), ch, note))
        elif name == "VRMS":
            out.append(_ok(name, np.sqrt(np.mean(window ** 2)), ch, note))
        elif name in ("TOP", "BASE", "AMPL"):
            if not lv.bimodal:
                out.append(_bad(name, ch, "no two-level signal (histogram not bimodal)"))
            else:
                out.append(_ok(name, {"TOP": lv.top, "BASE": lv.base, "AMPL": lv.amplitude}[name], ch))
        elif name in ("FREQ", "PERIOD", "DUTY", "PWIDTH", "NWIDTH"):
            if not p.valid:
                out.append(_bad(name, ch, p.reason))
            else:
                value = {"FREQ": p.frequency, "PERIOD": p.period, "DUTY": p.duty_pct, "PWIDTH": p.pos_width,
                         "NWIDTH": p.neg_width}[name]
                out.append(_ok(name, value, ch, "; ".join(p.warnings)))  # type: ignore[arg-type]
        elif name in ("RISE", "FALL"):
            e = transition_times(t, v, name == "RISE", lv, cfg)
            out.append(_ok(name, e.mean, ch, f"{e.count} edges") if e.valid else _bad(name, ch, e.reason))  # type: ignore[arg-type]
        else:
            raise KeyError(f"unknown measurement {name}")
    return out


@dataclass(frozen=True)
class Comparison:
    name: str
    unit: str
    software: MeasurementResult
    instrument: MeasurementResult | None
    delta: float | None
    agrees: bool | None            # None when there is nothing to compare


def compare(software: MeasurementResult, instrument: MeasurementResult | None, agreement_tol: float = 0.02,
            ) -> Comparison:
    """Software vs instrument value; ``agreement_tol`` is relative (2 % by default)."""
    if instrument is None or not instrument.is_valid or not software.is_valid:
        return Comparison(software.name, software.unit, software, instrument, None, None)
    assert software.value is not None and instrument.value is not None
    delta = instrument.value - software.value
    scale = max(abs(software.value), 1e-12)
    return Comparison(software.name, software.unit, software, instrument, delta, abs(delta) / scale <= agreement_tol)
