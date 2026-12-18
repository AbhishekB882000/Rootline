"""Skills settings (settings/skills.json) and the BLE item names they may use."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FILE = ROOT / "settings" / "skills.json"


def load(path: Path = DEFAULT_FILE) -> dict[str, Any]:
    cfg = json.loads(path.read_text(encoding="utf-8"))
    check_ble_items(cfg)
    return cfg


def ble_item_names(cfg: dict[str, Any]) -> set[str]:
    """The item names in EVAC ble_items.json, the existing verified list."""
    path = (ROOT / cfg["ble_items_file"]).resolve()
    if not path.is_file():
        raise FileNotFoundError(f"BLE item list not found: {path}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    items = raw.get("items", raw)
    return {k for k in items if not k.startswith("_")}


def check_ble_items(cfg: dict[str, Any]) -> None:
    """Refuse a BLE item that is not in the existing scripts (nothing invented)."""
    known = ble_item_names(cfg)
    unknown = sorted(set(cfg["ble"]["items"].values()) - known)
    if unknown:
        raise ValueError(f"skills settings: BLE items not in ble_items.json: {unknown}")
