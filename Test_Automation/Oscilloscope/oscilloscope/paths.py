"""Folders, relative to this tool (nothing depends on the PC it runs on).

The look is shared with the other Qt tools: ``../Bluetooth/ble_ate/ui`` (theme and widgets), put on
``sys.path`` by :func:`add_sibling_tools`, the same way the Calibration tool does it.
"""
from __future__ import annotations

import sys
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
APP_DIR = PACKAGE_DIR.parent
TOOLS_DIR = APP_DIR.parent
BLUETOOTH_DIR = TOOLS_DIR / "Bluetooth"

CONFIG_DIR = PACKAGE_DIR / "config"                 # shipped, read-only
DEFAULTS_FILE = CONFIG_DIR / "defaults.json"
TEST_LIMITS_FILE = CONFIG_DIR / "test_limits.json"
INSTRUMENT_PROFILES_DIR = CONFIG_DIR / "instruments"

SESSIONS_DIR = APP_DIR / "sessions"                 # one folder per session (session.db, waveforms, reports)
LOG_DIR = APP_DIR / "logs"
SETTINGS_FILE = APP_DIR / "oscilloscope_settings.json"   # user overrides of defaults.json


def add_sibling_tools() -> list[str]:
    """Puts the Bluetooth tool's folder on ``sys.path`` for its UI theme; returns what is missing."""
    if not (BLUETOOTH_DIR / "ble_ate" / "ui").is_dir():
        return [str(BLUETOOTH_DIR / "ble_ate" / "ui")]
    if str(BLUETOOTH_DIR) not in sys.path:
        sys.path.insert(0, str(BLUETOOTH_DIR))
    return []
