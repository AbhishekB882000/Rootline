"""Channel, timebase, trigger and acquisition settings (SI units)."""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Literal

Coupling = Literal["DC", "AC", "GND"]
Slope = Literal["RISE", "FALL"]
TriggerMode = Literal["AUTO", "NORMAL", "SINGLE"]
AcquisitionMode = Literal["NORMAL", "AVERAGE", "PEAK", "HIRES"]

_COUPLINGS = ("DC", "AC", "GND")
_SLOPES = ("RISE", "FALL")
_TRIGGER_MODES = ("AUTO", "NORMAL", "SINGLE")
_ACQ_MODES = ("NORMAL", "AVERAGE", "PEAK", "HIRES")
_IMPEDANCES = (1e6, 50.0)


def _finite(name: str, value: float) -> None:
    if not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number, not {value!r}")


@dataclass(frozen=True)
class FrontPanel:
    """What the instrument is set to now. ``trigger_source`` is "" when it is not a channel (external, line)."""

    channels: dict[str, ChannelSettings]
    sec_per_div: float
    position: float
    trigger_source: str
    trigger_level: float
    trigger_slope: Slope
    trigger_mode: TriggerMode


@dataclass(frozen=True)
class ChannelSettings:
    """Vertical settings of one channel. ``volts_per_div`` and ``offset`` are at the probe tip."""

    channel: str
    enabled: bool = True
    volts_per_div: float = 1.0
    offset: float = 0.0
    coupling: Coupling = "DC"
    probe_atten: float = 10.0
    bw_limit: bool = False
    impedance_ohm: float = 1e6

    def __post_init__(self) -> None:
        if not self.channel:
            raise ValueError("channel name is required")
        _finite("volts_per_div", self.volts_per_div)
        _finite("offset", self.offset)
        _finite("probe_atten", self.probe_atten)
        if self.volts_per_div <= 0:
            raise ValueError("volts_per_div must be > 0")
        if self.probe_atten <= 0:
            raise ValueError("probe_atten must be > 0")
        if self.coupling not in _COUPLINGS:
            raise ValueError(f"coupling must be one of {_COUPLINGS}")
        if self.impedance_ohm not in _IMPEDANCES:
            raise ValueError("impedance_ohm must be 1e6 or 50")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ChannelSettings:
        return cls(**data)


@dataclass(frozen=True)
class TimebaseSettings:
    sec_per_div: float = 200e-6
    position: float = 0.0               # horizontal delay, s

    def __post_init__(self) -> None:
        _finite("sec_per_div", self.sec_per_div)
        _finite("position", self.position)
        if self.sec_per_div <= 0:
            raise ValueError("sec_per_div must be > 0")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TriggerSettings:
    source: str = "CH1"
    level: float = 0.0                  # V at the probe tip
    slope: Slope = "RISE"
    mode: TriggerMode = "AUTO"

    def __post_init__(self) -> None:
        _finite("level", self.level)
        if self.slope not in _SLOPES:
            raise ValueError(f"slope must be one of {_SLOPES}")
        if self.mode not in _TRIGGER_MODES:
            raise ValueError(f"mode must be one of {_TRIGGER_MODES}")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AcquisitionSettings:
    mode: AcquisitionMode = "NORMAL"
    record_length: int | None = None
    sample_rate: float | None = None    # S/s; None = instrument decides

    def __post_init__(self) -> None:
        if self.mode not in _ACQ_MODES:
            raise ValueError(f"mode must be one of {_ACQ_MODES}")
        if self.record_length is not None and self.record_length <= 0:
            raise ValueError("record_length must be > 0")
        if self.sample_rate is not None:
            _finite("sample_rate", self.sample_rate)
            if self.sample_rate <= 0:
                raise ValueError("sample_rate must be > 0")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
