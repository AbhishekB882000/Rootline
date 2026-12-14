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


def open_folder(path: os.PathLike[str] | str) -> None:
    """Open a folder (or file) in the OS file browser / default app."""
    p = str(Path(path))
    if is_windows():
        os.startfile(p)  # noqa: S606 - the one allowed place (repo rules)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", p])  # noqa: S603,S607
    else:
        subprocess.Popen(["xdg-open", p])  # noqa: S603,S607
