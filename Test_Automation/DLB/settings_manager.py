"""JSON-backed settings with defaults. See MD_Files/SETTINGS.md."""
from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
DEFAULT_LOG_FOLDER = APP_DIR / "Logs"

DEFAULTS = {
    "mode": "monitoring",
    "port": "COM1",
    "baud": 115200,
    "databits": 8,
    "stopbits": "1",
    "parity": "None",
    "parity_char": "?",
    "flow_control": "None",
    "log_folder": "",  # empty means the Logs folder next to this file
    "log_filename": "dlb_log",
    "log_format": "TXT",
    "auto_connect": False,
    "auto_log": False,
    "commands": [],
    "splitter_sizes": [700, 400],
    "log_panel_visible": True,
    "cmd_panel_visible": True,
    "window_w": 1400,
    "window_h": 860,
}

MODES = ("monitoring", "send_receive")
DATABITS = (5, 6, 7, 8)
STOPBITS = ("1", "1.5", "2")
PARITIES = ("None", "Even", "Odd", "Mark", "Space")
LOG_FORMATS = ("TXT", "CSV")
BAUDS = (9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600)

_CHOICES = {
    "mode": MODES,
    "databits": DATABITS,
    "stopbits": STOPBITS,
    "parity": PARITIES,
    "log_format": LOG_FORMATS,
    "flow_control": ("None",),
}


def _valid(key: str, value) -> bool:
    if key in _CHOICES:
        return value in _CHOICES[key]
    if key == "baud":
        return isinstance(value, int) and not isinstance(value, bool) and value > 0
    if key == "log_filename":
        return isinstance(value, str) and bool(value.strip()) and not set(value) & set('\\/:*?"<>|')
    if key == "parity_char":
        return isinstance(value, str) and len(value) == 1
    return isinstance(value, type(DEFAULTS[key]))


def validate(values: dict) -> tuple:
    """(known and valid values, names of the invalid ones). Unknown keys are ignored."""
    clean, bad = {}, []
    for key, value in values.items():
        if key not in DEFAULTS:
            continue
        if _valid(key, value):
            clean[key] = value
        else:
            bad.append(key)
    return clean, bad


class SettingsManager:
    def __init__(self, path=None):
        self.path = Path(path) if path else APP_DIR / "settings.json"
        self._values = deepcopy(DEFAULTS)

    def load(self) -> "SettingsManager":
        try:
            stored = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return self  # missing or corrupted: start from the defaults
        if isinstance(stored, dict):
            self._values.update(validate(stored)[0])
        return self

    def save(self) -> None:
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(self._values, indent=2), encoding="utf-8")
        os.replace(temp, self.path)

    def get(self, key, fallback=None):
        return deepcopy(self._values.get(key, fallback))

    def set(self, key, value) -> None:
        self._values[key] = value

    def update(self, values: dict) -> None:
        self._values.update(values)

    def all(self) -> dict:
        return deepcopy(self._values)

    def log_folder(self) -> Path:
        """The saved folder if it can be used here, otherwise Logs next to this file."""
        saved = self._values.get("log_folder")
        if saved:
            try:
                Path(saved).mkdir(parents=True, exist_ok=True)
                return Path(saved)
            except OSError:
                pass
        DEFAULT_LOG_FOLDER.mkdir(parents=True, exist_ok=True)
        return DEFAULT_LOG_FOLDER
