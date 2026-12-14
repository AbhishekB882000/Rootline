"""Saved settings: profiles, parameter overrides and automation settings.

They live in config.json ``tools.RMS`` (``profiles``, ``settings_config``,
``automation_config``), not next to the program [A1-001]. The old JSON files there are
moved in once (``migrate_old``).
``ConfigStore(folder)`` keeps them as files in ``folder`` instead (tests)."""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path

from rootline_common import config as rl_config
from rootline_common import migrate
from rootline_common.errors import ConfigError

LOGGER = logging.getLogger("rms")
CODE = "RMS"
FILES = ("profiles.json", "settings_config.json", "automation_config.json")

DEFAULT_AUTOMATION_CONFIG = {
    # What the original tool was set to for real chargers, which report every 60 s and
    # can take minutes to boot. The status timeout is longer than the interval plus
    # tolerance, so a packet that's on time can't time out.
    "online_timeout_sec": 65,
    "ctrl_conf_timeout_sec": 30,
    "auth_timeout_sec": 180,
    "sysinfo_timeout_sec": 180,
    "settings_timeout_sec": 180,
    "status_timeout_sec": 90,
    "status_packet_count": 3,
    "status_interval_expected_sec": 60,
    "status_interval_tolerance_pct": 10,
    "test_run_count": 1,
    "pdf_default_dir": "",
    # Not in the docs' schema. No ctrl.conf isn't a failure, because a charger may not
    # answer while it downloads, and that download can take a long time on cellular.
    "fw_confirm_timeout_sec": 30,
    "fw_online_timeout_sec": 1800,
    "fw_retries": 2,
}
_POSITIVE = (
    "online_timeout_sec",
    "ctrl_conf_timeout_sec",
    "auth_timeout_sec",
    "sysinfo_timeout_sec",
    "settings_timeout_sec",
    "status_timeout_sec",
    "status_packet_count",
    "status_interval_expected_sec",
    "test_run_count",
    "fw_confirm_timeout_sec",
    "fw_online_timeout_sec",
)
_NON_NEGATIVE = ("status_interval_tolerance_pct", "fw_retries")
_PROFILE_FIELDS = (
    "rms_url",
    "rms_port",
    "mac_address",
    "serial_number",
    "ca_path",
    "cert_path",
    "key_path",
)
_OVERRIDE_TEXT = (
    "displayName",
    "description",
    "unit",
    "defaultValue",
    "dataType",
    "category",
)
_DATA_TYPES = ("", "str", "float", "int", "auto")
_PARAMETER_KEY = re.compile(r"^[A-Za-z0-9_.]{1,64}$")
MAX_PROFILE_NAME = 64


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _bad_automation_value(name: str, value) -> bool:
    if name in _POSITIVE:
        return not _is_number(value) or value <= 0
    if name in _NON_NEGATIVE:
        return not _is_number(value) or value < 0
    return not isinstance(value, str)


def _bad_override(override) -> bool:
    if not isinstance(override, dict):
        return True
    for name, value in override.items():
        if name in _OVERRIDE_TEXT:
            if not isinstance(value, str):
                return True
        elif name in ("min", "max"):
            if value is not None and not _is_number(value):
                return True
        elif name == "readOnly":
            if not isinstance(value, bool):
                return True
        else:
            return True
    return override.get("dataType", "") not in _DATA_TYPES


def migrate_old(app_dir: Path, remap: dict | None = None) -> None:
    """Move profiles.json, settings_config.json and automation_config.json from the
    program folder into config.json once (renamed *.migrated). ``remap``: certificate
    folders copied to
    certs_dir(), so saved certificate paths follow them."""
    for name in FILES:
        try:
            migrate.migrate_settings(
                CODE, Path(app_dir) / name, section=name[:-5], remap=remap
            )
        except (OSError, ConfigError) as error:
            LOGGER.error("Could not move %s into config.json: %s", name, error)


class ConfigStore:
    def __init__(self, folder: Path | None = None):
        """``folder`` None: config.json tools.RMS. A folder: JSON files there
        (tests)."""
        self._folder = Path(folder) if folder is not None else None
        self._lock = threading.Lock()

    def _read(self, name: str) -> dict:
        """Missing or damaged settings read as empty, so the tool still starts."""
        if self._folder is None:
            try:
                data = rl_config.tool_settings(CODE).get(name[:-5], {})
            except ConfigError as error:
                LOGGER.error("Could not read config.json: %s", error)
                return {}
            return data if isinstance(data, dict) else {}
        try:
            data = json.loads((self._folder / name).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            LOGGER.exception("Could not read %s", name)
            return {}
        return data if isinstance(data, dict) else {}

    def _write(self, name: str, data: dict) -> None:
        """OSError / ConfigError when it can't be saved (the route reports it)."""
        if self._folder is None:
            settings = rl_config.tool_settings(CODE)
            settings[name[:-5]] = data
            rl_config.save_tool_settings(CODE, settings)
            return
        path = self._folder / name
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(temporary, path)

    # Profiles

    def profiles(self) -> dict:
        with self._lock:
            return self._read("profiles.json")

    def save_profile(self, name: str, values: dict) -> None:
        with self._lock:
            profiles = self._read("profiles.json")
            profiles[name] = {k: values.get(k, "") for k in _PROFILE_FIELDS}
            self._write("profiles.json", profiles)

    def delete_profile(self, name: str) -> None:
        with self._lock:
            profiles = self._read("profiles.json")
            if profiles.pop(name, None) is not None:
                self._write("profiles.json", profiles)

    # Parameter overrides

    def settings_config(self) -> dict:
        with self._lock:
            saved = self._read("settings_config.json")
        return {k: v for k, v in saved.items() if not _bad_override(v)}

    def save_settings_config(self, data) -> list[str]:
        """Saves everything, or nothing and returns the keys that were invalid."""
        if not isinstance(data, dict):
            return ["(not an object)"]
        bad = [
            key
            for key, override in data.items()
            if not _PARAMETER_KEY.match(key) or _bad_override(override)
        ]
        if bad:
            return bad
        with self._lock:
            self._write("settings_config.json", data)
        return []

    # Automation settings

    def automation_config(self) -> dict:
        with self._lock:
            saved = self._read("automation_config.json")
        config = dict(DEFAULT_AUTOMATION_CONFIG)
        for name in config:
            if name in saved and not _bad_automation_value(name, saved[name]):
                config[name] = saved[name]
        return config

    def save_automation_config(self, values) -> list[str]:
        if not isinstance(values, dict):
            return ["(not an object)"]
        bad = [
            name
            for name, value in values.items()
            if name not in DEFAULT_AUTOMATION_CONFIG
            or _bad_automation_value(name, value)
        ]
        if bad:
            return bad
        config = self.automation_config()
        config.update(values)
        with self._lock:
            self._write("automation_config.json", config)
        return []
