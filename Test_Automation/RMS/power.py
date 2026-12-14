"""Keeps the PC awake during a session, including with the lid closed (Windows only).

Layer 1 asks Windows not to sleep. Layer 2 changes the power plan, so what it replaced
is written to disk first and put back on the next start if the tool dies mid-session.
"""

from __future__ import annotations

import ctypes
import json
import logging
import re
import subprocess
import sys
import threading
from pathlib import Path

LOGGER = logging.getLogger("rms")

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_AWAYMODE_REQUIRED = 0x00000040
_REFRESH_SEC = 30
_SETTINGS = {
    "standby": ("SUB_SLEEP", "STANDBYIDLE"),
    "lid": ("SUB_BUTTONS", "LIDACTION"),
}
_HEX = re.compile(r":\s*0x([0-9a-fA-F]+)\s*$", re.M)


def _no_window() -> dict:
    return (
        {"creationflags": subprocess.CREATE_NO_WINDOW}
        if sys.platform == "win32"
        else {}
    )


def _powercfg(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["powercfg", *args], capture_output=True, text=True, timeout=15, **_no_window()
    )


def _set_execution_state(flags: int) -> None:
    ctypes.windll.kernel32.SetThreadExecutionState(flags)


class SleepGuard:
    def __init__(self, state_file: Path, powercfg=_powercfg, set_state=None):
        self._state_file = Path(state_file)
        self._powercfg = powercfg
        self._set_state = set_state or _set_execution_state
        self._enabled = sys.platform == "win32"
        self._lock = threading.Lock()
        self._stop: threading.Event | None = None

    def _hold_awake(self, stop: threading.Event) -> None:
        # The request belongs to the calling thread and ends with it, so a web request
        # thread can't make it. This thread lives as long as the session.
        flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED
        try:
            while not stop.is_set():
                self._set_state(flags)
                stop.wait(_REFRESH_SEC)
            self._set_state(ES_CONTINUOUS)
        except Exception:
            LOGGER.exception("Could not hold the PC awake")

    def _read_plan(self) -> dict:
        """Current AC and DC values. Values that can't be read are left out, so they are
        never changed. The text around them is translated on non-English Windows."""
        saved = {}
        for name, (group, setting) in _SETTINGS.items():
            # /query alone prints nothing for a setting Windows hides, and the lid close
            # action is hidden on some laptops. /qh includes hidden ones.
            for command in ("/qh", "/query"):
                result = self._powercfg(command, "SCHEME_CURRENT", group, setting)
                values = _HEX.findall(result.stdout or "")
                if result.returncode == 0 and len(values) >= 2:
                    saved[name] = {"ac": int(values[-2], 16), "dc": int(values[-1], 16)}
                    break
            else:
                LOGGER.warning("Could not read power setting %s", setting)
        return saved

    def _write_plan(self, values: dict) -> None:
        for name, value in values.items():
            group, setting = _SETTINGS[name]
            for mode, flag in (("ac", "/setacvalueindex"), ("dc", "/setdcvalueindex")):
                self._powercfg(flag, "SCHEME_CURRENT", group, setting, str(value[mode]))
        self._powercfg("/setactive", "SCHEME_CURRENT")

    def activate(self) -> None:
        if not self._enabled:
            return
        with self._lock:
            if self._stop is not None:
                return
            self._stop = threading.Event()
            threading.Thread(
                target=self._hold_awake, args=(self._stop,), daemon=True, name="awake"
            ).start()
            try:
                saved = self._read_plan()
                if saved and not self._state_file.exists():
                    self._state_file.write_text(json.dumps(saved), encoding="utf-8")
                    self._write_plan(
                        {name: {"ac": 0, "dc": 0} for name in saved},
                    )
            except (OSError, subprocess.SubprocessError):
                LOGGER.exception("Could not change the power plan")

    def restore(self) -> bool:
        """Put the saved power plan back. True when one was put back."""
        if not self._enabled:
            return False
        with self._lock:
            if self._stop is not None:
                self._stop.set()
                self._stop = None
            return self._restore_plan()

    def _restore_plan(self) -> bool:
        try:
            saved = json.loads(self._state_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return False
        except (OSError, ValueError):
            LOGGER.exception("Could not read the saved power plan")
            return False
        try:
            self._write_plan(saved)
            self._state_file.unlink()
        except (OSError, KeyError, TypeError, subprocess.SubprocessError):
            LOGGER.exception("Could not restore the power plan")
            return False
        return True
