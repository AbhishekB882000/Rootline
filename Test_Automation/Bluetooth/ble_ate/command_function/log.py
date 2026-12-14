"""Request/reply log rows, CSV export and the configuration snapshot (pure)."""
from __future__ import annotations

import csv
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from rootline_common import timeutil

from .codec import to_hex
from .service import LogEntry

COLUMNS = ("timestamp", "command id", "operation", "TX hex", "RX hex", "decoded value", "result", "message")


def row(entry: LogEntry) -> tuple[str, ...]:
    return (entry.time.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3], entry.command_id, entry.op,
            to_hex(entry.tx), to_hex(entry.rx) if entry.rx else "", entry.decoded, entry.result.value, entry.message)


def export_csv(entries: Iterable[LogEntry], path: Path) -> int:
    """Write the log; returns the number of rows. Raises OSError."""
    rows = [row(e) for e in entries]
    # A new file, or one reserved by naming.unique (empty): appended to, never overwritten.
    with Path(path).open("a", newline="", encoding="utf-8-sig") as f:   # BOM: Excel opens it as UTF-8
        writer = csv.writer(f)
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    return len(rows)


def save_snapshot(values: dict[str, Any], path: Path, device: str = "") -> None:
    """GET of every active RW command, with a timestamp, so values can be restored later."""
    document = {"kind": "BLE Command Function configuration snapshot",
                "taken": timeutil.iso(timeutil.now()),
                "device": device, "values": values}
    with Path(path).open("a", encoding="utf-8") as f:    # reserved by naming.unique: never overwritten
        f.write(json.dumps(document, indent=2, ensure_ascii=False))
