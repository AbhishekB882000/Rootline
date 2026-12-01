"""What a run (AC test, automatic load, EV simulator) does when CAN goes away mid-run.

The CAN adapter unplugged or the cable pulled used to END the run. Now the run HOLDS:
  1. it queues module OFF (if the frame cannot get out, the module switches itself off
     within 10 s without CAN frames), stops sending set-points and stops its clock;
  2. it waits, for as long as it takes. smr_can keeps reopening a lost adapter by itself;
     the operator may also Disconnect / Connect again while it waits;
  3. once the module answers again (fresh replies and a fresh DC voltage, no module alarm)
     for STABLE_S in a row, the run RESUMES by itself: load mode, cut-off, first current,
     ON, exactly like a start. The operator can also press Resume now (no STABLE_S wait),
     Start again (end this run with its CSV / PDF, start a new one with the same settings)
     or End.

Only CAN loss holds. Every other fault (module alarm, an unconfirmed current while the module
is still answering, an over-current trip, BLE failure, bad readings) still stops the run and
switches the module OFF, as before.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, Optional, Tuple

QUIET_S = 1.0       # no frame from the module for this long (normally every ~0.1 s) = CAN is down
STABLE_S = 2.0      # the module must answer this long in a row before an automatic resume
FRESH_S = 1.5       # ... and its DC voltage must be at most this old
POLL_S = 0.25


def down(bus: Any, now: Optional[float] = None) -> bool:
    """True when the module cannot be reached: channel closed, or no frame for QUIET_S."""
    now = time.monotonic() if now is None else now
    if not bus.connected:
        return True
    last = getattr(bus, "last_rx", 0.0) or 0.0
    return not last or now - last > QUIET_S


def ready(bus: Any, now: Optional[float] = None) -> Tuple[bool, str]:
    """(True, '') when a run may drive the module again, else (False, why not)."""
    now = time.monotonic() if now is None else now
    if not bus.connected:
        return False, "the CAN channel is closed (press Connect)"
    if down(bus, now):
        return False, "the module is not answering on CAN"
    dc_at = bus.values_at.get("dc_v", 0.0)
    if not dc_at or now - dc_at > FRESH_S:
        return False, "waiting for a fresh DC voltage from the module"
    try:
        flags = bus.snapshot()["flags"]
    except Exception:
        flags = []
    bad = [f["label"] for f in flags if f.get("sev") == "critical"]
    if bad:
        return False, f"module alarm: {', '.join(bad)}"
    return True, ""


class CanHold:
    """The hold state of one run. `wait()` runs on the run's own thread; `request_resume()`
    and `snapshot()` from any thread."""

    def __init__(self) -> None:
        self.auto_resume = True
        self.holding = False
        self.reason = ""
        self.since: Optional[float] = None
        self.since_wall = ""
        self.count = 0                  # how many times CAN was lost this run
        self.total_s = 0.0              # time spent waiting
        self.waiting_for = ""           # why it has not resumed yet
        self._resume = threading.Event()

    def wait(self, bus: Any, stop: threading.Event, why: str, note: Callable[[str], None]) -> bool:
        """Hold until CAN is back (True: resume) or `stop` is set (False: end the run)."""
        self.holding, self.reason, self.count = True, why, self.count + 1
        self.since, self.since_wall = time.monotonic(), datetime.now().strftime("%H:%M:%S")
        self._resume.clear()
        self.waiting_for = "the module is not answering on CAN"
        good_since: Optional[float] = None
        note(f"CAN lost ({why}). Module OFF queued; holding. Resumes by itself once the module "
             f"answers for {STABLE_S:g} s (or press Resume now / Start again / End).")
        try:
            while not stop.wait(POLL_S):
                now = time.monotonic()
                ok, self.waiting_for = ready(bus, now)
                good_since = (good_since or now) if ok else None
                asked = self._resume.is_set()
                if ok and (asked or (self.auto_resume and now - good_since >= STABLE_S)):
                    note(f"CAN back after {now - self.since:.0f} s: resuming "
                         f"({'Resume now pressed' if asked else 'automatically'}).")
                    return True
                if asked and not ok:
                    self._resume.clear()
            return False
        finally:
            if self.since is not None:
                self.total_s += time.monotonic() - self.since
            self.holding, self.since, self.waiting_for = False, None, ""

    def request_resume(self, bus: Any) -> Tuple[bool, str]:
        if not self.holding:
            return False, "It is not waiting for CAN."
        ok, why = ready(bus)
        if not ok:
            return False, f"Cannot resume yet: {why}. It resumes by itself once the module answers."
        self._resume.set()
        return True, "Resuming: load mode, cut-off, current, then ON."

    def snapshot(self) -> Dict[str, Any]:
        return {"holding": self.holding, "reason": self.reason, "since": self.since_wall,
                "held_s": round(time.monotonic() - self.since) if self.since is not None else 0,
                "waiting_for": self.waiting_for, "count": self.count, "total_s": round(self.total_s),
                "auto_resume": self.auto_resume, "stable_s": STABLE_S}

    def summary(self) -> str:
        """One line for the run's summary / PDF."""
        if not self.count:
            return "never lost"
        return f"lost {self.count} time(s), {self.total_s:.0f} s held in total (module OFF while held)"
