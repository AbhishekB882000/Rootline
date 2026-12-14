"""Small helpers shared by every layer."""
from __future__ import annotations

import json
import math
import os
import re
import tempfile
from pathlib import Path
from typing import Any

_INT = re.compile(r"^[+-]?\d+$")
_FLOAT = re.compile(r"^[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?$")


def atomic_write_text(path: Path, text: str) -> None:
    """Write via a temp file + os.replace, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        for _ in range(5):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:      # Windows: a reader has the file open for a moment
                import time
                time.sleep(0.05)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass  # reviewed: removing the temporary file after a failed write: that error is raised


def atomic_write_json(path: Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, indent=2, default=json_default, ensure_ascii=False))


def json_default(value: Any) -> Any:
    if isinstance(value, (set, tuple)):
        return list(value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, bytes):
        return value.hex(" ").upper()
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return str(value)


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))     # tolerate a BOM (Notepad, PowerShell)
    except (OSError, ValueError):
        return default


def coerce(text: Any) -> Any:
    """A captured string -> int / float when it is plainly a number; versions like 35.39.4.9
    and hex like 0x00000000 stay strings."""
    if not isinstance(text, str):
        return text
    s = text.strip()
    if _INT.match(s):
        try:
            return int(s)
        except ValueError:
            return s
    if _FLOAT.match(s):
        try:
            return float(s)
        except ValueError:
            return s
    return s


def as_number(value: Any) -> float:
    """A value used in arithmetic or a numeric judge. Raises TypeError if it isn't one."""
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        v = coerce(value)
        if isinstance(v, (int, float)):
            return float(v)
    raise TypeError(f"{value!r} is not a number")


def fmt(value: Any, digits: int = 4) -> str:
    """Compact text for reports."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if not math.isfinite(value):
            return str(value)
        return f"{value:.{digits}g}"
    if isinstance(value, dict):
        items = list(value.items())
        text = ", ".join(f"{k}: {fmt(v, digits)}" for k, v in items[:8])
        return "{" + text + (", ..." if len(items) > 8 else "") + "}"
    if isinstance(value, (list, tuple)):
        text = ", ".join(fmt(v, digits) for v in list(value)[:8])
        return "[" + text + (", ..." if len(value) > 8 else "") + "]"
    return str(value)


def safe_name(text: str) -> str:
    """A string usable as a folder name."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(text)).strip("._")
    return cleaned or "unnamed"
