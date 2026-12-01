"""Spotting a dead CAN link, for the SMR driver.

On CAN every frame must be acknowledged by some other node. With nobody on the
wire (wrong adapter socket/channel, H/L swapped, no termination, device off, or a
different bus speed) the adapter re-sends the same frame forever, its transmit
queue fills, and every later send times out -- on the IXXAT as
"canChannelSendMessage timed out" (bench, 2026-11-13: 920 reads queued, 0 replies,
then only timeouts). This turns that into ONE clear log line instead of five a
second, and tells the screen.
"""
from __future__ import annotations

import collections
import logging
import threading
import time
from typing import Any, Dict, Optional

REPORT_EVERY_S = 10.0


def no_ack_help(bitrate: int) -> str:
    return ("nobody on the bus is acknowledging our frames. Check, in this order: "
            "the adapter channel / socket (IXXAT 'CAN 1' = channel 0, 'CAN 2' = channel 1); "
            "CAN_H / CAN_L not swapped; 120 ohm at both ends (about 60 ohm across H-L with power off); "
            f"the device powered; the device's speed is {bitrate // 1000} kbit/s")


def bus_state(bus: Any) -> str:
    """The adapter's own view of the bus (python-can BusState), or '' if it can't tell.
    IXXAT: ACTIVE = fine, PASSIVE = many errors (typically no ACK), ERROR = bus-off."""
    try:
        return bus.state.name
    except Exception:
        return ""


class SendWatch:
    """Counts consecutive send failures; says something once, then every 10 s."""

    def __init__(self) -> None:
        self.failing = False
        self.fails = 0
        self._since = 0.0
        self._last_report = 0.0

    def failed(self, exc: Exception, bus: Any, bitrate: int) -> Optional[str]:
        now = time.monotonic()
        self.fails += 1
        if not self.failing:
            self.failing, self._since, self._last_report = True, now, now
            state = bus_state(bus)
            return (f"Send failed ({exc}){' -- adapter state ' + state if state else ''}: "
                    + no_ack_help(bitrate))
        if now - self._last_report >= REPORT_EVERY_S:
            self._last_report = now
            return (f"Still no acknowledge: {self.fails} sends failed in {now - self._since:.0f} s "
                    f"(adapter state {bus_state(bus) or '?'})")
        return None

    def ok(self) -> Optional[str]:
        if not self.failing:
            return None
        n, self.failing, self.fails = self.fails, False, 0
        return f"Bus is acknowledging again (after {n} failed sends)"


class _DriverErrors(logging.Handler):
    """python-can's IXXAT backend logs every bus error ("CAN bit stuff error", "CAN form
    error", "CAN error: data overrun", ...) as its own console line -- thousands a
    second when the wire carries no valid CAN (bench, 2026-11-13). Count them instead."""

    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self._lock = threading.Lock()
        self._c: Dict[str, int] = collections.Counter()

    def emit(self, record: logging.LogRecord) -> None:
        msg = record.getMessage()
        low = msg.lower()
        if "message flags" in low:          # the companion line of each error: skip
            return
        # Only real bus trouble. The driver also logs plain start-up notes at the same
        # level ("Searching for first available device", "Using unique HW ID ...",
        # "Initializing channel 0 in shared mode") -- counting those raised a false
        # "5 bus errors" on the bench, 2026-11-13 20:37.
        if "error" not in low and "overrun" not in low:
            return
        key = "data overrun" if "overrun" in low else msg.split(":")[0].replace("CAN ", "").strip()[:30]
        with self._lock:
            self._c[key] += 1

    def take(self) -> Dict[str, int]:
        with self._lock:
            c, self._c = dict(self._c), collections.Counter()
        return c


DRIVER_ERRORS = _DriverErrors()
_ixxat_log = logging.getLogger("can.ixxat")
_ixxat_log.addHandler(DRIVER_ERRORS)
_ixxat_log.setLevel(logging.INFO)
_ixxat_log.propagate = False                # no more console flood


def wire_error_summary(counts: Dict[str, int], window_s: float) -> str:
    total = sum(counts.values())
    parts = ", ".join(f"{k} x{v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1])[:4])
    return (f"IXXAT reports {total} bus errors in {window_s:.0f} s ({parts}). Stuff/form errors at "
            "every speed mean the signal on the wire is not valid CAN: check the device's CAN pins "
            "(SMR: pin 1 = DC_CAN+ is TOP-RIGHT, pin 2 middle-right, pin 9 bottom-left), "
            "CAN_H/CAN_L not swapped, nothing else wired to the pair")


class Reconnector:
    """An adapter that drops off USB (the IXXAT does at times -- Windows event
    vci4114w5 OnPnpSurpriseRemoval) used to leave the bus dead for the rest of the
    run. After FAIL_S of nothing but receive errors, reopen the channel; retry every
    RETRY_S until it works. Overruns don't count: they are a busy bus, not a lost one."""
    FAIL_S = 3.0
    RETRY_S = 5.0

    def __init__(self) -> None:
        self.first_fail: Optional[float] = None
        self.next_try = 0.0
        self.attempts = 0
        self.reconnects = 0

    def failed(self) -> bool:
        """A receive error happened. True = time to try reopening now."""
        now = time.monotonic()
        if self.first_fail is None:
            self.first_fail = now
        if now - self.first_fail >= self.FAIL_S and now >= self.next_try:
            self.next_try = now + self.RETRY_S
            self.attempts += 1
            return True
        return False

    def ok(self) -> None:
        self.first_fail = None
