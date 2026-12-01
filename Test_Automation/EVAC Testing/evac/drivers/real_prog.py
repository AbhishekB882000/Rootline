"""STM32CubeProgrammer CLI over ST-Link V2 (SWD). Each operation's exit code and output are kept;
``verify()`` passes only when the CLI says the download was verified."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .. import paths
from ..core.errors import InstrumentUnavailable
from .base import Driver, register

log = logging.getLogger(__name__)

CANDIDATES = ["STM32_Programmer_CLI", "STM32_Programmer_CLI.exe"]


def find_cli(configured: str = "") -> str | None:
    if configured:
        p = paths.resolve(configured)
        if p is not None and p.exists():
            return str(p)
    for name in CANDIDATES:
        found = shutil.which(name)
        if found:
            return found
    for base in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")):
        if base:
            p = Path(base) / "STMicroelectronics" / "STM32Cube" / "STM32CubeProgrammer" / "bin" / "STM32_Programmer_CLI.exe"
            if p.exists():
                return str(p)
    return None


@register("prog", "stm32cubeprog_cli")
class Stm32Prog(Driver):
    def __init__(self, run: Any, settings: dict[str, Any]) -> None:
        super().__init__(run, settings)
        self.cli: str | None = None
        self.exit_code: int | None = None
        self.verified = False
        self.output = ""
        self._last_file: str | None = None
        self._last_addr: str | None = None

    def open(self) -> None:
        self.cli = find_cli(str(self.settings.get("cli_path") or ""))
        if not self.cli:
            raise InstrumentUnavailable("STM32_Programmer_CLI not found (install STM32CubeProgrammer or set its path)")

    def _run(self, *args: str, timeout: float = 300) -> int:
        conn = ["-c", f"port={self.settings.get('port') or 'SWD'}"]
        extra = str(self.settings.get("extra_args") or "").split()
        cmd = [str(self.cli), *conn, *extra, *args]
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **flags)
        except subprocess.TimeoutExpired:
            self.exit_code = -1
            self.output = "timeout"
            return self.exit_code
        except OSError as exc:
            raise InstrumentUnavailable(f"cannot start the programmer: {exc}") from None
        self.exit_code = proc.returncode
        self.output = (proc.stdout or "") + (proc.stderr or "")
        self.publish("log", {"test": "prog", "text": self.output[-2000:]})
        return self.exit_code

    def erase(self) -> int:
        self.verified = False
        return self._run("-e", "all")

    def write(self, path: str, addr: str) -> int:
        p = paths.resolve(path)
        if p is None or not p.exists():
            self.exit_code = 1
            self.output = f"file not found: {path}"
            return 1
        self._last_file, self._last_addr = str(p), str(addr)
        code = self._run("-w", str(p), str(addr), "-v")
        self.verified = code == 0 and "verified successfully" in self.output.lower()
        return code

    def verify(self) -> int:
        if not self._last_file:
            self.verified = False
            self.exit_code = 1
            return 1
        code = self._run("-v", self._last_file, str(self._last_addr))
        self.verified = self.verified or (code == 0 and "verified successfully" in self.output.lower())
        return code

    def reset(self) -> int:
        return self._run("-rst")
