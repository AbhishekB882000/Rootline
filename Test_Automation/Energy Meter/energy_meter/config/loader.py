"""Meter register maps: one JSON file per model under config/manufacturers/<manufacturer>/.

Loading never raises: a file that fails validation is returned with its errors, shown in the
window and can't be connected. Communication never starts with an invalid map, nor with a map
whose ``verification.status`` is not "verified" (taken from the manufacturer's documentation).
See ADDING_A_METER.md for the format.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .. import parameters
from ..decoders.register_decoder import DATA_TYPES, ORDERS, Layout
from ..paths import METERS_DIR

FUNCTION_CODES = {3: "holding", 4: "input"}
BAUD_RATES = (300, 600, 1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200)
PARITIES = ("N", "E", "O")
MODBUS_MAX_READ = 125            # registers per FC 03/04 request (Modbus specification)
MIN_POLL_MS = 100
REQUIRED = ("manufacturer", "model", "protocol", "verification", "default_communication", "limits", "registers")
REG_REQUIRED = ("parameter", "display_name", "function_code", "address", "register_count", "register_type",
                "data_type", "byte_order", "word_order", "scaling_factor", "unit", "enabled")


@dataclass(frozen=True)
class Communication:
    baudrate: int = 9600
    slave_id: int = 1
    databits: int = 8
    parity: str = "N"
    stopbits: int = 1
    timeout: float = 1.0
    polling_interval_ms: int = 1000

    def problems(self) -> list[str]:
        out = []
        if self.baudrate not in BAUD_RATES:
            out.append(f"Baud rate {self.baudrate} is not one of {', '.join(map(str, BAUD_RATES))}.")
        if not 1 <= self.slave_id <= 247:
            out.append("Slave ID must be 1 to 247.")
        if self.databits not in (7, 8):
            out.append("Data bits must be 7 or 8 (Modbus RTU uses 8).")
        if self.parity not in PARITIES:
            out.append("Parity must be N, E or O.")
        if self.stopbits not in (1, 2):
            out.append("Stop bits must be 1 or 2.")
        if not 0.05 <= self.timeout <= 10:
            out.append("Response timeout must be 0.05 to 10 s.")
        if not MIN_POLL_MS <= self.polling_interval_ms <= 60000:
            out.append(f"Polling interval must be {MIN_POLL_MS} to 60000 ms.")
        return out


@dataclass(frozen=True)
class Register:
    parameter: str
    display_name: str
    function_code: int
    address: int
    register_count: int
    layout: Layout
    scaling_factor: float
    unit: str
    unit_factor: float              # unit -> the parameter's canonical unit
    enabled: bool
    available: bool                 # False: the model doesn't provide it (documented)
    polling_group: str
    read_priority: int
    note: str = ""
    unit_confirmed: bool = True     # False: the document doesn't print the unit (shown as "unit not confirmed")

    @property
    def canonical_unit(self) -> str:
        return parameters.BY_ID[self.parameter].unit

    @property
    def end(self) -> int:
        return self.address + self.register_count


@dataclass(frozen=True)
class MeterConfig:
    key: str                        # "carlo_gavazzi/EM540"
    path: Path
    manufacturer: str
    model: str
    verified: bool
    verification: dict[str, Any]
    communication: Communication
    max_registers_per_read: int
    max_gap_registers: int
    overflow_msw: int | None
    overflow_value: int | None
    registers: tuple[Register, ...]
    errors: tuple[str, ...] = ()
    raw: dict[str, Any] = field(default_factory=dict, repr=False)
    request_pause_ms: int = 0       # silence this meter needs between its answer and the next request

    @property
    def usable(self) -> bool:
        return self.verified and self.testable

    @property
    def testable(self) -> bool:
        """Valid and has registers: may be connected when the operator explicitly allows an
        unverified map (to check it against the meter's display)."""
        return not self.errors and any(r.enabled and r.available for r in self.registers)

    @property
    def why_not_usable(self) -> str:
        if self.errors:
            return "Configuration errors: " + "; ".join(self.errors)
        if not self.verified:
            return ("Register map not verified against the manufacturer's documentation: "
                    + str(self.verification.get("notes") or "see the config file"))
        if not any(r.enabled and r.available for r in self.registers):
            return "No enabled register in the configuration."
        return ""

    def supported(self) -> set[str]:
        return {r.parameter for r in self.registers if r.enabled and r.available}


def _int(value: Any, name: str, errors: list[str]) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        errors.append(f"{name} must be an integer.")
        return 0
    try:
        return int(value, 0) if isinstance(value, str) else value
    except ValueError:
        errors.append(f"{name} {value!r} is not an integer.")
        return 0


def parse(raw: Any, key: str = "", path: Path = Path()) -> MeterConfig:
    """Validate one config document. Never raises; problems go to ``errors``."""
    errors: list[str] = []
    if not isinstance(raw, dict):
        raw = {}
        errors.append("The file is not a JSON object.")
    for name in REQUIRED:
        if name not in raw:
            errors.append(f"Missing field '{name}'.")
    if raw.get("protocol") not in (None, "Modbus RTU"):
        errors.append(f"Protocol {raw.get('protocol')!r} is not supported (Modbus RTU only).")
    verification = raw.get("verification") if isinstance(raw.get("verification"), dict) else {}
    verified = verification.get("status") == "verified"
    if verified and not verification.get("source"):
        errors.append("A verified map must name its source document (verification.source).")

    comm_raw = raw.get("default_communication") if isinstance(raw.get("default_communication"), dict) else {}
    try:
        comm = Communication(
            baudrate=_int(comm_raw.get("baudrate", 9600), "baudrate", errors),
            slave_id=_int(comm_raw.get("slave_id", 1), "slave_id", errors),
            databits=_int(comm_raw.get("databits", 8), "databits", errors),
            parity=str(comm_raw.get("parity", "N")).upper()[:1],
            stopbits=_int(comm_raw.get("stopbits", 1), "stopbits", errors),
            timeout=float(comm_raw.get("timeout", 1.0)),
            polling_interval_ms=_int(comm_raw.get("polling_interval_ms", 1000), "polling_interval_ms", errors))
    except (TypeError, ValueError):
        errors.append("default_communication has a non-numeric value.")
        comm = Communication()
    errors += [f"default_communication: {p}" for p in comm.problems()]

    limits = raw.get("limits") if isinstance(raw.get("limits"), dict) else {}
    max_read = _int(limits.get("max_registers_per_read", MODBUS_MAX_READ), "limits.max_registers_per_read", errors)
    if not 1 <= max_read <= MODBUS_MAX_READ:
        errors.append(f"limits.max_registers_per_read must be 1 to {MODBUS_MAX_READ}.")
    max_gap = _int(limits.get("max_gap_registers", 0), "limits.max_gap_registers", errors)
    if not 0 <= max_gap <= 32:
        errors.append("limits.max_gap_registers must be 0 to 32.")
    pause = _int(limits.get("request_pause_ms", 0), "limits.request_pause_ms", errors)
    if not 0 <= pause <= 1000:
        errors.append("limits.request_pause_ms must be 0 to 1000.")
    supported_fc = limits.get("supported_function_codes", [3, 4])
    if not isinstance(supported_fc, list) or not set(supported_fc) <= set(FUNCTION_CODES):
        errors.append("limits.supported_function_codes may only contain 3 and 4.")
        supported_fc = [3, 4]
    markers = raw.get("invalid_markers") if isinstance(raw.get("invalid_markers"), dict) else {}
    overflow_msw = _int(markers["overflow_msw"], "invalid_markers.overflow_msw", errors) if "overflow_msw" in markers else None
    overflow_value = _int(markers["overflow_value"], "invalid_markers.overflow_value", errors) if "overflow_value" in markers else None

    registers: list[Register] = []
    seen: set[str] = set()
    raw_regs = raw.get("registers") if isinstance(raw.get("registers"), list) else []
    if "registers" in raw and not isinstance(raw.get("registers"), list):
        errors.append("'registers' must be a list.")
    for i, reg in enumerate(raw_regs):
        where = f"register {i + 1}"
        if not isinstance(reg, dict):
            errors.append(f"{where} is not an object.")
            continue
        missing = [k for k in REG_REQUIRED if k not in reg]
        where = f"register {i + 1} ({reg.get('parameter', '?')})"
        if missing:
            errors.append(f"{where} lacks {', '.join(missing)}.")
            continue
        pid = reg["parameter"]
        if pid not in parameters.BY_ID:
            errors.append(f"{where}: unknown parameter identifier (see energy_meter/parameters.py).")
            continue
        if pid in seen:
            errors.append(f"{where}: parameter identifier used twice.")
        seen.add(pid)
        fc = _int(reg["function_code"], f"{where} function_code", errors)
        if fc not in supported_fc:
            errors.append(f"{where}: function code {fc} is not supported by this meter config.")
        if reg["register_type"] != FUNCTION_CODES.get(fc):
            errors.append(f"{where}: register_type {reg['register_type']!r} does not match function code {fc}.")
        address = _int(reg["address"], f"{where} address", errors)
        count = _int(reg["register_count"], f"{where} register_count", errors)
        dtype = reg["data_type"]
        if dtype not in DATA_TYPES:
            errors.append(f"{where}: data type {dtype!r} is not one of {', '.join(DATA_TYPES)}.")
            continue
        if count != DATA_TYPES[dtype][0]:
            errors.append(f"{where}: {dtype} needs {DATA_TYPES[dtype][0]} register(s), register_count is {count}.")
        if count > max_read:
            errors.append(f"{where}: {count} registers exceed max_registers_per_read {max_read}.")
        if not (0 <= address and address + count - 1 <= 0xFFFF):
            errors.append(f"{where}: address 0x{address:X} + {count} is outside 0x0000-0xFFFF.")
        if reg["byte_order"] not in ORDERS or reg["word_order"] not in ORDERS:
            errors.append(f"{where}: byte_order and word_order must be 'big' or 'little'.")
            continue
        scaling = reg["scaling_factor"]
        if isinstance(scaling, bool) or not isinstance(scaling, (int, float)) or not math.isfinite(scaling) or scaling == 0:
            errors.append(f"{where}: scaling_factor must be a finite, non-zero number.")
            continue
        canonical = parameters.BY_ID[pid].unit
        factor = parameters.unit_factor(str(reg["unit"]), canonical)
        if factor is None:
            errors.append(f"{where}: unit {reg['unit']!r} can't be converted to {canonical or 'dimensionless'!r}.")
            continue
        registers.append(Register(
            parameter=pid, display_name=str(reg["display_name"]), function_code=fc, address=address,
            register_count=count, layout=Layout(dtype, reg["byte_order"], reg["word_order"]),
            scaling_factor=float(scaling), unit=str(reg["unit"]), unit_factor=factor,
            enabled=bool(reg["enabled"]), available=bool(reg.get("available", True)),
            polling_group=str(reg.get("polling_group", "default")), read_priority=_int(reg.get("read_priority", 1),
                                                                                      f"{where} read_priority", errors),
            note=str(reg.get("note", "")), unit_confirmed=bool(reg.get("unit_confirmed", True))))
    if verified and not registers:
        errors.append("A verified map needs at least one register.")
    return MeterConfig(
        key=key, path=path, manufacturer=str(raw.get("manufacturer", "?")), model=str(raw.get("model", "?")),
        verified=verified, verification=verification, communication=comm, max_registers_per_read=max_read,
        max_gap_registers=max_gap, overflow_msw=overflow_msw, overflow_value=overflow_value,
        registers=tuple(registers), errors=tuple(errors), raw=raw, request_pause_ms=pause)


def load_file(path: Path, root: Path = METERS_DIR) -> MeterConfig:
    key = path.relative_to(root).with_suffix("").as_posix() if path.is_relative_to(root) else path.stem
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return MeterConfig(key=key, path=path, manufacturer=path.parent.name, model=path.stem, verified=False,
                           verification={}, communication=Communication(), max_registers_per_read=1,
                           max_gap_registers=0, overflow_msw=None, overflow_value=None, registers=(),
                           errors=(f"Cannot read {path.name}: {exc}",))
    return parse(raw, key, path)


def load_all(root: Path = METERS_DIR) -> list[MeterConfig]:
    """Every config under ``root``, sorted by manufacturer then model."""
    configs = [load_file(p, root) for p in sorted(root.glob("*/*.json"))]
    return sorted(configs, key=lambda c: (c.manufacturer.lower(), c.model.lower()))
