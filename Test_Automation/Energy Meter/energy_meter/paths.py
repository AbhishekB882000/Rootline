"""Folders, relative to this tool's own folder (nothing depends on the PC it runs on)."""
from __future__ import annotations

from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
PACKAGE_DIR = Path(__file__).resolve().parent
METERS_DIR = PACKAGE_DIR / "config" / "manufacturers"
LOG_DIR = APP_DIR / "logs"
SETTINGS_FILE = APP_DIR / "energy_meter_settings.json"
UI_FILE = PACKAGE_DIR / "ui" / "index.html"
