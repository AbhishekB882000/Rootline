"""Clean up when the tool is closed in ANY way [B4-001]: Ctrl+C, Ctrl+Break, the console window's
X button, logoff, shutdown, or a normal exit.

Ctrl+C keeps Python's normal KeyboardInterrupt (tools already handle it); the callback then runs
at exit. The console X / logoff / shutdown do NOT raise KeyboardInterrupt: Windows calls the
console control handler on another thread and kills the process ~5 s later, so ``cb`` gets 4.5 s."""
from __future__ import annotations

import atexit
import logging
import signal
import sys
import threading
from typing import Any, Callable

log = logging.getLogger("rootline.lifecycle")

CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT = 2, 5, 6
CALLBACK_BUDGET_S = 4.5
_keep: list[Any] = []   # the ctypes handler must stay referenced for the life of the process


class _Once:
    def __init__(self, cb: Callable[[], None]) -> None:
        self.cb = cb
        self._done = threading.Event()
        self._lock = threading.Lock()

    def __call__(self, why: str = "exit") -> None:
        with self._lock:
            if self._done.is_set():
                return
            self._done.set()
        log.info("shutting down (%s)", why)
        try:
            self.cb()
        except Exception:   # reviewed: the process is ending; log it, don't mask the exit
            log.exception("shutdown callback failed (%s)", why)

    @property
    def called(self) -> bool:
        return self._done.is_set()


def install_shutdown(cb: Callable[[], None]) -> _Once:
    """Call ``cb`` at most once when the process ends. Returns the guarded callable (tests,
    or a tool calling it itself from its Quit button)."""
    once = _Once(cb)
    atexit.register(once, "exit")

    if hasattr(signal, "SIGBREAK"):           # Windows Ctrl+Break
        def on_break(signum: int, frame: Any) -> None:
            once("ctrl-break")
            raise SystemExit(130)
        try:
            signal.signal(signal.SIGBREAK, on_break)
        except ValueError:
            pass  # reviewed: not the main thread (e.g. in tests); atexit and the console handler still apply
    if hasattr(signal, "SIGTERM") and sys.platform != "win32":
        def on_term(signum: int, frame: Any) -> None:
            once("sigterm")
            raise SystemExit(143)
        try:
            signal.signal(signal.SIGTERM, on_term)
        except ValueError:
            pass  # reviewed: not the main thread

    if sys.platform == "win32":
        _install_console_handler(once)
    return once


def _install_console_handler(once: _Once) -> None:
    import ctypes
    from ctypes import wintypes

    names = {CTRL_CLOSE_EVENT: "console closed", CTRL_LOGOFF_EVENT: "logoff", CTRL_SHUTDOWN_EVENT: "shutdown"}

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
    def handler(event: int) -> bool:
        if event in names:
            t = threading.Thread(target=once, args=(names[event],), daemon=True)
            t.start()
            t.join(CALLBACK_BUDGET_S)
            return True
        return False                           # Ctrl+C / Ctrl+Break: default handling (signals)

    _keep.append(handler)
    if not ctypes.windll.kernel32.SetConsoleCtrlHandler(handler, True):
        log.warning("could not install the console close handler (error %s)", ctypes.get_last_error())
