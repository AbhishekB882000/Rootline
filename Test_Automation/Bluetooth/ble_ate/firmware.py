"""Firmware image loading for the BLE software update (pure, no Qt).

The image is read fully into memory and fingerprinted (size, CRC32, SHA-256)
so the operator can confirm the right file before anything is sent. How the
bytes are framed and sent to the charger is defined separately.
"""
from __future__ import annotations

import hashlib
import zlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import config


class FirmwareError(Exception):
    """The selected file cannot be used as a firmware image."""


@dataclass(frozen=True)
class FirmwareImage:
    path: Path
    data: bytes
    modified: datetime
    crc32: int
    sha256: str

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def size(self) -> int:
        return len(self.data)

    @property
    def kind(self) -> str:
        """Label for the file type, from its extension."""
        return config.FIRMWARE_TYPES.get(self.path.suffix.lower(), "Unknown type")


def load_image(path: str | Path) -> FirmwareImage:
    """Read and fingerprint ``path``; raises FirmwareError if it's unusable."""
    path = Path(path)
    try:
        stat = path.stat()
        if not path.is_file():
            raise FirmwareError(f"{path.name} is not a file.")
        if stat.st_size > config.FIRMWARE_MAX_BYTES:
            raise FirmwareError(
                f"{path.name} is {format_size(stat.st_size)}; the limit is "
                f"{format_size(config.FIRMWARE_MAX_BYTES)}.")
        data = path.read_bytes()
    except FirmwareError:
        raise
    except OSError as exc:
        raise FirmwareError(f"Could not read {path.name}: {exc.strerror or exc}") from exc
    if not data:
        raise FirmwareError(f"{path.name} is empty.")
    return FirmwareImage(
        path=path.resolve(),
        data=data,
        modified=datetime.fromtimestamp(stat.st_mtime),
        crc32=zlib.crc32(data) & 0xFFFFFFFF,
        sha256=hashlib.sha256(data).hexdigest(),
    )


def format_size(size: int) -> str:
    """'812 bytes', '245.3 KB (251,184 bytes)', '1.20 MB (1,258,291 bytes)'."""
    if size < 1024:
        return f"{size} bytes"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB ({size:,} bytes)"
    return f"{size / (1024 * 1024):.2f} MB ({size:,} bytes)"
