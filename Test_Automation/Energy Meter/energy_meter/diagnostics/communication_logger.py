"""Communication counters and the raw request / response monitor (thread safe, never blocks polling).

The polling thread calls ``record``; the window reads ``stats`` and ``since``. The monitor keeps
the last MAX_ENTRIES exchanges in memory for the screen; ``sink`` (set while a Rootline session is
open) receives every exchange as a CSV row the moment it happens, so the session's CSV is complete.
"""
from __future__ import annotations

import threading
import time
from collections import deque
from datetime import datetime
from typing import Any, Callable

from rootline_common import timeutil

from ..communication.modbus_rtu import Exchange

MAX_ENTRIES = 2000
COLUMNS = ("time", "slave", "function", "address", "count", "request_hex", "response_hex", "registers",
           "crc", "result", "latency_ms", "message")


def _hex(data: bytes) -> str:
    return data.hex(" ").upper()


def _clock(epoch: float) -> str:
    """HH:MM:SS.mmm for the on-screen monitor."""
    return datetime.fromtimestamp(epoch).strftime("%H:%M:%S.%f")[:-3]


def iso(epoch: float) -> str:
    """The exchange time as stored: ISO 8601 with the PC's UTC offset [A3-005]."""
    return timeutil.iso(datetime.fromtimestamp(epoch).astimezone())


def csv_row(e: dict[str, Any]) -> list[Any]:
    return [iso(e["epoch"]), e["slave"], e["function"], e["address"], e["count"], e["request"], e["response"],
            e["registers"], e["crc"], e["result"], e["latency_ms"], e["message"]]


class CommunicationLogger:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: deque[dict[str, Any]] = deque(maxlen=MAX_ENTRIES)
        self._seq = 0
        self.sink: Callable[[list[Any]], Any] | None = None    # the session CSV, while connected
        self.reset_counters()

    def reset_counters(self) -> None:
        with getattr(self, "_lock", threading.Lock()):
            self.requests = self.successes = self.failures = 0
            self.by_kind: dict[str, int] = {}
            self.last_success: float | None = None
            self.last_error = ""
            self.last_error_time: float | None = None
            self.latency_last: float | None = None
            self._latency_sum = 0.0
            self.latency_max: float | None = None

    def record(self, ex: Exchange) -> None:
        with self._lock:
            self.requests += 1
            if ex.result == "ok":
                self.successes += 1
                self.last_success = ex.time
            else:
                self.failures += 1
                self.by_kind[ex.result] = self.by_kind.get(ex.result, 0) + 1
                self.last_error = (f"0x{ex.address:04X} x{ex.count}: {ex.message}")
                self.last_error_time = ex.time
            if ex.latency_ms is not None and ex.result == "ok":
                self.latency_last = ex.latency_ms
                self._latency_sum += ex.latency_ms
                self.latency_max = max(self.latency_max or 0.0, ex.latency_ms)
            self._seq += 1
            entry = {
                "seq": self._seq, "t": _clock(ex.time), "epoch": ex.time, "slave": ex.slave,
                "function": f"{ex.function:02X}", "address": f"0x{ex.address:04X}", "count": ex.count,
                "request": _hex(ex.request), "response": _hex(ex.response),
                "registers": " ".join(f"{w:04X}" for w in ex.registers), "crc": ex.crc, "result": ex.result,
                "latency_ms": None if ex.latency_ms is None else round(ex.latency_ms, 1), "message": ex.message}
            self._entries.append(entry)
            sink = self.sink
        if sink is not None:                       # outside the lock: a slow disk never blocks the window
            sink(csv_row(entry))

    def note_error(self, message: str) -> None:
        """A failure that isn't a request (port lost, reopen failed)."""
        with self._lock:
            self.last_error = message
            self.last_error_time = time.time()

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {"requests": self.requests, "successes": self.successes, "failures": self.failures,
                    "success_pct": round(100 * self.successes / self.requests, 1) if self.requests else None,
                    "by_kind": dict(self.by_kind),
                    "last_success": None if self.last_success is None else _clock(self.last_success),
                    "last_error": self.last_error,
                    "last_error_time": None if self.last_error_time is None else _clock(self.last_error_time),
                    "latency_last_ms": None if self.latency_last is None else round(self.latency_last, 1),
                    "latency_avg_ms": round(self._latency_sum / self.successes, 1) if self.successes else None,
                    "latency_max_ms": None if self.latency_max is None else round(self.latency_max, 1),
                    "last_seq": self._seq}

    def since(self, seq: int, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            rows = [e for e in self._entries if e["seq"] > seq]
        return rows[-limit:]

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
