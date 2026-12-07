"""Folders, relative to this tool. The look is the Bluetooth tool's (ble_ate.ui.theme / widgets), not a copy."""
from __future__ import annotations

import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
TOOLS_DIR = APP_DIR.parent
BLUETOOTH_DIR = TOOLS_DIR / "Bluetooth"

VOLTAGE_MAP_FILE = Path(__file__).resolve().parent / "config" / "voltage_map.json"
SETTINGS_FILE = APP_DIR / "ev_simulator_settings.json"     # last COM port, slave ID, baud rate (per PC)
LOG_DIR = APP_DIR / "logs"


def add_sibling_tools() -> list[str]:
    """Puts the Bluetooth tool's package on sys.path (for the theme); returns what is missing."""
    if not (BLUETOOTH_DIR / "ble_ate").is_dir():
        return [str(BLUETOOTH_DIR / "ble_ate")]
    if str(BLUETOOTH_DIR) not in sys.path:
        sys.path.insert(0, str(BLUETOOTH_DIR))
    return []
