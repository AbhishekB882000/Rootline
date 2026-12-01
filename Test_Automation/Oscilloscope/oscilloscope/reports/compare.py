"""Compare two stored sessions test by test (history → Compare)."""
from __future__ import annotations

from dataclasses import dataclass

from oscilloscope.session_logger.store import SessionStore


@dataclass(frozen=True)
class ComparisonRow:
    test_id: str
    name: str
    unit: str
    a_status: str
    b_status: str
    a_value: float | None
    b_value: float | None

    @property
    def delta(self) -> float | None:
        if self.a_value is None or self.b_value is None:
            return None
        return self.b_value - self.a_value

    @property
    def changed(self) -> bool:
        return self.a_status != self.b_status


def compare_sessions(store: SessionStore, a_id: str, b_id: str) -> list[ComparisonRow]:
    """One row per test ID found in either session (the last result per test is used)."""
    with store.open_readonly(a_id) as a, store.open_readonly(b_id) as b:
        ra = {r["test_id"]: r for r in a.results()}
        rb = {r["test_id"]: r for r in b.results()}
    rows = []
    for tid in sorted(set(ra) | set(rb)):
        x, y = ra.get(tid), rb.get(tid)
        ref = x or y
        assert ref is not None
        rows.append(ComparisonRow(tid, ref["name"], ref["unit"], x["status"] if x else "—", y["status"] if y else "—",
                                  x["measured"] if x else None, y["measured"] if y else None))
    return rows
