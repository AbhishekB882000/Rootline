"""Ask the user for the data root when a session starts and none is set (A4-001, decision D6).

GUI tools: a folder dialog (QFileDialog when a QApplication runs, tkinter otherwise). Console
tools use ``require_data_root_console`` instead: a printed fix and exit code 3."""
from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any, Callable

from . import config, paths
from .errors import ConfigError, DataRootNotSet, DataRootUnavailable
from .platform import windows_user

log = logging.getLogger("rootline.ui")

#: Exit code of a tool that can't start because config.json is invalid [B6-001].
EXIT_CONFIG = 4


def check_config(*, gui: bool = False) -> dict[str, Any]:
    """Call right after ``applog.setup``: the loaded config, or exit 4 with a readable message
    naming the field, the reason and the fix (no stack trace). ``gui``: also a message box, for
    tools with no console the user looks at."""
    try:
        return config.load()
    except ConfigError as exc:
        text = f"Rootline can't start this tool: config.json has a problem.\n\n{exc}"
        log.error("config.json: %s", exc)
        print(text, file=sys.stderr)  # noqa: T201 - the readable message for a console user; log.error has it too
        if gui and sys.platform == "win32":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text, "Rootline", 0x10)  # MB_ICONERROR
        raise SystemExit(EXIT_CONFIG) from None

TITLE = "Choose the Rootline data folder"
EXPLAIN = ("Rootline saves every test's data in one folder you choose, outside the program folder.\n"
           "Pick a folder on a drive that stays connected (for example E:\\RootlineData).")


def _qt_app() -> Any:
    try:
        from PySide6.QtWidgets import QApplication  # type: ignore
    except ImportError:
        try:
            from PyQt5.QtWidgets import QApplication  # type: ignore
        except ImportError:
            return None
    return QApplication.instance()


def _ask_folder(parent: Any = None) -> str:
    if _qt_app() is not None:
        try:
            from PySide6.QtWidgets import QFileDialog, QMessageBox  # type: ignore
        except ImportError:
            from PyQt5.QtWidgets import QFileDialog, QMessageBox  # type: ignore
        QMessageBox.information(parent, TITLE, EXPLAIN)
        return QFileDialog.getExistingDirectory(parent, TITLE) or ""
    import tkinter
    from tkinter import filedialog, messagebox
    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        messagebox.showinfo(TITLE, EXPLAIN, parent=root)
        return filedialog.askdirectory(title=TITLE, parent=root, mustexist=False) or ""
    finally:
        root.destroy()


def _retry(parent: Any, err: Exception) -> bool:
    text = f"{err}\n\nRetry, or Cancel to stop."
    if _qt_app() is not None:
        try:
            from PySide6.QtWidgets import QMessageBox  # type: ignore
        except ImportError:
            from PyQt5.QtWidgets import QMessageBox  # type: ignore
        b = QMessageBox.warning(parent, "Rootline data folder", text,
                                QMessageBox.StandardButton.Retry | QMessageBox.StandardButton.Cancel)
        return b == QMessageBox.StandardButton.Retry
    import tkinter
    from tkinter import messagebox
    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        return bool(messagebox.askretrycancel("Rootline data folder", text, parent=root))
    finally:
        root.destroy()


def require_data_root(parent: Any = None, *, ask_folder: Callable[[Any], str] | None = None,
                      retry: Callable[[Any, Exception], bool] | None = None) -> Path:
    """The usable data root. Not set: ask for a folder, validate, save. Unavailable: show the path
    and reason with Retry/Cancel. Cancel raises DataRootNotSet / DataRootUnavailable; nothing is
    written anywhere else."""
    ask_folder = ask_folder or _ask_folder
    retry = retry or _retry
    while True:
        try:
            return paths.ensure_data_root()
        except DataRootNotSet:
            chosen = ask_folder(parent)
            if not chosen:
                raise
            try:
                config.set_data_root(chosen, actor=windows_user())
            except DataRootUnavailable as exc:
                if not retry(parent, exc):
                    raise DataRootNotSet() from exc
        except DataRootUnavailable as exc:
            if not retry(parent, exc):
                raise


def require_data_root_console() -> Path:
    """Console tools: the data root, or print what to do and exit 3."""
    try:
        return paths.ensure_data_root()
    except (DataRootNotSet, DataRootUnavailable) as exc:
        sys.stderr.write(f"\n{exc}\nSet the data folder: open the Rootline portal -> Settings, or run this tool "
                         "from the portal once.\n")
        raise SystemExit(3) from exc
