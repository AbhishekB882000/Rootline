"""Where the CSMS keeps things [A1-001, A3-002].

- Settings (the screen's and the OCA tests'): config.json, ``tools.OCPP``; the OCA
  settings under its ``oca`` key.
- Message and network logs: one Rootline session per charger connection, in
  ``{dataRoot}\\OCPP\\<YYYY-MM>\\<session>\\`` (see ``state.Store``).
- OCA verdicts per charge point, read back at the next start:
  ``%APPDATA%\\Rootline\\OCPP\\oca``.
- CSMS errors: the app log, ``%LOCALAPPDATA%\\Rootline\\Logs\\OCPP.log``.

Nothing is written in the program folder. Before Rootline 2 the CSMS kept
``csms_data\\`` and ``logs\\`` there: ``move_out_of_install_folder`` moves the settings
and verdicts once, and leaves the old logs where they are (the user's evidence).
"""

from __future__ import annotations

import logging
import shutil
import threading
from pathlib import Path

from rootline_common import config, migrate, naming
from rootline_common import paths as rl_paths

CODE = "OCPP"
ROOT = Path(__file__).resolve().parents[1]
OLD_DATA_DIR = ROOT / "csms_data"
OLD_LOG_DIR = ROOT / "logs"
OCA_SECTION = "oca"

LOGGER = logging.getLogger("csms")
# The CSMS screen and the OCA tests both change tools.OCPP, from different threads.
_config_lock = threading.Lock()


def state_dir() -> Path:
    """The CSMS's own state (OCA verdicts), not test data."""
    return rl_paths.user_config_dir() / CODE


def load_settings(section: str | None = None) -> dict:
    """``tools.OCPP`` (or its ``section``). Unreadable config.json gives {} (logged)."""
    try:
        settings = config.tool_settings(CODE)
    except Exception:  # damaged config.json: the defaults, and the reason in the log
        LOGGER.exception("Could not read the CSMS settings from config.json")
        return {}
    found = settings.get(section, {}) if section else settings
    return found if isinstance(found, dict) else {}


def save_settings(values, section: str | None = None) -> bool:
    """Merge ``values`` into ``tools.OCPP`` (``section``: replace that key). False when
    they could not be saved (logged)."""
    with _config_lock:
        try:
            current = config.tool_settings(CODE)
            if section:
                current[section] = values
            else:
                current.update(values)
            config.save_tool_settings(CODE, current)
        except Exception:  # the caller shows "not saved"; the reason is in the log
            LOGGER.exception("Could not save the CSMS settings to config.json")
            return False
    return True


def move_out_of_install_folder(setting_keys) -> None:
    """Once: ``csms_data\\settings.json`` and ``oca.json`` into config.json, and the
    ``csms_data\\oca\\`` verdicts into ``state_dir()``. Old files are renamed
    ``*.migrated``, never deleted."""
    migrate.migrate_settings(CODE, OLD_DATA_DIR / "settings.json", keys=setting_keys)
    migrate.migrate_settings(CODE, OLD_DATA_DIR / "oca.json", section=OCA_SECTION)
    old = OLD_DATA_DIR / "oca"
    if not old.is_dir():
        return
    target = state_dir() / "oca"
    try:
        target.mkdir(parents=True, exist_ok=True)
        for path in old.glob("*.json"):
            if not (target / path.name).exists():
                shutil.copy2(path, target / path.name)
        renamed = naming.unique(old.with_name("oca.migrated"), directory=True)
        renamed.rmdir()  # unique() reserves the name; the old folder takes it
        old.rename(renamed)
    except OSError:
        LOGGER.exception("Could not move the OCA results from %s to %s", old, target)
        return
    LOGGER.info(
        "OCA results moved from %s to %s (old folder renamed %s)",
        old,
        target,
        renamed.name,
    )
