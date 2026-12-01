"""Result of one measurement, from the software or from the instrument."""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any


class MeasurementSource(str, Enum):
    SOFTWARE = "SOFTWARE"          # computed from the stored raw samples; used for verdicts
    INSTRUMENT = "INSTRUMENT"      # the scope's built-in measurement; cross-check only


class MeasurementStatus(str, Enum):
    VALID = "VALID"
    INVALID = "INVALID"            # data not good enough (too few periods, clipping, …)
    UNSUPPORTED = "UNSUPPORTED"    # the instrument can't do it
    ERROR = "ERROR"                # communication or processing failure


@dataclass(frozen=True)
class MeasurementResult:
    name: str
    value: float | None
    unit: str
    channel: str
    source: MeasurementSource
    status: MeasurementStatus
    message: str = ""

    def __post_init__(self) -> None:
        if self.status is MeasurementStatus.VALID:
            if self.value is None or not math.isfinite(self.value):
                raise ValueError(f"{self.name}: a VALID measurement needs a finite value")
        elif not self.message:
            raise ValueError(f"{self.name}: a {self.status.value} measurement must say why")

    @property
    def is_valid(self) -> bool:
        return self.status is MeasurementStatus.VALID

    @classmethod
    def invalid(cls, name: str, unit: str, channel: str, message: str,
                source: MeasurementSource = MeasurementSource.SOFTWARE,
                status: MeasurementStatus = MeasurementStatus.INVALID) -> MeasurementResult:
        return cls(name, None, unit, channel, source, status, message)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["source"], data["status"] = self.source.value, self.status.value
        return data
