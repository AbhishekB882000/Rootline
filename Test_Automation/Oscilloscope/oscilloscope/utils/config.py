"""Configuration: shipped ``config/defaults.json`` plus the user's overrides in
``%APPDATA%\\Rootline\\SCOPE\\oscilloscope_settings.json`` (``paths.settings_file()``; written
atomically; **Restore defaults** deletes it).

JSON, read-only shipped files, user values outside the program folder.
A missing or damaged user file falls back to the defaults and the problem is logged, never hidden.
"""
from __future__ import annotations

import copy
import json
import logging
import os
from pathlib import Path
from typing import Any

from oscilloscope import paths

LOGGER = logging.getLogger(__name__)


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def load_config(defaults_file: Path = paths.DEFAULTS_FILE, user_file: Path | None = None) -> dict[str, Any]:
    """Defaults merged with the user's overrides. The defaults file must be valid."""
    user_file = user_file or paths.settings_file()
    defaults = json.loads(defaults_file.read_text(encoding="utf-8"))
    if not user_file.exists():
        return defaults
    try:
        overrides = json.loads(user_file.read_text(encoding="utf-8"))
        if not isinstance(overrides, dict):
            raise ValueError("top level must be an object")
    except (OSError, ValueError) as exc:
        LOGGER.warning("Ignoring unreadable settings file %s: %s", user_file, exc)
        return defaults
    return _deep_merge(defaults, overrides)


def save_user_overrides(overrides: dict[str, Any], user_file: Path | None = None) -> None:
    """Write the user's overrides atomically (temp file + replace)."""
    user_file = user_file or paths.settings_file()
    user_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = user_file.with_name(user_file.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(overrides, f, indent=2, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, user_file)


def restore_defaults(user_file: Path | None = None) -> None:
    user_file = user_file or paths.settings_file()
    user_file.unlink(missing_ok=True)
