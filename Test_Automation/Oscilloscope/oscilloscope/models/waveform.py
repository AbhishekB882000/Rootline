"""One acquired channel record: samples in volts plus everything needed to trace it."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, get_args

import numpy as np

from oscilloscope.models.instrument import InstrumentInfo
from oscilloscope.models.settings import ChannelSettings

Origin = Literal["HARDWARE", "SIMULATED", "FILE"]
ORIGINS: tuple[str, ...] = get_args(Origin)


def new_waveform_id() -> str:
    return uuid.uuid4().hex


@dataclass(eq=False)
class Waveform:
    """Samples are float64 volts at the probe tip (after probe attenuation).

    ``raw`` keeps the instrument's ADC codes and ``preamble`` its scaling header verbatim, so a
    stored record can be re-scaled and audited later. A waveform from the simulator must say so:
    ``origin == "SIMULATED"`` exactly when the instrument is simulated.
    """

    channel: str
    t0: float
    dt: float
    samples: np.ndarray
    instrument: InstrumentInfo
    settings: ChannelSettings
    origin: Origin
    acquired_at: datetime
    raw: np.ndarray | None = None
    preamble: dict[str, Any] = field(default_factory=dict)
    waveform_id: str = field(default_factory=new_waveform_id)

    def __post_init__(self) -> None:
        self.samples = np.asarray(self.samples, dtype=np.float64)
        if self.samples.ndim != 1:
            raise ValueError("samples must be one-dimensional")
        if self.samples.size == 0:
            raise ValueError("a waveform needs at least one sample")
        if not (np.isfinite(self.dt) and self.dt > 0):
            raise ValueError(f"dt must be a positive finite number of seconds, not {self.dt!r}")
        if not np.isfinite(self.t0):
            raise ValueError("t0 must be finite")
        if self.origin not in ORIGINS:
            raise ValueError(f"origin must be one of {ORIGINS}")
        if self.origin != "FILE" and (self.origin == "SIMULATED") != self.instrument.simulated:
            raise ValueError("origin must be SIMULATED exactly when the instrument is simulated")
        if self.raw is not None:
            self.raw = np.asarray(self.raw)
            if self.raw.shape != self.samples.shape:
                raise ValueError("raw codes must have the same length as samples")
        if self.acquired_at.tzinfo is None:
            raise ValueError("acquired_at must be timezone-aware")
        if self.settings.channel != self.channel:
            raise ValueError("settings belong to another channel")

    @property
    def simulated(self) -> bool:
        return self.origin == "SIMULATED" or self.instrument.simulated

    @property
    def resolution(self) -> float:
        """Volts per ADC step, from the stored codes (0 when unknown or the record has one code only)."""
        if self.raw is None:
            return 0.0
        low, high = int(np.argmin(self.raw)), int(np.argmax(self.raw))
        codes = float(self.raw[high]) - float(self.raw[low])
        return abs(float(self.samples[high] - self.samples[low])) / codes if codes > 0 else 0.0

    @property
    def n(self) -> int:
        return int(self.samples.size)

    @property
    def sample_rate(self) -> float:
        return 1.0 / self.dt

    @property
    def duration(self) -> float:
        return self.n * self.dt

    def times(self) -> np.ndarray:
        """Time of each sample in seconds (t0 + i·dt)."""
        return self.t0 + self.dt * np.arange(self.n, dtype=np.float64)

    def metadata(self) -> dict[str, Any]:
        """Everything except the sample arrays, JSON-serialisable."""
        return {
            "waveform_id": self.waveform_id,
            "channel": self.channel,
            "t0": self.t0,
            "dt": self.dt,
            "n": self.n,
            "origin": self.origin,
            "acquired_at": self.acquired_at.isoformat(timespec="milliseconds"),
            "preamble": self.preamble,
            "instrument": self.instrument.to_dict(),
            "settings": self.settings.to_dict(),
        }
