"""The connection settings of this PC: last COM port, slave ID and baud rate, in %APPDATA%\\Rootline\\config.json
(tools.EVSIM). An old ev_simulator_settings.json next to the program is moved there once [A1-001].
Invalid values fall back to the defaults, with a warning in the log."""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass

from rootline_common import config as rl_config
from rootline_common import migrate
from rootline_common.errors import ConfigError

from . import paths

LOGGER = logging.getLogger(__name__)


@dataclass
class Settings:
    port: str = ""
    slave_id: int = 0x70           # main.py's defaults
    baudrate: int = 9600


def load() -> Settings:
    try:
        data = migrate.migrate_settings(paths.CODE, paths.OLD_SETTINGS_FILE)
        s = Settings(str(data.get("port", "")), int(data.get("slave_id", 0x70)), int(data.get("baudrate", 9600)))
    except (OSError, ConfigError, ValueError, TypeError) as exc:
        LOGGER.warning("Ignoring the saved settings: %s", exc)
        return Settings()
    if 1 <= s.slave_id <= 247 and s.baudrate > 0:
        return s
    LOGGER.warning("Ignoring the saved slave ID %s / baud rate %s: out of range", s.slave_id, s.baudrate)
    return Settings(port=s.port)


def save(settings: Settings) -> None:
    try:
        rl_config.save_tool_settings(paths.CODE, asdict(settings))
    except (OSError, ConfigError) as exc:
        LOGGER.warning("Could not save the settings: %s", exc)
