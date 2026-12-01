"""The charger calibration map (config/charger_map.json): which command reads and which gain
corrects each parameter, and which reference-meter value it is compared with.

Adding a charger model or a parameter is a change to that file, not to the engine. Every
command code is checked against the BLE command registry, so a typo can't send a wrong frame.
"""
from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .paths import CHARGER_MAP_FILE

KINDS = ("voltage", "current", "power")
PHASES = ("R", "Y", "B")


class MapError(ValueError):
    """The calibration map is missing, unreadable or inconsistent."""


@dataclass(frozen=True)
class Kind:
    kind: str
    title: str
    unit: str
    min_reference: float
    order: int


@dataclass(frozen=True)
class Parameter:
    id: str
    label: str
    kind: str
    phase: str
    reading_code: int
    reading_name: str
    gain_code: int
    gain_name: str
    meter: tuple[str, ...]                 # reference parameters, first supported wins
    meter_single_phase: tuple[str, ...]    # extra fallbacks when the charger is single phase
    meter_factor: float                    # reference (meter's standard unit) x factor = charger unit
    default_gain: int | None = None        # the charger's factory default gain

    def meter_choices(self, single_phase: bool) -> tuple[str, ...]:
        return self.meter + (self.meter_single_phase if single_phase else ())


@dataclass(frozen=True)
class OtherGain:
    """A gain that is only read and compared with its default (never written by the calibration)."""
    id: str
    label: str
    code: int
    name: str
    default_gain: int | None


@dataclass(frozen=True)
class ChargerMap:
    charger: str
    source: str
    confirmed: dict[str, str]
    phase_code: int
    phase_sub: int
    phase_byte: int
    phase_single: int
    phase_three: int
    serial_code: int | None
    firmware_code: int | None
    gain_get_sub: int
    gain_set_sub: int
    gain_min: int
    gain_max: int
    kinds: tuple[Kind, ...]
    parameters: tuple[Parameter, ...]
    other_gains: tuple[OtherGain, ...] = ()

    def defaults(self, single_phase: bool | None = None) -> dict[str, int]:
        """Factory default gains of the calibrated parameters (applicable ones when the phases are known)."""
        params = self.parameters if single_phase is None else self.applicable(single_phase)
        return {p.id: p.default_gain for p in params if p.default_gain is not None}

    def kind(self, kind: str) -> Kind:
        return next(k for k in self.kinds if k.kind == kind)

    def by_id(self, pid: str) -> Parameter:
        return next(p for p in self.parameters if p.id == pid)

    def applicable(self, single_phase: bool) -> list[Parameter]:
        return [p for p in self.parameters if not single_phase or p.phase == "R"]

    # ---- the formats confirmed for this charger ------------------------------------
    @staticmethod
    def decode_gain(data: bytes) -> int:
        return int.from_bytes(data[:4], "big")

    @staticmethod
    def encode_gain(gain: int) -> bytes:
        return int(gain).to_bytes(4, "big")

    @staticmethod
    def decode_reading(data: bytes) -> float:
        return struct.unpack(">f", bytes(data[:4]))[0]


def _code(value: Any, where: str) -> int:
    try:
        return int(str(value), 16)
    except ValueError:
        raise MapError(f"{where}: {value!r} is not a hex code") from None


def load(path: Path = CHARGER_MAP_FILE, registry: Any = None) -> ChargerMap:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise MapError(f"Cannot read the calibration map {path}: {exc}") from None
    return parse(raw, registry)


def parse(raw: Any, registry: Any = None) -> ChargerMap:
    if not isinstance(raw, dict):
        raise MapError("The calibration map must be a JSON object.")
    try:
        phase, gain, ident = raw["phase_command"], raw["gain"], raw.get("identification", {})
        kinds = tuple(Kind(k["kind"], k["title"], k["unit"], float(k["min_reference"]), int(k["order"]))
                      for k in raw["kinds"])
        params = []
        for p in raw["parameters"]:
            where = f"parameter {p.get('id', '?')}"
            params.append(Parameter(
                p["id"], p["label"], p["kind"], p["phase"], _code(p["reading"]["command"], where),
                p["reading"].get("name", ""), _code(p["gain"]["command"], where), p["gain"].get("name", ""),
                tuple(p["meter"]), tuple(p.get("meter_single_phase", ())), float(p.get("meter_factor", 1.0)),
                _code(p["gain"]["default"], where) if p["gain"].get("default") else None))
        others = tuple(OtherGain(o["id"], o["label"], _code(o["command"], f"other gain {o.get('id', '?')}"),
                                 o.get("name", ""), _code(o["default"], o["id"]) if o.get("default") else None)
                       for o in raw.get("other_gains", []))
        cmap = ChargerMap(
            str(raw.get("charger", "")), str(raw.get("source", "")), dict(raw.get("confirmed", {})),
            _code(phase["command"], "phase_command"), _code(phase["get_sub"], "phase_command"), int(phase["byte"]),
            int(phase["single"]), int(phase["three"]),
            _code(ident["serial"], "identification") if ident.get("serial") else None,
            _code(ident["firmware"], "identification") if ident.get("firmware") else None,
            _code(gain["get_sub"], "gain"), _code(gain["set_sub"], "gain"), int(gain["min"]), int(gain["max"]),
            kinds, tuple(params), others)
    except (KeyError, TypeError) as exc:
        raise MapError(f"The calibration map lacks or mistypes {exc}.") from None
    problems = []
    if gain.get("format") != "uint32_be":
        problems.append(f"gain format {gain.get('format')!r} is not implemented (only uint32_be)")
    if not 4 <= cmap.phase_byte <= 7:
        problems.append("phase_command byte must be 4..7 (D4..D7)")
    if not 0 < cmap.gain_min < cmap.gain_max <= 0xFFFFFFFF:
        problems.append("gain min/max must satisfy 0 < min < max <= 0xFFFFFFFF")
    seen = set()
    for p in cmap.parameters:
        if p.id in seen:
            problems.append(f"{p.id} appears twice")
        seen.add(p.id)
        if p.kind not in KINDS or p.kind not in {k.kind for k in cmap.kinds}:
            problems.append(f"{p.id}: unknown kind {p.kind!r}")
        if p.phase not in PHASES:
            problems.append(f"{p.id}: unknown phase {p.phase!r}")
        if not p.meter:
            problems.append(f"{p.id}: no reference meter parameter")
        if p.meter_factor <= 0:
            problems.append(f"{p.id}: meter_factor must be positive")
    for where, default in [(p.id, p.default_gain) for p in cmap.parameters] + [(o.id, o.default_gain)
                                                                              for o in cmap.other_gains]:
        if default is not None and not cmap.gain_min <= default <= cmap.gain_max:
            problems.append(f"{where}: default gain 0x{default:X} is outside the gain range")
    if registry is not None:
        codes = [("phase", cmap.phase_code)] + [(p.id, c) for p in cmap.parameters for c in (p.reading_code, p.gain_code)]
        codes += [(o.id, o.code) for o in cmap.other_gains]
        codes += [("identification", c) for c in (cmap.serial_code, cmap.firmware_code) if c is not None]
        for where, code in codes:
            if registry.by_code(code) is None:
                problems.append(f"{where}: command 0x{code:02X} is not in the BLE command registry")
        for p in cmap.parameters:
            command = registry.by_code(p.gain_code)
            if command is not None:
                gets = {o.value for o in command.get_options}
                sets = {o.value for o in command.set_options}
                if cmap.gain_get_sub not in gets or cmap.gain_set_sub not in sets:
                    problems.append(f"{p.id}: gain 0x{p.gain_code:02X} has no GET 0x{cmap.gain_get_sub:02X} / "
                                    f"SET 0x{cmap.gain_set_sub:02X} in the registry")
    if problems:
        raise MapError("Calibration map is invalid: " + "; ".join(problems) + ".")
    return cmap
