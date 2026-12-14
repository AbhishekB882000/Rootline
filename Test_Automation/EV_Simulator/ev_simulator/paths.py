"""Folders. The look is the Bluetooth tool's (ble_ate.ui.theme / widgets), not a copy.

Nothing is written in the program folder [A1-001]: settings live in %APPDATA%\\Rootline\\config.json
(tools.EVSIM), an edited voltage map in %APPDATA%\\Rootline\\EVSIM\\, runs in the data folder."""
from __future__ import annotations

import sys
from pathlib import Path

from rootline_common import paths as rl_paths

CODE = "EVSIM"

APP_DIR = Path(__file__).resolve().parent.parent
TOOLS_DIR = APP_DIR.parent
BLUETOOTH_DIR = TOOLS_DIR / "Bluetooth"

VOLTAGE_MAP_FILE = Path(__file__).resolve().parent / "config" / "voltage_map.json"   # shipped, read-only
OLD_SETTINGS_FILE = APP_DIR / "ev_simulator_settings.json"   # before Rootline 1.0; moved to config.json once


def user_voltage_map_file() -> Path:
    """This PC's voltage map, once it was edited (Edit voltage map). It wins over the shipped one."""
    return rl_paths.user_config_dir() / CODE / "voltage_map.json"


def voltage_map_to_load() -> Path:
    user = user_voltage_map_file()
    return user if user.is_file() else VOLTAGE_MAP_FILE


def add_sibling_tools() -> list[str]:
    """Puts the Bluetooth tool's package on sys.path (for the theme); returns what is missing."""
    if not (BLUETOOTH_DIR / "ble_ate").is_dir():
        return [str(BLUETOOTH_DIR / "ble_ate")]
    if str(BLUETOOTH_DIR) not in sys.path:
        sys.path.insert(0, str(BLUETOOTH_DIR))
    return []
