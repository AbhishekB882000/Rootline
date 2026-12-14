"""OS helpers, so tools don't call Windows-only APIs directly [B1-002]."""
from __future__ import annotations

import getpass
import os
import subprocess
import sys
from pathlib import Path


def is_windows() -> bool:
    return sys.platform == "win32"


def require_windows(tool_name: str) -> None:
    """Exit with a clear message (not a traceback) on an OS the tool doesn't support."""
    if not is_windows():
        sys.stderr.write(f"{tool_name} runs on Windows 10/11 only. This PC runs {sys.platform}.\n")
        raise SystemExit(5)


def windows_user() -> str:
    """'DOMAIN\\user' on Windows (what the agent's roles.json lists), else the login name."""
    user = os.environ.get("USERNAME") or getpass.getuser()
    domain = os.environ.get("USERDOMAIN")
    return f"{domain}\\{user}" if is_windows() and domain else user


def pid_alive(pid: object) -> bool:
    """True if a process with this id is running (or exists but can't be queried). Used to tell a
    session left 'running' by a crashed process from one another window still has open. A reused
    pid reads as alive: the safe side (the session is left alone)."""
    try:
        pid = int(pid)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if is_windows():
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5                  # access denied: it exists
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == 259                             # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def open_folder(path: os.PathLike[str] | str) -> None:
    """Open a folder (or file) in the OS file browser / default app."""
    p = str(Path(path))
    if is_windows():
        os.startfile(p)  # noqa: S606 - the one allowed place (repo rules)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", p])  # noqa: S603,S607
    else:
        subprocess.Popen(["xdg-open", p])  # noqa: S603,S607
