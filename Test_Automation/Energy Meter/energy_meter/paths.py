"""Folders, relative to this tool's own folder (nothing depends on the PC it runs on)."""
from __future__ import annotations

from pathlib import Path

CODE = "EMETER"   # Rootline tool code: sessions in {dataRoot}\\EMETER\\, settings in config.json tools.EMETER

APP_DIR = Path(__file__).resolve().parent.parent
PACKAGE_DIR = Path(__file__).resolve().parent
METERS_DIR = PACKAGE_DIR / "config" / "manufacturers"
OLD_SETTINGS_FILE = APP_DIR / "energy_meter_settings.json"   # before Rootline 1.0; moved to config.json once
UI_FILE = PACKAGE_DIR / "ui" / "index.html"
