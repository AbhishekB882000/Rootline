"""Run folder, results files and raw logs.

``Results/<Variant>/<Serial>/<YYYYMMDD_HHMMSS>/``
  run_state.json   plan, progress and status (resume after a crash reads this)
  profile.json     the profile the run used
  results.json     every result, every attempt (retests are appended, never overwrite)
  results.csv      ID, name, level, limits, measured, verdict, timestamp, retest flag, attempt, reason
  uart.log, ble.log, ocpp.jsonl, can.log, scope/, events.jsonl   raw logs
  report.html, report.pdf
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import logging
import threading
from pathlib import Path
from typing import Any

from .. import paths
from ..util import atomic_write_json, atomic_write_text, fmt, json_default, read_json, safe_name
from .model import TestResult, Verdict

log = logging.getLogger(__name__)

CSV_COLUMNS = ["id", "name", "level", "limits", "measured", "verdict", "timestamp", "retest", "attempt", "group",
               "parent", "trigger", "reason", "duration_s", "simulated", "error_nature", "possible_cause",
               "rectification"]


def new_run_dir(variant: str, serial: str, root: Path | None = None, when: dt.datetime | None = None) -> Path:
    stamp = (when or dt.datetime.now()).strftime("%Y%m%d_%H%M%S")
    base = Path(root or paths.RESULTS_DIR) / safe_name(variant or "UNKNOWN") / safe_name(serial or "UNKNOWN")
    d = base / stamp
    n = 1
    while d.exists():
        n += 1
        d = base / f"{stamp}_{n}"
    d.mkdir(parents=True, exist_ok=True)
    return d


class ResultStore:
    def __init__(self, run_dir: Path) -> None:
        self.dir = Path(run_dir)
        self.lock = threading.RLock()
        self.results: list[TestResult] = []
        self.state: dict[str, Any] = read_json(self.dir / "run_state.json", {}) or {}
        for d in read_json(self.dir / "results.json", []) or []:
            try:
                self.results.append(TestResult.from_dict(d))
            except Exception:
                log.exception("bad result row in %s", self.dir)

    # ---- state ------------------------------------------------------------
    def save_state(self, **changes: Any) -> None:
        with self.lock:
            self.state.update(changes)
            self.state["updated"] = dt.datetime.now().isoformat(timespec="seconds")
            atomic_write_json(self.dir / "run_state.json", self.state)

    # ---- results ----------------------------------------------------------
    def add(self, res: TestResult) -> None:
        from ..diagnosis import fill
        fill(res)
        with self.lock:
            self.results.append(res)
            self.write()

    def write(self) -> None:
        with self.lock:
            atomic_write_text(self.dir / "results.json",
                              json.dumps([r.to_dict() for r in self.results], indent=1, default=json_default))
            atomic_write_text(self.dir / "results.csv", self.csv_text())

    def csv_text(self) -> str:
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(CSV_COLUMNS)
        for r in self.results:
            w.writerow([r.id, r.name, r.level, r.limits_text(), r.measured_text(), r.verdict.value,
                        dt.datetime.fromtimestamp(r.finished or r.started or 0).isoformat(timespec="seconds"),
                        "yes" if r.retest else "no", r.attempt, r.group, r.parent, r.trigger, r.reason,
                        round(r.duration_s, 2), "SIMULATED" if r.simulated else "",
                        (r.diagnosis or {}).get("nature", ""), (r.diagnosis or {}).get("cause", ""),
                        (r.diagnosis or {}).get("fix", "")])
        return buf.getvalue()

    def latest(self) -> dict[str, TestResult]:
        """The newest attempt of each test (post tests keyed by id + trigger)."""
        out: dict[str, TestResult] = {}
        with self.lock:
            for r in self.results:
                key = r.id if not r.trigger else f"{r.id}@{r.trigger}"
                out[key] = r
        return out

    def next_attempt(self, test_id: str) -> int:
        with self.lock:
            return 1 + max((r.attempt for r in self.results if r.id == test_id), default=0)


class RawLogs:
    """Appends the bus's raw channels to files in the run folder."""
    FILES = {"uart": "uart.log", "ble": "ble.log", "ocpp": "ocpp.jsonl", "can": "can.log", "scope": "scope/measurements.jsonl",
             "alert": "events.jsonl", "log": "events.jsonl", "prompt": "events.jsonl", "result": "events.jsonl"}

    def __init__(self, run_dir: Path, bus: Any) -> None:
        self.dir = Path(run_dir)
        self.bus = bus
        self._fh: dict[str, Any] = {}
        self._lock = threading.Lock()
        bus.subscribe(self.on_event)

    def _file(self, name: str) -> Any:
        fh = self._fh.get(name)
        if fh is None:
            p = self.dir / name
            p.parent.mkdir(parents=True, exist_ok=True)
            fh = open(p, "a", encoding="utf-8")
            self._fh[name] = fh
        return fh

    def on_event(self, ev: dict[str, Any]) -> None:
        name = self.FILES.get(ev["ch"])
        if name is None:
            return
        stamp = dt.datetime.fromtimestamp(ev["t"]).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        data = ev["data"]
        if name in ("uart.log",):
            line = f"{stamp} {data.get('text', data) if isinstance(data, dict) else data}\n"
        elif name.endswith(".jsonl"):
            line = json.dumps({"t": stamp, "ch": ev["ch"], "data": data}, default=json_default) + "\n"
        else:
            line = f"{stamp} {json.dumps(data, default=json_default)}\n"
        with self._lock:
            try:
                fh = self._file(name)
                fh.write(line)
                fh.flush()
            except OSError:
                pass

    def close(self) -> None:
        self.bus.unsubscribe(self.on_event)
        with self._lock:
            for fh in self._fh.values():
                try:
                    fh.close()
                except OSError:
                    pass
            self._fh.clear()


def list_runs(root: Path | None = None) -> list[dict[str, Any]]:
    """Every run folder with its state (newest first)."""
    out = []
    base = Path(root or paths.RESULTS_DIR)
    if not base.exists():
        return out
    for state_file in base.glob("*/*/*/run_state.json"):
        st = read_json(state_file, {}) or {}
        d = state_file.parent
        res = read_json(d / "results.json", []) or []
        counts: dict[str, int] = {}
        latest: dict[str, str] = {}
        for r in res:
            latest[r.get("id", "") + ("@" + r["trigger"] if r.get("trigger") else "")] = r.get("verdict", "")
        for v in latest.values():
            counts[v] = counts.get(v, 0) + 1
        out.append({"dir": str(d.relative_to(base)).replace("\\", "/"), "variant": st.get("variant"),
                    "serial": st.get("serial"), "status": st.get("status"), "started": st.get("started"),
                    "mode": st.get("mode"), "counts": counts, "planned": len(st.get("plan") or [])})
    out.sort(key=lambda x: x["dir"].split("/")[-1], reverse=True)
    return out
