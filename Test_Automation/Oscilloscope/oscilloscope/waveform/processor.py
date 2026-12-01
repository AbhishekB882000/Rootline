"""Generic record checks run before any analysis (clipping, sample count, NaN)."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from oscilloscope.models.waveform import Waveform

_ADC_LIMITS = {np.dtype(np.uint8): (0, 255), np.dtype(np.int8): (-128, 127), np.dtype(np.uint16): (0, 65535),
               np.dtype(np.int16): (-32768, 32767)}


@dataclass(frozen=True)
class RecordCheck:
    ok: bool
    reasons: tuple[str, ...] = field(default_factory=tuple)
    clipped_fraction: float | None = None      # None when it can't be determined (no raw codes)


def clipped_fraction(wf: Waveform) -> float | None:
    """Share of samples pinned at the ADC rails, from the raw codes (None without raw codes)."""
    if wf.raw is None or wf.raw.dtype not in _ADC_LIMITS:
        return None
    lo, hi = _ADC_LIMITS[wf.raw.dtype]
    return float(np.mean((wf.raw <= lo) | (wf.raw >= hi)))


def check_record(wf: Waveform, *, min_samples: int = 100, clip_max_fraction: float = 0.01) -> RecordCheck:
    reasons = []
    if wf.n < min_samples:
        reasons.append(f"only {wf.n} samples (need {min_samples})")
    if not np.all(np.isfinite(wf.samples)):
        reasons.append("record contains NaN/inf samples")
    clip = clipped_fraction(wf)
    if clip is not None and clip > clip_max_fraction:
        reasons.append(f"{wf.channel} is clipping ({clip:.1%} of samples at the ADC limit); adjust V/div or offset")
    return RecordCheck(not reasons, tuple(reasons), clip)
