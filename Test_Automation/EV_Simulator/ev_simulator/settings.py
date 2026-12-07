"""The connection settings of this PC: last COM port, slave ID and baud rate. A broken file falls back quietly."""
from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

LOGGER = logging.getLogger(__name__)


@dataclass
class Settings:
    port: str = ""
    slave_id: int = 0x70           # main.py's defaults
    baudrate: int = 9600


def load(path: Path) -> Settings:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        s = Settings(str(data.get("port", "")), int(data.get("slave_id", 0x70)), int(data.get("baudrate", 9600)))
        return s if 1 <= s.slave_id <= 247 and s.baudrate > 0 else Settings(port=s.port)
    except FileNotFoundError:
        return Settings()
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        LOGGER.warning("Ignoring %s: %s", path.name, exc)
        return Settings()


def save(settings: Settings, path: Path) -> None:
    try:
        fd, tmp = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=path.parent)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(asdict(settings), f, indent=2)
        os.replace(tmp, path)
    except OSError as exc:
        LOGGER.warning("Could not save %s: %s", path.name, exc)
