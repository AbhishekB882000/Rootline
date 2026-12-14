"""Run folder, results files and raw logs.

A run is one Rootline session [A3-001]: ``{dataRoot}\\EVAC\\<YYYY-MM>\\EVAC_<serial>_<start>_UTC+HHMM\\``
(Session.start makes the folder; its name never collides: naming.unique)
  session.json     the Rootline session record (status: running/completed/failed/aborted)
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

from rootline_common import timeutil
from rootline_common.errors import RootlineError
from rootline_common.platform import pid_alive
from rootline_common.session import close_stale

from .. import paths
from ..util import atomic_write_json, atomic_write_text, fmt, json_default, read_json
from .model import TestResult, Verdict

log = logging.getLogger(__name__)

CSV_COLUMNS = ["id", "name", "level", "limits", "measured", "verdict", "timestamp", "retest", "attempt", "group",
               "parent", "trigger", "reason", "duration_s", "simulated", "error_nature", "possible_cause",
               "rectification"]


def now_iso() -> str:
    """The time stored in run_state.json: ISO 8601 with the UTC offset."""
    return timeutil.iso(timeutil.now())


def close_if_crashed(run_dir: Path, reason: str = "EVAC closed during the run") -> bool:
    """A run whose session.json still says 'running' but whose process has gone (crash, kill, power
    cut) is ended as failed. Returns True when it was."""
    doc = read_json(Path(run_dir) / "session.json", {}) or {}
    if doc.get("status") != "running" or pid_alive(doc.get("pid")):
        return False
    try:
        return close_stale(run_dir, "failed", reason)
    except OSError:
        log.exception("could not close the stale session %s", run_dir)
        return False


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
            self.state["updated"] = now_iso()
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
    """Appends the bus's raw channels to files in the run folder (one handle each, opened with "a"
    on files of the run's own session folder). A write error is never silent [B3-001]: it is
    counted, logged, and the session is marked failed (``session.mark_failed``)."""
    FILES = {"uart": "uart.log", "ble": "ble.log", "ocpp": "ocpp.jsonl", "can": "can.log", "scope": "scope/measurements.jsonl",
             "alert": "events.jsonl", "log": "events.jsonl", "prompt": "events.jsonl", "result": "events.jsonl"}

    def __init__(self, run_dir: Path, bus: Any, session: Any = None) -> None:
        self.dir = Path(run_dir)
        self.bus = bus
        self.session = session
        self.write_errors = 0
        self.last_error: str | None = None
        self._fh: dict[str, Any] = {}
        self._lock = threading.Lock()
        bus.subscribe(self.on_event)

    def _failed(self, name: str, exc: OSError) -> None:
        """Called with the lock held."""
        self.write_errors += 1
        first = self.last_error is None
        self.last_error = f"{name}: {exc.strerror or exc}"
        fh = self._fh.pop(name, None)
        if fh is not None:
            try:
                fh.close()
            except OSError:
                pass  # reviewed: the handle is already broken; the error is counted and logged
        if first:
            log.error("LOGGING FAILED: %s in %s", self.last_error, self.dir)
            if self.session is not None:
                try:
                    self.session.mark_failed(f"raw log write error: {self.last_error}")
                except OSError as exc2:
                    log.error("could not record the failure in session.json: %s", exc2)

    def status(self) -> dict[str, Any]:
        return {"write_errors": self.write_errors, "last_error": self.last_error}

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
            except OSError as exc:
                self._failed(name, exc)

    def close(self) -> None:
        self.bus.unsubscribe(self.on_event)
        with self._lock:
            for name, fh in self._fh.items():
                try:
                    fh.close()
                except OSError as exc:
                    self.write_errors += 1
                    log.error("LOGGING FAILED: closing %s: %s", name, exc)
            self._fh.clear()


def list_runs(root: Path | None = None, *, running: Path | None = None) -> list[dict[str, Any]]:
    """Every run folder under {dataRoot}\\EVAC with its state (newest first). No data folder set: [].
    A run left 'running' by a process that has gone is ended as failed first (``running``: the
    folder of this app's own run, never touched)."""
    out: list[dict[str, Any]] = []
    try:
        base = Path(root) if root else paths.results_root()
    except RootlineError:
        return out
    if not base.exists():
        return out
    for state_file in base.glob("*/*/run_state.json"):
        st = read_json(state_file, {}) or {}
        d = state_file.parent
        if running is None or d.resolve() != Path(running).resolve():
            close_if_crashed(d)
        session = read_json(d / "session.json", {}) or {}
        res = read_json(d / "results.json", []) or []
        counts: dict[str, int] = {}
        latest: dict[str, str] = {}
        for r in res:
            latest[r.get("id", "") + ("@" + r["trigger"] if r.get("trigger") else "")] = r.get("verdict", "")
        for v in latest.values():
            counts[v] = counts.get(v, 0) + 1
        out.append({"dir": str(d.relative_to(base)).replace("\\", "/"), "variant": st.get("variant"),
                    "serial": st.get("serial"), "status": st.get("status"), "started": st.get("started"),
                    "session": session.get("status"), "start": session.get("start", ""),
                    "mode": st.get("mode"), "counts": counts, "planned": len(st.get("plan") or [])})
    out.sort(key=lambda x: x["start"] or x["started"] or "", reverse=True)
    return out
