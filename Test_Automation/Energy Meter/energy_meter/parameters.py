"""The standard parameters every meter config maps onto (manufacturer independent).

A meter config names its registers with these identifiers, so the dashboard, the CSV and
(later) the EVAC charger calibration engine read "voltage_r" or "active_power" whatever meter
is connected. Each parameter has one canonical unit; a config may give its register in a
related unit (W for kW, Wh for kWh, mA for A ...) and the value is converted.
"""
from __future__ import annotations

from dataclasses import dataclass

CATEGORIES: tuple[tuple[str, str], ...] = (
    ("voltage", "Voltage"),
    ("current", "Current"),
    ("power", "Power"),
    ("other", "Other Electrical Parameters"),
)


@dataclass(frozen=True)
class Parameter:
    id: str
    name: str
    category: str
    unit: str            # canonical engineering unit ('' = dimensionless)


PARAMETERS: tuple[Parameter, ...] = (
    Parameter("voltage_r", "Phase R Voltage", "voltage", "V"),
    Parameter("voltage_y", "Phase Y Voltage", "voltage", "V"),
    Parameter("voltage_b", "Phase B Voltage", "voltage", "V"),
    Parameter("voltage_ry", "Line-to-Line Voltage RY", "voltage", "V"),
    Parameter("voltage_yb", "Line-to-Line Voltage YB", "voltage", "V"),
    Parameter("voltage_br", "Line-to-Line Voltage BR", "voltage", "V"),
    Parameter("voltage_ln_avg", "Average Phase Voltage", "voltage", "V"),
    Parameter("voltage_ll_avg", "Average Line Voltage", "voltage", "V"),
    Parameter("current_r", "Phase R Current", "current", "A"),
    Parameter("current_y", "Phase Y Current", "current", "A"),
    Parameter("current_b", "Phase B Current", "current", "A"),
    Parameter("current_n", "Neutral Current", "current", "A"),
    Parameter("current_avg", "Average Current", "current", "A"),
    Parameter("active_power", "Active Power", "power", "kW"),
    Parameter("reactive_power", "Reactive Power", "power", "kvar"),
    Parameter("apparent_power", "Apparent Power", "power", "kVA"),
    Parameter("active_power_r", "Active Power R", "power", "kW"),
    Parameter("active_power_y", "Active Power Y", "power", "kW"),
    Parameter("active_power_b", "Active Power B", "power", "kW"),
    Parameter("reactive_power_r", "Reactive Power R", "power", "kvar"),
    Parameter("reactive_power_y", "Reactive Power Y", "power", "kvar"),
    Parameter("reactive_power_b", "Reactive Power B", "power", "kvar"),
    Parameter("apparent_power_r", "Apparent Power R", "power", "kVA"),
    Parameter("apparent_power_y", "Apparent Power Y", "power", "kVA"),
    Parameter("apparent_power_b", "Apparent Power B", "power", "kVA"),
    Parameter("power_factor", "Power Factor", "other", ""),
    Parameter("power_factor_r", "Power Factor R", "other", ""),
    Parameter("power_factor_y", "Power Factor Y", "other", ""),
    Parameter("power_factor_b", "Power Factor B", "other", ""),
    Parameter("frequency", "Frequency", "other", "Hz"),
    Parameter("energy_active_import", "Active Energy Import", "other", "kWh"),
    Parameter("energy_active_export", "Active Energy Export", "other", "kWh"),
    Parameter("energy_reactive_import", "Reactive Energy Import", "other", "kvarh"),
    Parameter("energy_reactive_export", "Reactive Energy Export", "other", "kvarh"),
    Parameter("max_demand_active", "Maximum Demand (Active)", "other", "kW"),
    Parameter("max_active_power", "Maximum Active Power", "other", "kW"),
)

BY_ID: dict[str, Parameter] = {p.id: p for p in PARAMETERS}

#: unit -> (canonical unit, factor). Case matters only where it is meaningful (mA vs MA).
_UNIT_FACTORS: dict[str, tuple[str, float]] = {
    "V": ("V", 1.0), "mV": ("V", 1e-3), "kV": ("V", 1e3),
    "A": ("A", 1.0), "mA": ("A", 1e-3),
    "W": ("kW", 1e-3), "kW": ("kW", 1.0), "MW": ("kW", 1e3),
    "var": ("kvar", 1e-3), "VAr": ("kvar", 1e-3), "kvar": ("kvar", 1.0), "kVAr": ("kvar", 1.0),
    "VA": ("kVA", 1e-3), "kVA": ("kVA", 1.0),
    "Wh": ("kWh", 1e-3), "kWh": ("kWh", 1.0), "MWh": ("kWh", 1e3),
    "varh": ("kvarh", 1e-3), "VArh": ("kvarh", 1e-3), "kvarh": ("kvarh", 1.0), "kVArh": ("kvarh", 1.0),
    "Hz": ("Hz", 1.0),
    "": ("", 1.0),
}


def unit_factor(unit: str, canonical: str) -> float | None:
    """Factor that turns a value in ``unit`` into ``canonical`` (None: not convertible)."""
    known = _UNIT_FACTORS.get(unit)
    if known is None or known[0] != canonical:
        return None
    return known[1]
