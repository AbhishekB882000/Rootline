"""Bluetooth ATE and the Rootline data folder [A1-001, A1-002, A3-001, A3-006].

* Test data: one Rootline session per test run (Firmware Brownout, Brownout No Ack, All
  Command Test), in ``{dataRoot}\\BLE-ATE\\<YYYY-MM>\\<session>\\``, started when the run starts.
  A save or export outside a run (command log, configuration snapshot, BLE app values) is a
  short session of its own holding just that file. Names never collide (naming.unique).
* Settings (Brownout sequences): config.json ``tools.BLE-ATE``. The command list you edit:
  ``%APPDATA%\\Rootline\\BLE-ATE\\commands.json`` (the shipped ``data/commands.json`` is the
  default, read only).
* The app log: ``%LOCALAPPDATA%\\Rootline\\Logs\\BLE-ATE.log``.

Nothing is written in the program folder. ``firmware/`` stays there: it is an input.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rootline_common import config as rl_config
from rootline_common import migrate, naming
from rootline_common import paths as rl_paths
from rootline_common.errors import RootlineError
from rootline_common.session import Session

from . import config

logger = logging.getLogger(__name__)

CODE = "BLE-ATE"
OLD_DATA_DIR = config.APP_DIR / "data"
SHIPPED_COMMANDS_FILE = config.COMMANDS_FILE
#: Settings sections in tools.BLE-ATE, and the per-PC files they came from before Rootline 2.
SETTINGS_FILES = {"brownout": "brownout.json", "brownout_no_ack": "brownout_no_ack.json"}


def user_dir() -> Path:
    return rl_paths.user_config_dir() / CODE


def commands_file() -> Path:
    """The command list you edit (the shipped one is the default until you save)."""
    return user_dir() / "commands.json"


def device_label(address: str = "", name: str = "") -> str:
    """The session's device part: the BLE address, else the name."""
    return address or name or "NA"


# ---- settings ---------------------------------------------------------------------------

def load_settings(section: str) -> dict[str, Any] | None:
    """``tools.BLE-ATE.<section>``, or None when nothing is saved (or config.json is unreadable:
    logged, the window starts from its defaults)."""
    try:
        value = rl_config.tool_settings(CODE).get(section)
    except Exception:  # damaged config.json: defaults, the reason in the log
        logger.exception("Could not read the %s settings from config.json", section)
        return None
    return value if isinstance(value, dict) else None


def save_settings(section: str, data: dict[str, Any]) -> bool:
    try:
        settings = rl_config.tool_settings(CODE)
        settings[section] = data
        rl_config.save_tool_settings(CODE, settings)
    except Exception:  # shown as not saved by the caller; the reason is in the log
        logger.exception("Could not save the %s settings to config.json", section)
        return False
    return True


def move_out_of_install_folder() -> None:
    """Once, at start: the per-PC Brownout files in ``data\\`` move into config.json (renamed
    ``*.migrated``). Old reports in ``reports\\`` and logs in ``logs\\`` are left as they are."""
    for section, name in SETTINGS_FILES.items():
        migrate.migrate_settings(CODE, OLD_DATA_DIR / name, section=section)


# ---- sessions ---------------------------------------------------------------------------

#: Sessions started here and not ended yet: ended 'aborted' if the app is stopped from outside.
_open: set[Session] = set()
_open_lock = threading.Lock()


def abort_open_sessions(reason: str) -> None:
    """Every session still open ends 'aborted' (Stop in Rootline, console closed). No widget is
    touched, so it is safe from any thread."""
    with _open_lock:
        sessions = list(_open)
    for session in sessions:
        end_session(session, "aborted", reason=reason)

def _warn(parent: Any, text: str) -> None:
    try:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.warning(parent, "Rootline data folder", text)
    except Exception:  # noqa: BLE001 - no GUI (tests, console): the log has it
        logger.warning("%s", text)


def start_session(parent: Any, device: str, meta: dict[str, Any] | None = None, *,
                  ask: bool = True) -> Session | None:
    """A new session in the data folder. Not set: ask for it (``ask``). None when there is no
    usable data folder or the session can't be made (the reason is shown): nothing is written."""
    try:
        if ask:
            from rootline_common import ui as rl_ui
            rl_ui.require_data_root(parent)
        session = Session.start(CODE, device, meta=meta or {})
    except RootlineError as exc:
        _warn(parent, f"{exc}\n\nNothing was started or saved.")
    except OSError as exc:
        _warn(parent, f"Could not create the session folder: {exc}\n\nNothing was started or saved.")
    else:
        with _open_lock:
            _open.add(session)
        return session
    return None


def end_session(session: Session | None, status: str, summary: dict[str, Any] | None = None,
                reason: str = "") -> None:
    """completed / failed / aborted. Never raises (logged)."""
    if session is None:
        return
    with _open_lock:
        _open.discard(session)
    if session.finished:
        return
    try:
        if status == "aborted":
            session.abort(reason or "stopped")
        elif status == "failed":
            session.mark_failed(reason or "failed")
            session.finish("failed", summary)
        else:
            session.finish("completed", summary)
    except OSError:
        logger.exception("Could not end the session %s", session.dir)


def session_file(session: Session, kind: str, suffix: str) -> Path:
    """A new file ``{stem}_{kind}{suffix}`` in the session (reserved, never overwritten)."""
    return naming.unique(session.path(f"{session.stem}_{kind}{suffix}"))


def export_into_session(parent: Any, device: str, kind: str, suffix: str,
                        write: Callable[[Path], Any], meta: dict[str, Any] | None = None, *,
                        ask: bool = True) -> Path | None:
    """Save something outside a test run: a short session of its own holding just this file.
    Returns the file, or None when there is no data folder (shown). A write error ends the session
    failed and is raised (OSError) for the caller to show."""
    session = start_session(parent, device, {"export": kind, **(meta or {})}, ask=ask)
    if session is None:
        return None
    path = session_file(session, kind, suffix)
    try:
        write(path)
    except OSError as exc:
        end_session(session, "failed", reason=f"{path.name} not written: {exc}")
        raise
    end_session(session, "completed", {"file": path.name})
    return path


def open_folder(path: Path | str) -> None:
    """Explorer on a folder, or the folder holding a file."""
    from rootline_common import platform as rl_platform
    p = Path(path)
    rl_platform.open_folder(p if p.is_dir() else p.parent)
