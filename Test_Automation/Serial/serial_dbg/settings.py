"""Remember the last port settings and theme between runs: %APPDATA%\\Rootline\\config.json, tools.SERIAL.

An old data/serial_settings.json next to the program is moved there on the first start [A1-001].
Logs are not chosen here any more: they go to the Rootline data folder.
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, fields

from rootline_common import config as rl_config
from rootline_common import migrate
from rootline_common.errors import ConfigError

from . import config

logger = logging.getLogger(__name__)


@dataclass
class SavedSettings:
    port: str = ""
    baud: int = config.DEFAULT_BAUD
    data_bits: int = config.DEFAULT_DATA_BITS
    parity: str = config.DEFAULT_PARITY
    stop_bits: str = config.DEFAULT_STOP_BITS
    theme: str = "dark"  # "dark" or "light"


def load() -> SavedSettings:
    try:
        data = migrate.migrate_settings(config.CODE, config.OLD_SETTINGS_FILE)
    except (OSError, ConfigError) as exc:
        logger.warning("Settings not loaded, defaults used: %s", exc)
        return SavedSettings()
    known = {f.name for f in fields(SavedSettings)}
    defaults = SavedSettings()
    values = {k: v for k, v in data.items() if k in known and type(v) is type(getattr(defaults, k))}
    return SavedSettings(**values)


def save(settings: SavedSettings) -> None:
    try:
        rl_config.save_tool_settings(config.CODE, asdict(settings))
    except (OSError, ConfigError) as exc:
        logger.warning("Could not save the settings: %s", exc)
