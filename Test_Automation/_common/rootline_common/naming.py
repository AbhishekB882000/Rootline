"""File and folder names for test data [A3-001..A3-006].

``TOOL_DEVICE_YYYY-MM-DD_HH-MM-SS_UTC+HHMM``: the session START time, Windows-safe (no ':'),
sortable, with the UTC offset. ``unique`` never overwrites: it reserves name, name_2, name_3..."""
from __future__ import annotations

import datetime as _dt
import os
import re
from pathlib import Path

from .timeutil import utc_offset_tag

_UNSAFE = re.compile(r"[^A-Za-z0-9-]+")
_DASHES = re.compile(r"-{2,}")


def safe_part(s: object, maxlen: int = 40) -> str:
    """Only [A-Za-z0-9-]; runs of anything else become one '-'. '' if nothing is left."""
    text = _DASHES.sub("-", _UNSAFE.sub("-", str(s if s is not None else ""))).strip("-")
    return text[:maxlen].strip("-")


def session_stem(tool_code: str, device: object, start: _dt.datetime) -> str:
    if start.tzinfo is None:
        start = start.astimezone()
    tool = safe_part(tool_code, 20) or "TOOL"
    dev = safe_part(device) or "NA"
    return f"{tool}_{dev}_{start:%Y-%m-%d_%H-%M-%S}_{utc_offset_tag(start)}"


def unique(path: os.PathLike[str] | str, *, directory: bool = False) -> Path:
    """Reserve and return the first free path among p, p_2, p_3, ...

    A file is created empty with mode "x"; a directory with mkdir(exist_ok=False). The caller
    then opens the file in "a"/"r+" or writes into the directory: it never overwrites anything."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    stem, suffix = (p.name, "") if directory else (p.stem, p.suffix)
    n = 1
    while True:
        candidate = p if n == 1 else p.with_name(f"{stem}_{n}{suffix}")
        try:
            if directory:
                candidate.mkdir(exist_ok=False)
            else:
                with open(candidate, "x", encoding="utf-8"):
                    pass
            return candidate
        except FileExistsError:
            n += 1
