"""SQLite store (spec section 4): part numbers, units, runs, results, method use.

Part numbers are entered once per type, not once per charger. R&D units have no
rating label, so this table is the source of the rating. Never guess a missing
entry: the run stops and reports it.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS part_numbers (
    part_number TEXT PRIMARY KEY,
    rating_kw   TEXT NOT NULL,
    model       TEXT NOT NULL,
    simulated   INTEGER NOT NULL DEFAULT 0,
    note        TEXT NOT NULL DEFAULT '',
    added_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS units (
    mac         TEXT PRIMARY KEY,
    part_number TEXT NOT NULL,
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  TEXT NOT NULL,
    ended_at    TEXT,
    mac         TEXT,
    part_number TEXT,
    sw_version  TEXT,
    overall     TEXT,
    counts      TEXT,
    report_path TEXT,
    simulated   INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS results (
    run_id  INTEGER NOT NULL,
    test    TEXT NOT NULL,
    result  TEXT NOT NULL,
    detail  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS method_usage (
    action TEXT NOT NULL,
    method TEXT NOT NULL,
    count  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (action, method)
);
"""


@dataclass(frozen=True)
class PartNumber:
    part_number: str
    rating_kw: str
    model: str
    simulated: bool
    note: str


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    # ---- part numbers -----------------------------------------------------------
    def add_part_number(
        self,
        part_number: str,
        rating_kw: str,
        model: str,
        simulated: bool = False,
        note: str = "",
    ) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO part_numbers VALUES (?, ?, ?, ?, ?, ?)",
                (part_number, rating_kw, model, int(simulated), note, _now()),
            )

    def part_number(self, part_number: str) -> PartNumber | None:
        row = self.conn.execute(
            "SELECT part_number, rating_kw, model, simulated, note FROM part_numbers "
            "WHERE part_number = ?",
            (part_number,),
        ).fetchone()
        if row is None:
            return None
        return PartNumber(row[0], row[1], row[2], bool(row[3]), row[4])

    def part_numbers(self) -> list[PartNumber]:
        rows = self.conn.execute(
            "SELECT part_number, rating_kw, model, simulated, note FROM part_numbers "
            "ORDER BY part_number"
        ).fetchall()
        return [PartNumber(r[0], r[1], r[2], bool(r[3]), r[4]) for r in rows]

    # ---- units ----------------------------------------------------------------------
    def seen_unit(self, mac: str, part_number: str) -> bool:
        """Record the unit. True if it was seen before."""
        now = _now()
        known = self.conn.execute(
            "SELECT 1 FROM units WHERE mac = ?", (mac,)
        ).fetchone()
        with self.conn:
            if known:
                self.conn.execute(
                    "UPDATE units SET last_seen = ?, part_number = ? WHERE mac = ?",
                    (now, part_number, mac),
                )
            else:
                self.conn.execute(
                    "INSERT INTO units VALUES (?, ?, ?, ?)",
                    (mac, part_number, now, now),
                )
        return known is not None

    # ---- method use (spec 5.3: keep the least used) ----------------------------------
    def method_counts(self, action: str) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT method, count FROM method_usage WHERE action = ?", (action,)
        ).fetchall()
        return {m: c for m, c in rows}

    def count_use(self, action: str, method: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO method_usage VALUES (?, ?, 1) ON CONFLICT(action, method) "
                "DO UPDATE SET count = count + 1",
                (action, method),
            )

    # ---- runs -------------------------------------------------------------------
    def start_run(self, simulated: bool) -> int:
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO runs (started_at, simulated) VALUES (?, ?)",
                (_now(), int(simulated)),
            )
        return int(cur.lastrowid)

    def end_run(
        self,
        run_id: int,
        identity: dict[str, Any],
        overall: str,
        counts: dict[str, int],
        report_path: str,
        results: list[dict[str, Any]],
    ) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE runs SET ended_at = ?, mac = ?, part_number = ?, "
                "sw_version = ?, overall = ?, counts = ?, report_path = ? WHERE id = ?",
                (
                    _now(),
                    identity.get("mac"),
                    identity.get("part_number"),
                    identity.get("sw_version"),
                    overall,
                    json.dumps(counts),
                    report_path,
                    run_id,
                ),
            )
            self.conn.execute("DELETE FROM results WHERE run_id = ?", (run_id,))
            self.conn.executemany(
                "INSERT INTO results VALUES (?, ?, ?, ?)",
                [
                    (run_id, r["key"], r["result"], json.dumps(r, default=str))
                    for r in results
                ],
            )
