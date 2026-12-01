"""EV Simulator vehicle data: EV_Sim.xlsx (read only, never written).

  Sheet "EV_Sim"    header in row 1 (columns found BY NAME), one row per vehicle + onboard-
                    charger option; rows whose Include is not "Y" are skipped.
  Sheet "Settings"  Setting | Value | Unit | Meaning, read BY NAME (not by cell).

Read with openpyxl data_only=True, so the formula columns give Excel's cached values. A
formula column with no cached value (e.g. a file saved by a program that does not compute
formulas) is computed here with the sheet's own formula, ROUND(...,1) included.

A missing file / sheet / column is an error (load() never raises: Catalogue.error says why,
and the rest of Load_Sim keeps working). A row with a missing or non-numeric required value
is skipped and listed in one warning.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
DEFAULT_PATH = HERE / "EV_Sim.xlsx"
VEHICLE_SHEET, SETTINGS_SHEET = "EV_Sim", "Settings"

#: Settings by name, with the values the spec and the shipped sheet give, used only if the
#: Settings sheet lacks one (with a warning).
SETTINGS_DEFAULTS: Dict[str, float] = {
    "Nominal_V_per_phase": 230.0, "Charge_Efficiency": 0.92, "Max_A_1ph_for_3ph_OBC": 32.0,
    "Rampup_End_SOC": 2.0, "Rampup_Time_s": 10.0, "Rampdown_Start_SOC": 99.0,
    "Taper_Start_SOC": 95.0, "Taper_End_Fraction": 0.10,
}
REQUIRED_COLUMNS = ("Vehicle_ID", "Brand", "Model", "OBC_kW", "OBC_Phases", "Battery_kWh_Usable", "Include")
FORMULA_COLUMNS = ("Max_A_per_phase", "Max_A_on_1ph_Charger", "Est_Full_Charge_h", "Display_Name")


@dataclass(frozen=True)
class Vehicle:
    vehicle_id: str
    brand: str
    model: str
    obc_kw: float
    obc_phases: int
    obc_option: str
    battery_kwh_gross: Optional[float]
    battery_kwh_usable: float
    max_a_per_phase: float
    max_a_on_1ph_charger: float
    est_full_charge_h: float
    display_name: str
    data_quality: str
    notes: str
    computed: Tuple[str, ...] = ()       # formula columns computed here (no cached value)

    def to_dict(self) -> Dict[str, Any]:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


@dataclass
class Catalogue:
    path: str
    vehicles: List[Vehicle] = field(default_factory=list)
    settings: Dict[str, float] = field(default_factory=lambda: dict(SETTINGS_DEFAULTS))
    warnings: List[str] = field(default_factory=list)
    error: str = ""

    def get(self, vehicle_id: str) -> Optional[Vehicle]:
        return next((v for v in self.vehicles if v.vehicle_id == vehicle_id), None)

    def to_dict(self) -> Dict[str, Any]:
        return {"path": self.path, "error": self.error, "warnings": list(self.warnings),
                "settings": dict(self.settings), "vehicles": [v.to_dict() for v in self.vehicles]}


def excel_round(x: float, digits: int = 1) -> float:
    """Excel's ROUND (half away from zero), not Python's banker's rounding."""
    q = Decimal(1).scaleb(-digits)
    return float(Decimal(repr(x)).quantize(q, rounding=ROUND_HALF_UP))   # HALF_UP = away from zero


def formula_max_a_per_phase(obc_kw: float, phases: int, nominal_v: float) -> float:
    return excel_round(obc_kw * 1000 / (nominal_v * phases), 1)


def formula_max_a_on_1ph(obc_kw: float, phases: int, nominal_v: float, max_a_1ph_for_3ph: float) -> float:
    if phases == 1:
        return formula_max_a_per_phase(obc_kw, phases, nominal_v)
    return min(max_a_1ph_for_3ph, excel_round(obc_kw * 1000 / nominal_v, 1))


def formula_est_full_h(usable_kwh: float, obc_kw: float, efficiency: float) -> float:
    return excel_round(usable_kwh / (obc_kw * efficiency), 1)


def formula_display_name(brand: str, model: str, gross: Any, obc_kw: float, phases: int) -> str:
    return f"{brand} {model} ({_num_text(gross)} kWh) - {_num_text(obc_kw)} kW {'3-ph' if phases == 3 else '1-ph'} OBC"


def _num_text(x: Any) -> str:
    return f"{x:g}" if isinstance(x, (int, float)) and not isinstance(x, bool) else str(x if x is not None else "")


def _number(x: Any) -> Optional[float]:
    """A finite number, or None (blank, text, bool, NaN). Numeric text ("7.2") counts."""
    if isinstance(x, bool) or x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x) if math.isfinite(x) else None
    try:
        value = float(str(x).strip())
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _text(x: Any) -> str:
    return "" if x is None else str(x).strip()


def load(path: Optional[Any] = None) -> Catalogue:
    path = Path(path) if path else DEFAULT_PATH
    cat = Catalogue(path=str(path))
    if not path.is_file():
        cat.error = f"Vehicle data file not found: {path}"
        return cat
    try:
        import openpyxl
    except ImportError:
        cat.error = "openpyxl is not installed for this Python (py -m pip install openpyxl)."
        return cat
    try:
        wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    except Exception as exc:
        cat.error = f"Cannot open {path.name}: {exc}"
        return cat
    try:
        if VEHICLE_SHEET not in wb.sheetnames:
            cat.error = f'{path.name} has no sheet "{VEHICLE_SHEET}" (sheets: {", ".join(wb.sheetnames)}).'
            return cat
        _read_settings(wb, cat)
        _read_vehicles(wb[VEHICLE_SHEET], cat)
    finally:
        wb.close()
    return cat


def _read_settings(wb: Any, cat: Catalogue) -> None:
    if SETTINGS_SHEET not in wb.sheetnames:
        cat.warnings.append(f'No "{SETTINGS_SHEET}" sheet: using the built-in defaults '
                            + ", ".join(f"{k}={v:g}" for k, v in SETTINGS_DEFAULTS.items()) + ".")
        return
    rows = list(wb[SETTINGS_SHEET].iter_rows(values_only=True))
    if not rows:
        cat.warnings.append(f'"{SETTINGS_SHEET}" sheet is empty: using the built-in defaults.')
        return
    header = [_text(c) for c in rows[0]]
    try:
        name_col, value_col = header.index("Setting"), header.index("Value")
    except ValueError:
        cat.warnings.append(f'"{SETTINGS_SHEET}" sheet has no Setting / Value columns: using the built-in defaults.')
        return
    found: Dict[str, float] = {}
    bad: List[str] = []
    for row in rows[1:]:
        if len(row) <= max(name_col, value_col):
            continue
        name = _text(row[name_col])
        if name in SETTINGS_DEFAULTS:
            value = _number(row[value_col])
            if value is None:
                bad.append(name)
            else:
                found[name] = value
    missing = [k for k in SETTINGS_DEFAULTS if k not in found]
    cat.settings.update(found)
    if missing:
        cat.warnings.append("Settings missing or not numeric, built-in default used: "
                            + ", ".join(f"{k}={SETTINGS_DEFAULTS[k]:g}" for k in missing) + ".")
    s = cat.settings
    if s["Nominal_V_per_phase"] <= 0 or not 0 < s["Charge_Efficiency"] <= 1:
        cat.error = "Settings: Nominal_V_per_phase must be above 0 and Charge_Efficiency 0-1."


def _read_vehicles(ws: Any, cat: Catalogue) -> None:
    rows = ws.iter_rows(values_only=True)
    header_row = next(rows, None)
    if header_row is None:
        cat.error = f'Sheet "{VEHICLE_SHEET}" is empty.'
        return
    header = [_text(c) for c in header_row]
    col = {name: i for i, name in enumerate(header) if name}
    missing = [c for c in REQUIRED_COLUMNS if c not in col]
    if missing:
        cat.error = f'Sheet "{VEHICLE_SHEET}" is missing column(s): {", ".join(missing)}.'
        return
    s = cat.settings
    skipped: List[str] = []
    seen = set()
    computed_count = 0
    for number, row in enumerate(rows, start=2):
        cell = lambda name: row[col[name]] if name in col and col[name] < len(row) else None  # noqa: E731
        if all(c is None for c in row):
            continue
        if _text(cell("Include")).upper() != "Y":
            continue
        vid = _text(cell("Vehicle_ID"))
        label = vid or f"row {number}"
        obc_kw, phases, usable = _number(cell("OBC_kW")), _number(cell("OBC_Phases")), _number(cell("Battery_kWh_Usable"))
        brand, model = _text(cell("Brand")), _text(cell("Model"))
        if (not vid or not brand or not model or obc_kw is None or obc_kw <= 0 or phases not in (1.0, 3.0)
                or usable is None or usable <= 0):
            skipped.append(label)
            continue
        if vid in seen:
            skipped.append(f"{vid} (duplicate)")
            continue
        seen.add(vid)
        phases_i = int(phases)
        gross = _number(cell("Battery_kWh_Gross"))
        computed = []
        max_pp = _number(cell("Max_A_per_phase"))
        if max_pp is None:
            max_pp = formula_max_a_per_phase(obc_kw, phases_i, s["Nominal_V_per_phase"]); computed.append("Max_A_per_phase")
        max_1ph = _number(cell("Max_A_on_1ph_Charger"))
        if max_1ph is None:
            max_1ph = formula_max_a_on_1ph(obc_kw, phases_i, s["Nominal_V_per_phase"], s["Max_A_1ph_for_3ph_OBC"])
            computed.append("Max_A_on_1ph_Charger")
        est = _number(cell("Est_Full_Charge_h"))
        if est is None:
            est = formula_est_full_h(usable, obc_kw, s["Charge_Efficiency"]); computed.append("Est_Full_Charge_h")
        name = _text(cell("Display_Name"))
        if not name:
            name = formula_display_name(brand, model, gross if gross is not None else usable, obc_kw, phases_i)
            computed.append("Display_Name")
        if max_pp <= 0 or max_1ph <= 0:
            skipped.append(label)
            continue
        computed_count += bool(computed)
        cat.vehicles.append(Vehicle(
            vehicle_id=vid, brand=brand, model=model, obc_kw=obc_kw, obc_phases=phases_i,
            obc_option=_text(cell("OBC_Option")), battery_kwh_gross=gross, battery_kwh_usable=usable,
            max_a_per_phase=max_pp, max_a_on_1ph_charger=max_1ph, est_full_charge_h=est, display_name=name,
            data_quality=_text(cell("Data_Quality")), notes=_text(cell("Notes")), computed=tuple(computed)))
    if skipped:
        cat.warnings.append(f"Skipped {len(skipped)} row(s) with a missing or invalid required value: "
                            + ", ".join(skipped) + ".")
    if computed_count:
        cat.warnings.append(f"{computed_count} row(s) had no cached formula values; computed with the sheet's formulas.")
    if not cat.vehicles and not cat.error:
        cat.error = f'No usable vehicle rows (Include = Y) in sheet "{VEHICLE_SHEET}".'
