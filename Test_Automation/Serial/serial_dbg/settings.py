"""Remember the last port settings and capture folder between runs (data/serial_settings.json)."""
from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from . import config

logger = logging.getLogger(__name__)


@dataclass
class SavedSettings:
    port: str = ""
    baud: int = config.DEFAULT_BAUD
    data_bits: int = config.DEFAULT_DATA_BITS
    parity: str = config.DEFAULT_PARITY
    stop_bits: str = config.DEFAULT_STOP_BITS
    capture_dir: str = str(config.CAPTURE_DIR)
    theme: str = "dark"  # "dark" or "light"


def load(path: Path = config.SETTINGS_FILE) -> SavedSettings:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return SavedSettings()
    except (OSError, ValueError) as exc:
        logger.warning("Ignoring %s: %s", path, exc)
        return SavedSettings()
    known = {f.name for f in fields(SavedSettings)}
    defaults = SavedSettings()
    values = {k: v for k, v in data.items() if k in known and type(v) is type(getattr(defaults, k))}
    return SavedSettings(**values)


def save(settings: SavedSettings, path: Path = config.SETTINGS_FILE) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(settings), indent=2), encoding="utf-8")
    except OSError as exc:
        logger.warning("Could not save %s: %s", path, exc)
