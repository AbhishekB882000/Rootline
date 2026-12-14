"""JSON-backed settings with defaults. See MD_Files/SETTINGS.md."""
from __future__ import annotations

import json
import logging
import os
from copy import deepcopy
from pathlib import Path
from typing import Optional

from rootline_common import config as rl_config
from rootline_common import migrate
from rootline_common.errors import ConfigError

CODE = "DLB"                                   # {dataRoot}\\DLB\\<YYYY-MM>\\<session>\\
APP_DIR = Path(__file__).resolve().parent
OLD_SETTINGS_FILE = APP_DIR / "settings.json"  # before Rootline 1.0; moved to config.json once
log = logging.getLogger(__name__)

DEFAULTS = {
    "mode": "monitoring",
    "port": "COM1",
    "baud": 115200,
    "databits": 8,
    "stopbits": "1",
    "parity": "None",
    "parity_char": "?",
    "flow_control": "None",
    "watch_folder": "",  # Read log folder: where Docklight writes its .txt logs (read only)
    "log_filename": "",  # optional label added to the session's log file name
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
        return isinstance(value, str) and not set(value) & set('\\/:*?"<>|')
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


def _upgrade(stored: dict) -> dict:
    """Settings from before Rootline 1.0: the old log folder was also the folder Read log folder
    watched, so it becomes the watch folder (an install-folder path was already dropped by the
    migration); the old default file name is no longer added to every file."""
    values = dict(stored)
    old_folder = values.pop("log_folder", None)
    if old_folder and not values.get("watch_folder"):
        values["watch_folder"] = old_folder
    if values.get("log_filename") == "dlb_log":
        values["log_filename"] = ""
    return values


class SettingsManager:
    def __init__(self, path=None):
        """``path`` None: config.json tools.DLB (an old settings.json is moved there once).
        A path: that JSON file (tests)."""
        self.path = Path(path) if path else None
        self._values = deepcopy(DEFAULTS)

    def load(self) -> "SettingsManager":
        if self.path is None:
            try:
                stored = migrate.migrate_settings(CODE, OLD_SETTINGS_FILE, keys=set(DEFAULTS) | {"log_folder"})
            except (OSError, ConfigError) as exc:
                log.warning("Settings not loaded, defaults used: %s", exc)
                return self
        else:
            try:
                stored = json.loads(self.path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                return self
            except (OSError, ValueError) as exc:
                log.warning("Ignoring %s (defaults used): %s", self.path, exc)
                return self
        if isinstance(stored, dict):
            self._values.update(validate(_upgrade(stored))[0])
        return self

    def save(self) -> bool:
        """Preferences only: a failure is logged and never stops the monitor."""
        try:
            if self.path is None:
                rl_config.save_tool_settings(CODE, self._values)
            else:
                temp = self.path.with_suffix(".tmp")
                temp.write_text(json.dumps(self._values, indent=2), encoding="utf-8")
                os.replace(temp, self.path)
            return True
        except (OSError, ConfigError) as exc:
            log.warning("Settings not saved: %s", exc)
            return False

    def get(self, key, fallback=None):
        return deepcopy(self._values.get(key, fallback))

    def set(self, key, value) -> None:
        self._values[key] = value

    def update(self, values: dict) -> None:
        self._values.update(values)

    def all(self) -> dict:
        return deepcopy(self._values)

    def watch_folder(self) -> Optional[Path]:
        """The folder Read log folder replays (Docklight's .txt logs), or None if none is set.
        Only read, never written; this app's own logs go into its session folders."""
        saved = self._values.get("watch_folder")
        return Path(saved) if saved else None
