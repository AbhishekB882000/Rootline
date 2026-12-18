"""Charger identification (spec section 4)."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from .db import Database


@dataclass
class Identity:
    part_number: str | None = None
    sw_version: str | None = None
    mac: str | None = None
    model_from_version: str | None = None
    model_from_part: str | None = None
    rating_kw: str | None = None
    phases: int | None = None
    max_current_a: float | None = None
    expected_duty_pct: float | None = None
    known_unit: bool | None = None
    simulated_entry: bool = False
    problem: str = ""  # set when the run must stop

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def version_model(sw_version: str, models: dict[str, str]) -> str | None:
    """'35.32.9.77' -> 'Spin LC' (the first two parts give the model)."""
    parts = str(sw_version).split(".")
    if len(parts) < 2:
        return None
    return models.get(f"{parts[0]}.{parts[1]}")


def identify(
    part_number: str, sw_version: str, mac: str, db: Database, limits: dict[str, Any]
) -> Identity:
    ident = Identity(part_number, sw_version, mac)
    ident.model_from_version = version_model(sw_version, limits["models"])
    entry = db.part_number(part_number)
    if entry is None:
        ident.problem = (
            f"unknown part number {part_number!r}: enter it in the database "
            "(limits are never guessed)"
        )
        return ident
    if ident.model_from_version is None:
        ident.problem = f"unknown software version {sw_version!r}: no Spin model for it"
        return ident
    ident.model_from_part = entry.model
    ident.simulated_entry = entry.simulated
    if entry.model != ident.model_from_version:
        ident.problem = (
            f"possible wrong firmware: part number is {entry.model}, "
            f"software version {sw_version} is {ident.model_from_version}"
        )
        return ident
    rating = limits["ratings"].get(entry.rating_kw)
    if rating is None:
        ident.problem = (
            f"part number {part_number!r} has an unknown rating {entry.rating_kw!r}"
        )
        return ident
    ident.rating_kw = entry.rating_kw
    ident.phases = int(rating["phases"])
    ident.max_current_a = float(rating["max_current_a"])
    ident.expected_duty_pct = round(
        ident.max_current_a / limits["pwm_amps_per_percent"], 2
    )
    ident.known_unit = db.seen_unit(mac, part_number)
    return ident
