"""Native file dialogs. Tk runs on its own thread because a web thread can't host it."""

from __future__ import annotations

import logging
import threading

LOGGER = logging.getLogger("rms")
DIALOG_TIMEOUT_SEC = 120
_one_at_a_time = threading.Lock()


class DialogError(Exception):
    """The dialog couldn't be shown. The message is meant for the user."""


def _filetypes(raw) -> list[tuple]:
    pairs = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            label, patterns = str(item[0]), str(item[1])
            pairs.append((label, tuple(p for p in patterns.split(";") if p)))
    return pairs or [("All files", ("*.*",))]


def _run_dialog(show) -> str:
    if not _one_at_a_time.acquire(blocking=False):
        raise DialogError("A file dialog is already open")
    result: dict = {}

    def target():
        try:
            import tkinter

            root = tkinter.Tk()
            try:
                root.withdraw()
                root.attributes("-topmost", True)
                result["path"] = show(root) or ""
            finally:
                root.destroy()
        except Exception as error:
            LOGGER.exception("File dialog failed")
            result["error"] = str(error)
        finally:
            _one_at_a_time.release()

    thread = threading.Thread(target=target, daemon=True, name="dialog")
    thread.start()
    thread.join(DIALOG_TIMEOUT_SEC)
    if thread.is_alive():
        raise DialogError(
            f"No file was chosen within {DIALOG_TIMEOUT_SEC} s. Close the dialog first"
        )
    if "error" in result:
        raise DialogError(
            f"The file dialog could not open ({result['error']}). Type the path instead"
        )
    return result.get("path", "")


def browse_file(title="Select file", filetypes=None, initial_dir=None) -> str:
    def show(root):
        from tkinter import filedialog

        return filedialog.askopenfilename(
            parent=root,
            title=str(title),
            filetypes=_filetypes(filetypes),
            initialdir=initial_dir or None,
        )

    return _run_dialog(show)


def save_file(
    title="Save file", default_name="", initial_dir=None, filetypes=None
) -> str:
    def show(root):
        from tkinter import filedialog

        name = str(default_name)
        extension = name[name.rfind(".") :] if "." in name else ""
        return filedialog.asksaveasfilename(
            parent=root,
            title=str(title),
            initialfile=name,
            initialdir=initial_dir or None,
            defaultextension=extension,
            filetypes=_filetypes(filetypes),
        )

    return _run_dialog(show)
