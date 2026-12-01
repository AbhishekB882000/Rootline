"""The standard measurement data structure (manufacturer independent).

This is the interface other modules consume: the dashboard today, the EVAC charger calibration
jig later. A value is never invented: anything not read successfully has value None and a
validity saying why.

  valid        read and decoded in the last ``stale_after_s`` while communication is up
  stale        the last good value, but too old or communication is down: NOT a current reading
  invalid      the last read failed (Modbus exception, decode error, overflow): no value
  unsupported  the selected meter model does not provide this parameter
  no_data      supported, but not read yet
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

VALID, STALE, INVALID, UNSUPPORTED, NO_DATA = "valid", "stale", "invalid", "unsupported", "no_data"


@dataclass(frozen=True)
class Measurement:
    parameter: str
    name: str
    category: str
    value: float | None
    unit: str
    timestamp: float | None          # epoch seconds of the reading (the last good one if stale)
    validity: str
    manufacturer: str
    model: str
    message: str = ""
    source: str = ""                 # the meter's own name for it, e.g. "V L1-N" @ 0x0000
    unit_confirmed: bool = True      # False: the meter's document doesn't print this unit

    @property
    def is_current(self) -> bool:
        return self.validity == VALID


@dataclass(frozen=True)
class MeterSnapshot:
    manufacturer: str
    model: str
    timestamp: float
    communication: dict[str, Any]
    freshness: dict[str, Any]
    measurements: dict[str, Measurement] = field(default_factory=dict)

    def value(self, parameter: str) -> float | None:
        """The current value of ``parameter``, or None if it is not a valid reading now."""
        m = self.measurements.get(parameter)
        return m.value if m is not None and m.is_current else None

    def grouped(self) -> dict[str, Any]:
        """The calibration-facing view: per-phase voltage and current, powers, PF, frequency, energy."""
        def pick(*ids: str) -> dict[str, dict[str, Any] | None]:
            out = {}
            for pid in ids:
                m = self.measurements.get(pid)
                out[pid] = None if m is None else {"value": m.value, "unit": m.unit, "validity": m.validity,
                                                   "timestamp": m.timestamp}
            return out
        return {
            "voltage_per_phase": pick("voltage_r", "voltage_y", "voltage_b"),
            "voltage_line": pick("voltage_ry", "voltage_yb", "voltage_br"),
            "current_per_phase": pick("current_r", "current_y", "current_b", "current_n"),
            "active_power": pick("active_power", "active_power_r", "active_power_y", "active_power_b"),
            "reactive_power": pick("reactive_power"),
            "apparent_power": pick("apparent_power"),
            "power_factor": pick("power_factor", "power_factor_r", "power_factor_y", "power_factor_b"),
            "frequency": pick("frequency"),
            "energy": pick("energy_active_import", "energy_active_export", "energy_reactive_import",
                           "energy_reactive_export"),
            "communication": dict(self.communication),
            "freshness": dict(self.freshness),
        }

    def to_dict(self) -> dict[str, Any]:
        return {"manufacturer": self.manufacturer, "model": self.model, "timestamp": self.timestamp,
                "communication": dict(self.communication), "freshness": dict(self.freshness),
                "measurements": {k: asdict(m) for k, m in self.measurements.items()}}
