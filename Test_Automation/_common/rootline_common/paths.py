"""Where things live [A1-001, A1-003, A4-001].

* install_dir()      the Rootline folder (code; read-only as far as tools are concerned)
* user_config_dir()  %APPDATA%\\Rootline: config.json, roles.json, agent.json, certs\\
* user_log_dir()     %LOCALAPPDATA%\\Rootline\\Logs: application logs (not test data)
* data_root()        the folder the user chose for ALL test data
                     layout: {root}\\{TOOL}\\{YYYY-MM}\\{session stem}\\  (decision D5)

``ensure_data_root`` recreates a deleted data folder, and refuses (DataRootUnavailable) when it
can't be used. It never falls back to another folder."""
from __future__ import annotations

import datetime as _dt
import logging
import os
import shutil
import sys
import uuid
from pathlib import Path

import platformdirs

from .errors import DataRootNotSet, DataRootUnavailable

log = logging.getLogger("rootline.paths")

APP_NAME = "Rootline"
PROBE_NAME = ".rootline_probe"
#: Tests (and only tests) point this at a temp folder instead of %APPDATA%\Rootline.
CONFIG_DIR_ENV = "ROOTLINE_CONFIG_DIR"


def install_dir() -> Path:
    """The Rootline folder: <install>\\Test_Automation\\_common\\rootline_common\\paths.py."""
    return Path(__file__).resolve().parents[3]


def user_config_dir() -> Path:
    override = os.environ.get(CONFIG_DIR_ENV)
    if override:
        return Path(override)
    return Path(platformdirs.user_config_dir(APP_NAME, appauthor=False, roaming=True))


def user_log_dir() -> Path:
    override = os.environ.get(CONFIG_DIR_ENV)
    if override:
        return Path(override) / "logs"
    return Path(platformdirs.user_log_dir(APP_NAME, appauthor=False))


def certs_dir() -> Path:
    from . import config
    custom = config.load().get("certsDir")
    return Path(custom) if custom else user_config_dir() / "certs"


def data_root() -> Path:
    """The configured data root, unchecked. Raises DataRootNotSet."""
    from . import config
    value = config.load().get("dataRoot")
    if not value:
        raise DataRootNotSet()
    return Path(value)


def _is_relative_to(path: Path, other: Path) -> bool:
    try:
        path.relative_to(other)
        return True
    except ValueError:
        return False


def _norm(p: Path) -> Path:
    return Path(os.path.normcase(os.path.abspath(p)))


def check_data_root(path: os.PathLike[str] | str, *, min_free_mb: int | None = None,
                    create: bool = True) -> tuple[Path, bool]:
    """Validate a (candidate) data root. Returns (path, created).

    Creates the folder if missing (``create``), proves it is writable, has the free space and is not
    inside the Rootline install folder. Raises DataRootUnavailable(path, reason) otherwise."""
    from . import config
    root = Path(path).expanduser()
    if not root.is_absolute():
        raise DataRootUnavailable(root, "it is not a full path (e.g. E:\\RootlineData)")
    if _is_relative_to(_norm(root), _norm(install_dir())):
        raise DataRootUnavailable(root, f"it is inside the Rootline program folder ({install_dir()})",
                                  "Choose a folder outside the Rootline folder, so updating or deleting "
                                  "the program never deletes test data.")
    if sys.platform == "win32":
        drive = root.drive
        if drive and not drive.startswith("\\\\") and not os.path.exists(drive + "\\"):
            raise DataRootUnavailable(root, f"drive {drive} not available")
        if drive.startswith("\\\\"):
            log.warning("data root %s is a network share: slower, and runs fail if the share drops", root)
    created = False
    if not root.is_dir():
        if root.exists():
            raise DataRootUnavailable(root, "a file with that name is in the way")
        if not create:
            raise DataRootUnavailable(root, "the folder does not exist")
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise DataRootUnavailable(root, f"it could not be created ({exc.strerror or exc})") from exc
        created = True
    probe = root / f"{PROBE_NAME}-{os.getpid()}-{uuid.uuid4().hex[:8]}"   # unique: sessions may start concurrently
    try:
        with open(probe, "w", encoding="utf-8") as f:
            f.write("ok")
        probe.unlink()
    except OSError as exc:
        raise DataRootUnavailable(root, f"it is not writable ({exc.strerror or exc})") from exc
    need = config.load().get("minFreeSpaceMB", config.DEFAULT_MIN_FREE_MB) if min_free_mb is None else min_free_mb
    free_mb = shutil.disk_usage(root).free // (1024 * 1024)
    if free_mb < need:
        raise DataRootUnavailable(root, f"only {free_mb} MB free, {need} MB needed",
                                  "Free some space on that drive or choose another folder.")
    return root, created


def ensure_data_root() -> Path:
    """The data root, recreated if it was deleted. Raises DataRootNotSet / DataRootUnavailable;
    never returns any other folder."""
    from . import audit
    root = data_root()
    root, created = check_data_root(root)
    if created:
        log.warning("data root recreated: %s", root)
        audit.append("data_root_recreated", path=str(root))
    return root


def session_dir(tool_code: str, stem: str, start: _dt.datetime) -> Path:
    """{root}\\{TOOL}\\{YYYY-MM}\\{stem} (not created here; Session.start reserves it)."""
    return data_root() / tool_code / f"{start:%Y-%m}" / stem


def run_dir() -> Path:
    """Where running tools register themselves (runinfo): {root}\\run, or the user config folder
    when the data root isn't usable. The agent reads both."""
    try:
        d = data_root() / "run"
        if d.parent.is_dir():
            d.mkdir(exist_ok=True)
            return d
    except (DataRootNotSet, OSError):
        pass  # reviewed: fall back is the documented second location for run files, not test data
    d = user_config_dir() / "run"
    d.mkdir(parents=True, exist_ok=True)
    return d
