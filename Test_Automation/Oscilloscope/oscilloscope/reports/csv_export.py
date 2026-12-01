"""CSV export of a stored session: ``results.csv`` and ``events.csv`` (UTF-8, header row, SI units in
their own column). Read-only: exporting never changes stored results."""
from __future__ import annotations

import csv
from pathlib import Path

from oscilloscope.session_logger.store import SessionReader

RESULT_COLUMNS = ("test_id", "name", "clause", "status", "measured", "unit", "expected", "tolerance",
                  "limit_verified", "origin", "waveform_id", "start", "end", "message")
EVENT_COLUMNS = ("timestamp", "level", "category", "message", "data_json")


def write_csv(reader: SessionReader, folder: Path) -> tuple[Path, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    session = reader.session()
    results_path = folder / f"{reader.session_id}_results.csv"
    events_path = folder / f"{reader.session_id}_events.csv"
    with results_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        if session["origin"] != "HARDWARE":
            writer.writerow([f"# {session['origin']} session: contains SIMULATED data"])
        writer.writerow(RESULT_COLUMNS)
        for r in reader.results():
            row = dict(r, limit_verified="yes" if r["limit_verified"] else "NO (UNVERIFIED LIMIT)")
            writer.writerow([row[c] if row[c] is not None else "" for c in RESULT_COLUMNS])
    with events_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(EVENT_COLUMNS)
        for e in reader.events():
            writer.writerow([e[c] for c in EVENT_COLUMNS])
    return results_path, events_path
