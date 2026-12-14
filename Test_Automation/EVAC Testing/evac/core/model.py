"""Verdicts, levels and result records."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class Verdict(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    ERROR = "ERROR"
    SKIPPED = "SKIPPED"
    NOT_RUN = "NOT RUN"

    def __str__(self) -> str:   # pragma: no cover - cosmetic
        return self.value


LEVELS = {"A": "auto", "S": "engineer prompt", "M": "manual entry"}


@dataclass
class JudgeResult:
    src: str
    passed: bool | None            # None = could not be evaluated (error)
    measured: Any = None
    limit: str = ""
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TestResult:
    __test__ = False
    id: str
    name: str
    group: str
    level: str
    verdict: Verdict = Verdict.NOT_RUN
    reason: str = ""
    attempt: int = 1
    retest: bool = False
    parent: str = ""               # generated rows: the catalogue entry they came from
    trigger: str = ""              # post tests: the test that triggered them
    started: float = 0.0           # wall clock (epoch s)
    finished: float = 0.0
    duration_s: float = 0.0        # virtual seconds
    judges: list[JudgeResult] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    error: str = ""                # traceback for ERROR
    vars: dict[str, Any] = field(default_factory=dict)
    series: dict[str, list[Any]] = field(default_factory=dict)
    tables: dict[str, Any] = field(default_factory=dict)
    plot: dict[str, Any] | None = None
    simulated: bool = False
    alarms: list[str] = field(default_factory=list)
    #: what the test checks, copied from the catalogue so reports stand on their own
    description: str = ""
    #: FAIL / ERROR / NOT RUN: {"nature", "cause", "fix"} (evac.diagnosis)
    diagnosis: dict[str, str] = field(default_factory=dict)
    #: problems seen while the test still ran (it may PASS): [{"nature", "cause", "fix"}, ...]
    observations: list[dict[str, str]] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.id}#{self.attempt}"

    def measured_text(self) -> str:
        from ..util import fmt
        return "; ".join(fmt(j.measured) for j in self.judges if j.measured is not None)

    def limits_text(self) -> str:
        return "; ".join(j.limit for j in self.judges if j.limit)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["verdict"] = self.verdict.value
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "TestResult":
        d = dict(d)
        d["verdict"] = Verdict(d.get("verdict", "NOT RUN"))
        d["judges"] = [JudgeResult(**j) for j in d.get("judges", [])]
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})
