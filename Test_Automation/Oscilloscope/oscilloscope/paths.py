"""Folders, relative to this tool (nothing depends on the PC it runs on).

The look is shared with the other Qt tools: ``../Bluetooth/ble_ate/ui`` (theme and widgets), put on
``sys.path`` by :func:`add_sibling_tools`, the same way the Calibration tool does it.
"""
from __future__ import annotations

import sys
from pathlib import Path

from rootline_common import paths as rl_paths

CODE = "SCOPE"

PACKAGE_DIR = Path(__file__).resolve().parent
APP_DIR = PACKAGE_DIR.parent
TOOLS_DIR = APP_DIR.parent
BLUETOOTH_DIR = TOOLS_DIR / "Bluetooth"

CONFIG_DIR = PACKAGE_DIR / "config"                 # shipped, read-only
DEFAULTS_FILE = CONFIG_DIR / "defaults.json"
TEST_LIMITS_FILE = CONFIG_DIR / "test_limits.json"
INSTRUMENT_PROFILES_DIR = CONFIG_DIR / "instruments"

# Nothing is written in the program folder [A1-001]: sessions go to {dataRoot}\\SCOPE\\ (session_logger/store.py),
# the app log to %LOCALAPPDATA%\\Rootline\\Logs\\SCOPE.log, the user's overrides to %APPDATA%\\Rootline\\SCOPE\\.
OLD_SETTINGS_FILE = APP_DIR / "oscilloscope_settings.json"   # before Rootline 1.0; moved once (settings_file)


def settings_file() -> Path:
    """The user's overrides of defaults.json. An old file next to the program is moved here once
    (the old one is renamed *.migrated)."""
    target = rl_paths.user_config_dir() / CODE / "oscilloscope_settings.json"
    if OLD_SETTINGS_FILE.is_file() and not target.exists():
        import logging
        import shutil

        from rootline_common import naming
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(OLD_SETTINGS_FILE, target)
        moved = naming.unique(OLD_SETTINGS_FILE.with_name(OLD_SETTINGS_FILE.name + ".migrated"))
        OLD_SETTINGS_FILE.replace(moved)
        logging.getLogger(__name__).info("Settings moved from %s to %s", OLD_SETTINGS_FILE, target)
    return target


def add_sibling_tools() -> list[str]:
    """Puts the Bluetooth tool's folder on ``sys.path`` for its UI theme; returns what is missing."""
    if not (BLUETOOTH_DIR / "ble_ate" / "ui").is_dir():
        return [str(BLUETOOTH_DIR / "ble_ate" / "ui")]
    if str(BLUETOOTH_DIR) not in sys.path:
        sys.path.insert(0, str(BLUETOOTH_DIR))
    return []
