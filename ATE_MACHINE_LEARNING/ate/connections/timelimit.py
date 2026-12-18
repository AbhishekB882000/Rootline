"""Run one call with a time limit, so no step can block forever.

The call runs on a daemon thread. If it does not finish in time the caller gets
LinkTimeout and moves on; a device call that hangs cannot hold up the run.
The wait is checked in short slices so an operator cancel is noticed quickly.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from .errors import Cancelled, LinkTimeout

SLICE_S = 0.02


def call_with_time_limit(
    fn: Callable[[], Any],
    seconds: float,
    link: str,
    what: str,
    side: str,
    cancel: threading.Event | None = None,
) -> Any:
    box: dict[str, Any] = {}

    def target() -> None:
        try:
            box["value"] = fn()
        # Any error is handed back and raised again in the caller's thread below.
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc

    worker = threading.Thread(target=target, daemon=True, name=f"ate-{link}-{what}")
    worker.start()
    _wait(worker, seconds, cancel)
    if worker.is_alive():
        raise LinkTimeout(link, f"{what}: no answer within {seconds:g} s", side=side)
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _wait(
    worker: threading.Thread, seconds: float, cancel: threading.Event | None
) -> None:
    deadline = time.monotonic() + max(0.0, seconds)
    while worker.is_alive():
        if cancel is not None and cancel.is_set():
            raise Cancelled("cancelled by the operator")
        left = deadline - time.monotonic()
        if left <= 0:
            return
        worker.join(min(SLICE_S, left))
