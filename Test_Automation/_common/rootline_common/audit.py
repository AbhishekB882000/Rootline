"""audit.log: one JSON line per security-relevant event, shared with the agent (P3 §3.5).

{dataRoot}\\audit.log when the data root is set and reachable, otherwise
%LOCALAPPDATA%\\Rootline\\Logs\\audit.log."""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any

from . import paths, timeutil
from .errors import DataRootNotSet
from .platform import windows_user

log = logging.getLogger("rootline.audit")
_lock = threading.Lock()


def audit_path() -> Path:
    try:
        root = paths.data_root()
        if root.is_dir():
            return root / "audit.log"
    except DataRootNotSet:
        pass  # reviewed: no data root yet, the user log folder is the documented location
    d = paths.user_log_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d / "audit.log"


def append(action: str, **detail: Any) -> None:
    entry = {"ts": timeutil.iso(timeutil.now()), "windowsUser": windows_user(), "origin": "tool",
             "action": action, **detail}
    line = json.dumps(entry, ensure_ascii=False, default=str) + "\n"
    try:
        with _lock, open(audit_path(), "a", encoding="utf-8") as f:
            f.write(line)
    except OSError as exc:
        # The audit trail must not stop a test, but the failure is visible in the app log.
        log.error("could not write the audit log (%s): %s", action, exc)
