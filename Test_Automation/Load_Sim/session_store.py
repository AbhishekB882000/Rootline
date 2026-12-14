"""The session file: what was running, with which settings, and how far it got, so a run survives a
crash, a power cut or a Windows restart.

    load_sim_session.json       the last checkpoint, in %APPDATA%\\Rootline\\LOAD-SIM\\ (per PC, never
    load_sim_session.json.bak   in the program folder [A1-001]); the one before it

Each write goes to a temporary file, is flushed to the disk, then renamed over the old one, and
carries a checksum: a power cut mid-write leaves the previous checkpoint readable.

Status
  running / interrupted   resume by itself when the app starts
  next                    a finished session with "repeat until stopped": start the next one
  latched                 a critical fault: the operator must acknowledge it first
  stopped                 stopped by the operator: can be resumed by hand
  finished                nothing to do

    py session_store.py --pending     exit code 0 if a run was cut off (Load_Sim.bat restarts the
                                      app after a crash only then)
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any, Dict, Optional
import zlib

VERSION = 1
CODE = "LOAD-SIM"
FILE_NAME = "load_sim_session.json"
AUTO = ("running", "interrupted", "next")        # these go on without the operator


def _pack(data: Dict[str, Any]) -> str:
    body = json.dumps(data, ensure_ascii=False, sort_keys=True)
    return json.dumps({"version": VERSION, "crc": zlib.crc32(body.encode("utf-8")), "data": data},
                      ensure_ascii=False, sort_keys=True)


def _unpack(text: str) -> Dict[str, Any]:
    outer = json.loads(text)
    data = outer["data"]
    body = json.dumps(data, ensure_ascii=False, sort_keys=True)
    if outer["version"] != VERSION or zlib.crc32(body.encode("utf-8")) != outer["crc"]:
        raise ValueError("version or checksum")
    return data


class SessionStore:
    def __init__(self, path: Path) -> None:
        self.path, self.backup = Path(path), Path(str(path) + ".bak")
        self.error = ""
        self._lock = threading.Lock()

    def write(self, data: Dict[str, Any]) -> bool:
        """Never raises: a full or locked disk must not stop a run (`error` says why)."""
        tmp = Path(str(self.path) + ".tmp")
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                self.error = f"The session file could not be written: {exc}"
                return False
            for attempt in range(3):                 # a virus scanner may hold the file for a moment
                try:
                    with open(tmp, "w", encoding="utf-8") as f:
                        f.write(_pack(data))
                        f.flush()
                        os.fsync(f.fileno())
                    if self.path.exists():
                        os.replace(self.path, self.backup)
                    os.replace(tmp, self.path)
                    self.error = ""
                    return True
                except (OSError, TypeError, ValueError) as exc:
                    self.error = f"The session file could not be written: {exc}"
                    time.sleep(0.05 * (attempt + 1))
        return False

    def read(self) -> Optional[Dict[str, Any]]:
        """The newest readable checkpoint, or None."""
        for path in (self.path, self.backup):
            try:
                return _unpack(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return None


def default_path() -> Path:
    from rootline_common import paths
    return paths.user_config_dir() / CODE / FILE_NAME


if __name__ == "__main__":
    saved = SessionStore(default_path()).read()
    sys.exit(0 if saved and saved.get("status") in AUTO else 1)
