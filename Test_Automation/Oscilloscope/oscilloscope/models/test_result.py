"""Test verdicts. A PASS is only possible with a valid, finite measured value (CLAUDE.md rule 6)."""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Iterable

from oscilloscope.models.waveform import Origin


class TestStatus(str, Enum):
    __test__ = False               # not a pytest test class

    PASS = "PASS"
    FAIL = "FAIL"
    NOT_TESTED = "NOT_TESTED"      # precondition missing: capability, data quality, sampling, skipped
    ERROR = "ERROR"                # communication, acquisition or processing failure


class OverallStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    INCOMPLETE = "INCOMPLETE"


@dataclass(frozen=True)
class TestResult:
    __test__ = False

    test_id: str
    name: str
    status: TestStatus
    origin: Origin
    started_at: datetime
    ended_at: datetime
    measured: float | None = None
    expected: str = ""             # human-readable criterion, e.g. "980 … 1020"
    tolerance: str = ""
    unit: str = ""
    clause: str = "TBV"
    limit_verified: bool = False
    waveform_id: str | None = None
    message: str = ""

    def __post_init__(self) -> None:
        if self.status in (TestStatus.PASS, TestStatus.FAIL):
            if self.measured is None or not math.isfinite(self.measured):
                raise ValueError(f"{self.test_id}: {self.status.value} needs a finite measured value; "
                                 "use NOT_TESTED or ERROR instead")
            if not self.waveform_id:
                raise ValueError(f"{self.test_id}: a verdict must reference the waveform it was computed from")
        elif not self.message:
            raise ValueError(f"{self.test_id}: {self.status.value} must say why")
        if self.ended_at < self.started_at:
            raise ValueError(f"{self.test_id}: ended before it started")
        if not self.clause:
            raise ValueError(f"{self.test_id}: clause is required ('TBV' when not verified)")

    @property
    def simulated(self) -> bool:
        return self.origin == "SIMULATED"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["status"] = self.status.value
        data["started_at"] = self.started_at.isoformat(timespec="milliseconds")
        data["ended_at"] = self.ended_at.isoformat(timespec="milliseconds")
        return data


def overall_status(results: Iterable[TestResult]) -> OverallStatus:
    """FAIL if any test failed; otherwise INCOMPLETE if any was not tested or errored (or there
    are no results); otherwise PASS."""
    statuses = [r.status for r in results]
    if TestStatus.FAIL in statuses:
        return OverallStatus.FAIL
    if not statuses or any(s in (TestStatus.NOT_TESTED, TestStatus.ERROR) for s in statuses):
        return OverallStatus.INCOMPLETE
    return OverallStatus.PASS
