"""Results (spec section 7): one per test case, with every check's time and value."""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

PASS = "PASS"
FAIL = "FAIL"
NOT_VERIFIED = "NOT_VERIFIED"
NOT_TESTED = "NOT_TESTED"
ATE_ERROR = "ATE_ERROR"
ORDER = (PASS, FAIL, NOT_VERIFIED, NOT_TESTED, ATE_ERROR)

NAMES = {
    "TC01": "Health",
    "TC02": "Identify",
    "TC03": "Read mode",
    "TC04": "PWM",
    "TC05": "Plug and charge start",
    "TC06": "No unauthorised start",
    "TC07": "Commanded start",
    "TC08": "Commanded stop",
    "TC09": "Vehicle stops",
    "TC10": "Unplugged",
    "TC11": "Reset",
    "TC12": "Mode change",
    "TC13": "Restore",
}


@dataclass
class Check:
    """One measured check: what, value seen, limit, when, and whether it was met."""

    what: str
    value: Any
    limit: str
    t: float | None
    ok: bool | None = None  # None = not judged (recorded only)
    note: str = ""


@dataclass
class TestResult:
    __test__ = False  # not a pytest test class
    test: str
    mode: int | None = None
    result: str = NOT_TESTED
    checks: list[Check] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    causes: list[str] = field(default_factory=list)  # likely causes (section 10)
    required: bool = True

    @property
    def key(self) -> str:
        return self.test if self.mode is None else f"{self.test} (mode {self.mode})"

    @property
    def name(self) -> str:
        return NAMES.get(self.test, self.test)

    def set(self, result: str, note: str = "") -> "TestResult":
        self.result = result
        if note:
            self.notes.append(note)
        return self

    def check(
        self,
        what: str,
        value: Any,
        limit: str,
        t: float | None,
        ok: bool | None = None,
        note: str = "",
    ) -> Check:
        c = Check(what, value, limit, t, ok, note)
        self.checks.append(c)
        return c

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["key"], d["name"] = self.key, self.name
        return d


def overall(results: list[TestResult]) -> tuple[str, dict[str, int]]:
    """PASS only when every required test is PASS. Otherwise the counts (section 7)."""
    required = [r for r in results if r.required]
    counts = Counter(r.result for r in required)
    summary = {k: counts.get(k, 0) for k in ORDER}
    if required and all(r.result == PASS for r in required):
        return PASS, summary
    return "NOT PASS", summary
