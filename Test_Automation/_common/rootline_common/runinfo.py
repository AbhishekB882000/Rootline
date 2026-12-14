"""Running tools register here so the agent can show Running / Open and stop them (D5, P3):
{dataRoot}\\run\\<TOOL>.json, or %APPDATA%\\Rootline\\run\\<TOOL>.json when no data root is set."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from . import paths, timeutil

log = logging.getLogger("rootline.runinfo")


def _file(tool_code: str) -> Path:
    return paths.run_dir() / f"{tool_code}.json"


def register(tool_code: str, *, url: str | None = None, shutdown_url: str | None = None) -> Path:
    p = _file(tool_code)
    data = {"tool": tool_code, "pid": os.getpid(), "url": url, "shutdownUrl": shutdown_url,
            "started": timeutil.iso(timeutil.now())}
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    return p


def unregister(tool_code: str) -> None:
    p = _file(tool_code)
    try:
        if json.loads(p.read_text(encoding="utf-8")).get("pid") == os.getpid():
            p.unlink()
    except FileNotFoundError:
        pass  # reviewed: already gone
    except (OSError, ValueError) as exc:
        log.warning("could not remove %s: %s", p, exc)


def read(tool_code: str) -> dict | None:
    try:
        return json.loads(_file(tool_code).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
