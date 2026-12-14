"""The OCPP network the charger uses during a run: cfg.net_mode = 'wifi' or 'sim'.

* ``wifi``  the charger joins this PC's mobile hotspot (instrument 'net') and reaches the mock CSMS
            on the hotspot address. Every SIM-specific check is skipped.
* ``sim``   the charger stays on its SIM (cellular); the hotspot is never touched, the charger's
            Wi-Fi is not configured and no Wi-Fi check runs. The mock CSMS gets a public address.

Tests declare what they need per mode in the catalogue (``network:``, see catalogue.TestDef);
a test that lists only one mode is SKIPPED in the other. One rule for the runner, the steps,
the sync comparison and the web UI.
"""
from __future__ import annotations

from typing import Any

from .core.errors import MissingConfig

MODES = ("wifi", "sim")
LABELS = {"wifi": "Wi-Fi (PC mobile hotspot)", "sim": "SIM (cellular)"}
_ALIASES = {"sim": "sim", "cellular": "sim", "gsm": "sim", "lte": "sim", "4g": "sim",
            "wifi": "wifi", "wi-fi": "wifi", "hotspot": "wifi", "": "wifi"}
#: BLE items that report the link of each mode (0x74 D6 Wi-Fi, D7 cellular).
LINK_ITEMS = {"wifi": ("wifi_status",), "sim": ("gsm_status",)}


def net_mode(cfg: dict[str, Any] | None) -> str:
    """cfg.net_mode -> 'wifi' (the default when unset) or 'sim'. Raises MissingConfig for anything else."""
    raw = str((cfg or {}).get("net_mode") or "").strip().lower()
    if raw in _ALIASES:
        return _ALIASES[raw]
    raise MissingConfig(f"cfg.net_mode '{raw}' is not 'wifi' or 'sim'")


def other(mode: str) -> str:
    return "wifi" if mode == "sim" else "sim"
