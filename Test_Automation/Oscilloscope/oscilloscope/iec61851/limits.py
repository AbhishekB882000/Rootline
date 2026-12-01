"""IEC 61851-1 limits with provenance (CLAUDE.md rules 7 and 8).

Nothing here is hardcoded: every value comes from ``config/test_limits.json`` and each limit must say
where it came from (``clause``, ``type``) and whether someone checked it (``verified``). A limit with
``verified: false`` still evaluates, but every result based on it is flagged ``limit_verified=False``
and reports print UNVERIFIED LIMIT.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from oscilloscope import paths


class LimitsError(ValueError):
    """The limits file is missing a field, or a value is inconsistent."""


@dataclass(frozen=True)
class Limit:
    key: str
    nominal: float
    min: float
    max: float
    unit: str
    type: Literal["normative", "engineering"]
    clause: str
    verified: bool
    note: str = ""

    def contains(self, value: float) -> bool:
        return self.min <= value <= self.max

    @property
    def criterion(self) -> str:
        return f"{self.min:g} … {self.max:g} {self.unit}"


@dataclass(frozen=True)
class Region:
    lo: float
    hi: float
    include_lo: bool
    include_hi: bool
    kind: Literal["not_allowed", "digital", "fixed", "linear"]
    label: str
    current_a: float | None = None
    factor: float = 0.0
    subtract: float = 0.0

    def contains(self, duty: float) -> bool:
        above = duty > self.lo or (self.include_lo and duty == self.lo)
        below = duty < self.hi or (self.include_hi and duty == self.hi)
        return above and below


@dataclass(frozen=True)
class LimitSet:
    edition: str
    source: str
    limits: dict[str, Limit]
    regions: tuple[Region, ...]
    current_tolerance: tuple[tuple[float, float], ...]
    current_clause: str
    current_verified: bool
    engineering: dict[str, float]

    def __getitem__(self, key: str) -> Limit:
        try:
            return self.limits[key]
        except KeyError:
            raise LimitsError(f"limit {key!r} is not defined in the limits file") from None

    def eng(self, key: str) -> float:
        try:
            return float(self.engineering[key])
        except KeyError:
            raise LimitsError(f"engineering setting {key!r} is not defined") from None

    def state_limit(self, state: str) -> Limit:
        return self[f"cp_state_{state.lower()}"]

    def tolerance_for(self, current_a: float) -> float:
        for up_to, tol in self.current_tolerance:
            if current_a <= up_to:
                return tol
        return self.current_tolerance[-1][1]


def _limit(key: str, raw: dict[str, Any]) -> Limit:
    required = ("nominal", "min", "max", "unit", "type", "clause", "verified")
    missing = [f for f in required if f not in raw]
    if missing:
        raise LimitsError(f"limit {key!r} is missing {', '.join(missing)} (provenance is mandatory)")
    if raw["type"] not in ("normative", "engineering"):
        raise LimitsError(f"limit {key!r}: type must be normative or engineering")
    if not isinstance(raw["verified"], bool):
        raise LimitsError(f"limit {key!r}: verified must be true or false")
    if not str(raw["clause"]).strip():
        raise LimitsError(f"limit {key!r}: clause is required (use 'TBV' when not verified)")
    if not raw["min"] <= raw["max"]:
        raise LimitsError(f"limit {key!r}: min > max")
    return Limit(key, float(raw["nominal"]), float(raw["min"]), float(raw["max"]), str(raw["unit"]), raw["type"],
                 str(raw["clause"]), raw["verified"], str(raw.get("note", "")))


def parse_limits(data: dict[str, Any]) -> LimitSet:
    try:
        limits = {k: _limit(k, v) for k, v in data["limits"].items()}
        ca = data["current_advertisement"]
        regions = tuple(Region(float(r["from"]), float(r["to"]), bool(r["include_from"]), bool(r["include_to"]),
                               r["kind"], r["label"], r.get("current_a"), float(r.get("factor", 0.0)),
                               float(r.get("subtract", 0.0))) for r in ca["regions"])
        tolerance = tuple((float(t["up_to_a"]), float(t["tolerance_a"])) for t in ca["tolerance"])
        if not isinstance(ca["verified"], bool) or not str(ca["clause"]).strip():
            raise LimitsError("current_advertisement needs clause and verified")
        return LimitSet(str(data["edition"]), str(data["source"]), limits, regions, tolerance, str(ca["clause"]),
                        ca["verified"], {k: float(v) for k, v in data["engineering"].items()})
    except KeyError as exc:
        raise LimitsError(f"limits file is missing {exc}") from None


def load_limits(path: Path = paths.TEST_LIMITS_FILE) -> LimitSet:
    return parse_limits(json.loads(path.read_text(encoding="utf-8")))
