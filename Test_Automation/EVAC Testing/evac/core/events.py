"""Event bus: every live feed (UART, BLE, OCPP, CAN, run status, plots, prompts, alerts) goes
through here. The web UI reads it with Server-Sent Events; the report writer appends the raw
channels to files. A bounded ring per bus keeps memory flat on long runs."""
from __future__ import annotations

import itertools
import logging
import threading
import time
from collections import deque
from typing import Any, Callable

log = logging.getLogger(__name__)

CHANNELS = ("uart", "ble", "ocpp", "can", "scope", "run", "step", "plot", "prompt", "alert", "log", "result")


class EventBus:
    def __init__(self, maxlen: int = 20000, clock: Any = None) -> None:
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._ring: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._seq = itertools.count(1)
        self._last = 0
        self._subs: list[Callable[[dict[str, Any]], None]] = []
        self.clock = clock

    def publish(self, channel: str, data: Any) -> None:
        t = self.clock.wall() if self.clock is not None else time.time()
        with self._cond:
            seq = next(self._seq)
            event = {"seq": seq, "ch": channel, "t": t, "data": data}
            self._ring.append(event)
            self._last = seq
            subs = list(self._subs)
            self._cond.notify_all()
        for fn in subs:
            try:
                fn(event)
            except Exception:                     # a subscriber must never break a publisher
                log.exception("event subscriber failed")

    def subscribe(self, fn: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            self._subs.append(fn)

    def unsubscribe(self, fn: Callable[[dict[str, Any]], None]) -> None:
        with self._lock:
            if fn in self._subs:
                self._subs.remove(fn)

    def since(self, seq: int, limit: int = 2000, timeout: float = 0.0,
              channels: set[str] | None = None) -> list[dict[str, Any]]:
        """Events newer than ``seq``; waits up to ``timeout`` wall seconds if there are none."""
        with self._cond:
            if self._last <= seq and timeout > 0:
                self._cond.wait(timeout)
            out = [e for e in self._ring if e["seq"] > seq and (channels is None or e["ch"] in channels)]
        return out[-limit:]

    @property
    def last_seq(self) -> int:
        return self._last
