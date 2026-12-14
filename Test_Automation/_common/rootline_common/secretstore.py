"""%APPDATA%\\Rootline\\secrets.json: passwords the tools need, kept out of config.json [B5-003].

One flat JSON object, ``{name: value}``. The file is written atomically and, on Windows, its
access list is cut down to the current user (``icacls /inheritance:r /grant:r <user>:F``).
Values are never logged; callers must not put them in session files either."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from pathlib import Path

from . import paths
from .errors import ConfigError

log = logging.getLogger("rootline.secrets")


def secrets_path() -> Path:
    return paths.user_config_dir() / "secrets.json"


def _read() -> dict[str, str]:
    p = secrets_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise ConfigError("(secrets.json)", f"{p} can't be read ({exc.__class__.__name__})",
                          "Delete the file and enter the password again in the tool's settings.") from exc
    if not isinstance(data, dict):
        raise ConfigError("(secrets.json)", f"{p} is not a JSON object",
                          "Delete the file and enter the password again in the tool's settings.")
    return {str(k): v for k, v in data.items() if isinstance(v, str)}


def get(name: str) -> str | None:
    return _read().get(name)


def has(name: str) -> bool:
    return bool(get(name))


def put(name: str, value: str | None) -> None:
    """Set (or, with None / empty, remove) one secret."""
    data = _read()
    if value:
        data[name] = value
    else:
        data.pop(name, None)
    p = secrets_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    restrict(tmp)
    os.replace(tmp, p)
    log.info("secret %s %s", name, "saved" if value else "removed")


def restrict(path: Path) -> bool:
    """Only the current Windows user can read the file. False (logged) if icacls failed."""
    if sys.platform != "win32":
        os.chmod(path, 0o600)
        return True
    user = os.environ.get("USERNAME") or ""
    domain = os.environ.get("USERDOMAIN") or ""
    who = f"{domain}\\{user}" if domain and user else user
    if not who:
        log.warning("secrets.json access not restricted: USERNAME is not set")
        return False
    result = subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{who}:F"],
                            capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode != 0:
        log.warning("secrets.json access not restricted (icacls exit %s): %s", result.returncode,
                    (result.stdout or result.stderr).strip()[:200])
        return False
    return True
