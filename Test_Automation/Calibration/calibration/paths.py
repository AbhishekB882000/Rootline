"""Folders, relative to this tool. The BLE and Modbus layers are the sibling tools' own packages.

Calibration reuses, without copying:
  ../Bluetooth      ble_ate: BleController (BLE link), command_function (registry, codec, CommandService)
  ../Energy Meter   energy_meter: register maps, MeterService (Modbus RTU), SimulatedMeter
"""
from __future__ import annotations

import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
TOOLS_DIR = APP_DIR.parent
BLUETOOTH_DIR = TOOLS_DIR / "Bluetooth"
METER_DIR = TOOLS_DIR / "Energy Meter"

CONFIG_DIR = Path(__file__).resolve().parent / "config"
CHARGER_MAP_FILE = CONFIG_DIR / "charger_map.json"
SESSIONS_DIR = APP_DIR / "sessions"          # one JSON per session: original gains, every write, results
REPORTS_DIR = APP_DIR / "reports"            # CSV / PDF reports
LOG_DIR = APP_DIR / "logs"
SETTINGS_FILE = APP_DIR / "calibration_settings.json"


def add_sibling_tools() -> list[str]:
    """Puts the Bluetooth and Energy Meter packages on sys.path; returns the folders that are missing."""
    missing = []
    for folder, package in ((BLUETOOTH_DIR, "ble_ate"), (METER_DIR, "energy_meter")):
        if not (folder / package).is_dir():
            missing.append(str(folder / package))
            continue
        if str(folder) not in sys.path:
            sys.path.insert(0, str(folder))
    return missing
