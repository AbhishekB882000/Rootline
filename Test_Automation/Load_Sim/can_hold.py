"""Is the module reachable on CAN, and may a run drive it? (The hold itself is recovery.py.)

CAN is DOWN when the channel is closed or no frame has come from the module for QUIET_S. A held
run may go on once the module answers again (fresh replies and a fresh DC voltage, no module
alarm) for STABLE_S in a row.
"""
from __future__ import annotations

import time
from typing import Any, Optional, Tuple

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
