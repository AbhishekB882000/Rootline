"""Duty cycle → advertised current, evaluated by region (docs/IEC61851_TEST_SPEC.md §3). The regions
and formulas come from the limits file; nothing is hardcoded here."""
from __future__ import annotations

from dataclasses import dataclass

from oscilloscope.iec61851.limits import LimitSet, Region


@dataclass(frozen=True)
class Advertisement:
    duty_pct: float
    region: str                 # the region label from the limits file
    kind: str                   # not_allowed | digital | fixed | linear
    formula: str
    current_a: float | None     # None when the region doesn't advertise a current
    verified: bool


def advertised_current(duty_pct: float, limits: LimitSet) -> Advertisement:
    region: Region | None = next((r for r in limits.regions if r.contains(duty_pct)), None)
    if region is None:
        return Advertisement(duty_pct, "outside all regions", "not_allowed", "—", None, limits.current_verified)
    if region.kind == "fixed":
        return Advertisement(duty_pct, region.label, region.kind, f"I = {region.current_a:g} A", region.current_a,
                             limits.current_verified)
    if region.kind == "linear":
        current = (duty_pct - region.subtract) * region.factor
        formula = (f"I = D × {region.factor:g} A" if region.subtract == 0
                   else f"I = (D − {region.subtract:g}) × {region.factor:g} A")
        return Advertisement(duty_pct, region.label, region.kind, formula, current, limits.current_verified)
    return Advertisement(duty_pct, region.label, region.kind, "—", None, limits.current_verified)
