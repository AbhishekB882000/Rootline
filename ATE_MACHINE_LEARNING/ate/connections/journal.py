"""Journal: every message, retry, failure and safe-state step, with its time.

The spec asks for the actual time and value of every check, so the journal keeps
everything and the report is built from it later.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class Journal:
    def __init__(self) -> None:
        self._events: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._start = time.monotonic()

    def now(self) -> float:
        """Seconds since the journal started: the time base of every observation."""
        return round(time.monotonic() - self._start, 4)

    def add(self, kind: str, link: str = "", **data: Any) -> dict[str, Any]:
        event = {
            "t": round(time.monotonic() - self._start, 4),
            "at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "kind": kind,
            "link": link,
            **data,
        }
        with self._lock:
            self._events.append(event)
        return event

    def events(
        self, kind: str | None = None, link: str | None = None
    ) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._events)
        return [
            e
            for e in items
            if (kind is None or e["kind"] == kind)
            and (link is None or e["link"] == link)
        ]

    def save(self, path: Path) -> Path:
        """Write the journal as JSON lines. Returns the path written."""
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            for event in self.events():
                f.write(json.dumps(event, default=str) + "\n")
        return path
