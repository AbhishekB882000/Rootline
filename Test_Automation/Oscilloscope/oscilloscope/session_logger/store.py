"""Persistent sessions (docs/SESSION_LOGGING_AND_REPORTS.md).

Layout: ``<session folder>/session.db`` (SQLite, WAL, ``synchronous=FULL``), ``waveforms/``,
``screenshots/``, ``reports/`` and ``session.lock`` while the session is open. The session folder is

- in the app (``rootline=True``): a Rootline session, ``{dataRoot}\\SCOPE\\<YYYY-MM>\\SCOPE_<model>-<serial>_
  <start>_UTC+HHMM\\`` with ``session.json`` (its notes hold the ``OSC-…`` session ID) and an entry in
  ``sessions_index.json`` [A1-002, D5];
- with an explicit root (tests, sessions saved before Rootline 1.0): ``<root>/<SESSION_ID>/``.

Both are found by session ID.

Every write is its own committed transaction, so a crash loses at most the write in progress. A
folder that still has ``session.lock`` at start-up (and isn't open in this process) is
*incomplete*: the user chooses :meth:`SessionStore.recover` (keep everything, status RECOVERED)
or :meth:`SessionStore.close_as_aborted`. Closed sessions are opened read-only.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from rootline_common import paths as rl_paths
from rootline_common.errors import DataRootNotSet
from rootline_common.session import Session as RootlineSession
from rootline_common.session import close_stale

from oscilloscope.drivers.errors import OscilloscopeError
from oscilloscope.models.instrument import InstrumentInfo
from oscilloscope.models.measurement import MeasurementResult
from oscilloscope.models.session import (
    ALLOWED_TRANSITIONS,
    SESSION_ID_RE,
    EventCategory,
    EventLevel,
    SessionOrigin,
    SessionStatus,
    iso,
    new_session_id,
    now,
)
from oscilloscope.models.settings import AcquisitionSettings, ChannelSettings, TimebaseSettings, TriggerSettings
from oscilloscope.models.test_result import TestResult
from oscilloscope.models.waveform import Waveform
from oscilloscope.session_logger.schema import DDL, SCHEMA_VERSION
from oscilloscope.waveform.storage import StoredWaveform

LOGGER = logging.getLogger(__name__)

DB_NAME = "session.db"
LOCK_NAME = "session.lock"
TOOL_CODE = "SCOPE"
# How an Oscilloscope session ends, as a Rootline status (and reason when not completed).
ROOTLINE_END = {"COMPLETED": ("completed", None), "STOPPED": ("aborted", "stopped before the end"),
                "ABORTED": ("aborted", "aborted"), "RECOVERED": ("aborted", "recovered after an interruption")}


class SessionError(OscilloscopeError):
    """Invalid session operation (unknown ID, closed session, illegal status change)."""


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@dataclass(frozen=True)
class SessionSummary:
    session_id: str
    status: str
    origin: str
    start: str
    end: str | None
    operator: str
    instrument: str
    tests: int
    passed: int
    failed: int
    incomplete: bool


class Session:
    """An open, writable session. Safe to use from several threads."""

    def __init__(self, store: SessionStore, session_id: str, folder: Path, conn: sqlite3.Connection,
                 status: SessionStatus, origin: SessionOrigin, rootline: RootlineSession | None = None) -> None:
        self._store = store
        self.session_id = session_id
        self.folder = folder
        self.rootline = rootline          # session.json + index, when the store is in Rootline mode
        self._conn: sqlite3.Connection | None = conn
        self._lock = threading.Lock()
        self._status = status
        self._origin = origin

    # ---- properties --------------------------------------------------------------------

    @property
    def status(self) -> SessionStatus:
        return self._status

    @property
    def origin(self) -> SessionOrigin:
        return self._origin

    @property
    def is_open(self) -> bool:
        return self._conn is not None

    @property
    def waveforms_dir(self) -> Path:
        return self.folder / "waveforms"

    @property
    def screenshots_dir(self) -> Path:
        return self.folder / "screenshots"

    @property
    def reports_dir(self) -> Path:
        return self.folder / "reports"

    # ---- writes ------------------------------------------------------------------------

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            if self._conn is None:
                raise SessionError(f"Session {self.session_id} is closed")
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def record_event(self, level: EventLevel, category: EventCategory, message: str,
                     data: dict[str, Any] | None = None, timestamp: datetime | None = None) -> None:
        """Append one event, committed immediately."""
        if not message:
            raise ValueError("an event needs a message")
        with self._write() as conn:
            conn.execute("INSERT INTO event (session_id, timestamp, level, category, message, data_json) "
                         "VALUES (?, ?, ?, ?, ?, ?)",
                         (self.session_id, iso(timestamp or now()), level.value, category.value, message,
                          json.dumps(data or {}, default=str, sort_keys=True)))

    def record_instrument(self, info: InstrumentInfo) -> None:
        with self._write() as conn:
            conn.execute("INSERT INTO instrument VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (self.session_id, iso(now()), info.manufacturer, info.model, info.serial, info.firmware,
                          info.interface, info.resource, int(info.simulated),
                          json.dumps(info.capabilities.to_dict(), sort_keys=True)))
        self._note_origin("SIMULATED" if info.simulated else "HARDWARE")

    def record_configuration(self, *, channel: ChannelSettings | None = None, timebase: TimebaseSettings | None = None,
                             trigger: TriggerSettings | None = None,
                             acquisition: AcquisitionSettings | None = None) -> None:
        """One row per configuration change (any of the four parts may be given)."""
        with self._write() as conn:
            conn.execute(
                "INSERT INTO configuration (session_id, timestamp, channel, v_div, offset, coupling, probe_atten, "
                "t_div, h_pos, trigger_json, sample_rate, record_length, acq_mode) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (self.session_id, iso(now()),
                 channel.channel if channel else None, channel.volts_per_div if channel else None,
                 channel.offset if channel else None, channel.coupling if channel else None,
                 channel.probe_atten if channel else None,
                 timebase.sec_per_div if timebase else None, timebase.position if timebase else None,
                 json.dumps(trigger.to_dict()) if trigger else None,
                 acquisition.sample_rate if acquisition else None,
                 acquisition.record_length if acquisition else None,
                 acquisition.mode if acquisition else None))

    def record_waveform(self, stored: StoredWaveform, waveform: Waveform) -> None:
        if stored.waveform_id != waveform.waveform_id:
            raise ValueError("stored file belongs to another waveform")
        try:
            rel = stored.path.resolve().relative_to(self.folder.resolve())
        except ValueError:
            raise SessionError(f"{stored.path} is outside session {self.session_id}") from None
        with self._write() as conn:
            conn.execute("INSERT INTO waveform VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (waveform.waveform_id, self.session_id, waveform.channel, rel.as_posix(), stored.sha256,
                          waveform.origin, iso(waveform.acquired_at)))
        self._note_origin("SIMULATED" if waveform.simulated else "HARDWARE")

    def record_result(self, result: TestResult, description: str = "") -> None:
        with self._write() as conn:
            conn.execute(
                "INSERT INTO test_result (session_id, test_id, name, description, clause, start, \"end\", expected, "
                "measured, unit, tolerance, status, limit_verified, origin, waveform_id, message) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (self.session_id, result.test_id, result.name, description, result.clause, iso(result.started_at),
                 iso(result.ended_at), result.expected, result.measured, result.unit, result.tolerance,
                 result.status.value, int(result.limit_verified), result.origin, result.waveform_id, result.message))
        self._note_origin("SIMULATED" if result.simulated else "HARDWARE")

    def record_measurement(self, measurement: MeasurementResult, test_id: str | None = None) -> None:
        with self._write() as conn:
            conn.execute("INSERT INTO measurement VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (self.session_id, test_id, measurement.name, measurement.channel, measurement.value,
                          measurement.unit, measurement.source.value, measurement.status.value, measurement.message))

    def _note_origin(self, origin: str) -> None:
        """A session that sees both hardware and simulated data becomes MIXED."""
        if self._origin.value == origin or self._origin is SessionOrigin.MIXED:
            return
        self._origin = SessionOrigin.MIXED
        with self._write() as conn:
            conn.execute("UPDATE session SET origin = ? WHERE id = ?", (self._origin.value, self.session_id))

    # ---- lifecycle ---------------------------------------------------------------------

    def set_status(self, status: SessionStatus) -> None:
        """Move along NEW → RUNNING ⇄ PAUSED → COMPLETED | STOPPED | ABORTED."""
        if status not in ALLOWED_TRANSITIONS[self._status]:
            raise SessionError(f"Session {self.session_id} can't go from {self._status.value} to {status.value}")
        with self._write() as conn:
            conn.execute("UPDATE session SET status = ?, \"end\" = ? WHERE id = ?",
                         (status.value, iso(now()) if status.is_final else None, self.session_id))
        self._status = status

    def close(self, status: SessionStatus = SessionStatus.COMPLETED) -> None:
        """Finish the session: final status, checkpoint, remove the lock. Idempotent once closed."""
        if self._conn is None:
            return
        if not status.is_final or status is SessionStatus.RECOVERED:
            raise SessionError("close with COMPLETED, STOPPED or ABORTED")
        if self._status is not status:
            self.set_status(status)
        with self._lock:
            assert self._conn is not None
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            self._conn.close()
            self._conn = None
        (self.folder / LOCK_NAME).unlink(missing_ok=True)
        self._store._forget(self.session_id)
        if self.rootline is not None:
            rl_status, reason = ROOTLINE_END[status.value]
            try:
                if rl_status == "completed":
                    self.rootline.finish("completed", {"oscStatus": status.value})
                else:
                    self.rootline.abort(reason or status.value)
            except OSError as exc:
                LOGGER.error("Session %s: session.json could not be updated: %s", self.session_id, exc)


class SessionReader:
    """Read-only view of a stored session (history, reports, comparison)."""

    def __init__(self, folder: Path, session_id: str | None = None) -> None:
        self.folder = folder
        self.session_id = session_id or folder.name       # Rootline folders are named by stem, not ID
        self._conn = _connect(folder / DB_NAME)
        self._conn.execute("PRAGMA query_only=ON")

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> SessionReader:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _rows(self, sql: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self._conn.execute(sql, (self.session_id,))]

    def session(self) -> dict[str, Any]:
        rows = self._rows("SELECT * FROM session WHERE id = ?")
        if not rows:
            raise SessionError(f"{self.session_id}: session row missing")
        return rows[0]

    def instruments(self) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM instrument WHERE session_id = ? ORDER BY recorded_at")

    def configurations(self) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM configuration WHERE session_id = ? ORDER BY timestamp")

    def results(self) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM test_result WHERE session_id = ? ORDER BY start")

    def measurements(self) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM measurement WHERE session_id = ?")

    def waveforms(self) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM waveform WHERE session_id = ? ORDER BY acquired_at")

    def events(self) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM event WHERE session_id = ? ORDER BY id")

    def waveform_path(self, waveform_id: str) -> tuple[Path, str]:
        """File path and recorded SHA-256 of a waveform in this session."""
        row = self._conn.execute("SELECT file_path, sha256 FROM waveform WHERE waveform_id = ? AND session_id = ?",
                                 (waveform_id, self.session_id)).fetchone()
        if row is None:
            raise SessionError(f"waveform {waveform_id} is not part of {self.session_id}")
        return self.folder / row["file_path"], row["sha256"]


def _rootline_session_id(folder: Path) -> str | None:
    """The OSC session ID recorded in a Rootline session folder's session.json (notes.sessionId)."""
    try:
        doc = json.loads((folder / "session.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    sid = doc.get("notes", {}).get("sessionId") if isinstance(doc, dict) else None
    return sid if isinstance(sid, str) and SESSION_ID_RE.match(sid) else None


class SessionStore:
    """All sessions under one root: the data folder's SCOPE folder (``rootline=True``) or ``root``."""

    def __init__(self, root: Path | None = None, *, rootline: bool = False) -> None:
        if root is None and not rootline:
            raise ValueError("give a root, or rootline=True")
        self._root = root
        self.rootline = rootline
        self._open: set[str] = set()
        self._open_lock = threading.Lock()

    @property
    def root(self) -> Path | None:
        """Where sessions are listed from. Rootline mode: {dataRoot}\\SCOPE, or None while no data folder is set."""
        if not self.rootline:
            return self._root
        try:
            return rl_paths.data_root() / TOOL_CODE
        except DataRootNotSet:
            return None

    def create(self, *, operator: str, app_version: str, module_version: str, origin: SessionOrigin,
               moment: datetime | None = None, device: str = "NA") -> Session:
        """Start a new session folder with its database and lock file. Rootline mode raises
        DataRootNotSet / DataRootUnavailable without writing anything when the data folder can't be used."""
        if not operator.strip():
            raise ValueError("operator name is required")
        rootline: RootlineSession | None = None
        if self.rootline:
            rootline = RootlineSession.start(TOOL_CODE, device, operator=operator.strip(),
                                             meta={"origin": origin.value})
            moment = moment or rootline.start_time          # one clock read for the folder and the ID
            session_id = new_session_id(moment)
            folder = rootline.dir
            rootline.add_note("sessionId", session_id)
        else:
            moment = moment or now()
            assert self._root is not None
            self._root.mkdir(parents=True, exist_ok=True)
            for _ in range(5):
                session_id = new_session_id(moment)
                folder = self._root / session_id
                try:
                    folder.mkdir()
                    break
                except FileExistsError:
                    continue
            else:
                raise SessionError("Could not allocate a unique session ID")
        for sub in ("waveforms", "screenshots", "reports"):
            (folder / sub).mkdir()
        (folder / LOCK_NAME).write_text(json.dumps({"pid": os.getpid(), "started": iso(moment)}), encoding="utf-8")
        conn = _connect(folder / DB_NAME)
        for statement in DDL:
            conn.execute(statement)
        conn.execute("INSERT INTO session VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?)",
                     (session_id, moment.date().isoformat(), iso(moment), operator.strip(), app_version,
                      module_version, SessionStatus.NEW.value, origin.value, SCHEMA_VERSION))
        with self._open_lock:
            self._open.add(session_id)
        LOGGER.info("Session %s created in %s", session_id, folder)
        return Session(self, session_id, folder, conn, SessionStatus.NEW, origin, rootline)

    def _forget(self, session_id: str) -> None:
        with self._open_lock:
            self._open.discard(session_id)

    def _folders(self) -> dict[str, Path]:
        """Session ID -> folder, for both layouts."""
        root = self.root
        if root is None or not root.is_dir():
            return {}
        found = {p.name: p for p in root.iterdir() if SESSION_ID_RE.match(p.name) and (p / DB_NAME).is_file()}
        for db in root.glob(f"*/*/{DB_NAME}"):              # Rootline: <YYYY-MM>/<stem>/session.db
            sid = _rootline_session_id(db.parent)
            if sid:
                found[sid] = db.parent
        return found

    def _folder(self, session_id: str) -> Path:
        if not SESSION_ID_RE.match(session_id):
            raise SessionError(f"Not a session ID: {session_id!r}")
        folder = self._folders().get(session_id)
        if folder is None:
            raise SessionError(f"Session {session_id} not found")
        return folder

    def session_ids(self) -> list[str]:
        """All stored sessions, newest first."""
        return sorted(self._folders(), reverse=True)

    def incomplete(self) -> list[str]:
        """Sessions left open by a crash (lock file present, not open in this process)."""
        with self._open_lock:
            open_here = set(self._open)
        folders = self._folders()
        return sorted((sid for sid, f in folders.items() if (f / LOCK_NAME).exists() and sid not in open_here),
                      reverse=True)

    def _finish_incomplete(self, session_id: str, status: SessionStatus, message: str) -> None:
        if session_id not in self.incomplete():
            raise SessionError(f"Session {session_id} is not an incomplete session")
        folder = self._folder(session_id)
        conn = _connect(folder / DB_NAME)
        try:
            stamp = iso(now())
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("UPDATE session SET status = ?, \"end\" = ? WHERE id = ?", (status.value, stamp, session_id))
            conn.execute("INSERT INTO event (session_id, timestamp, level, category, message, data_json) "
                         "VALUES (?, ?, ?, ?, ?, '{}')",
                         (session_id, stamp, EventLevel.WARNING.value, EventCategory.RECOVERY.value, message))
            conn.execute("COMMIT")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()
        (folder / LOCK_NAME).unlink(missing_ok=True)
        rl_status, reason = ROOTLINE_END[status.value]
        close_stale(folder, rl_status, reason or message)    # Rootline layout: session.json + index too

    def recover(self, session_id: str) -> None:
        """Keep everything written before the crash and mark the session RECOVERED."""
        self._finish_incomplete(session_id, SessionStatus.RECOVERED,
                                "Session recovered after an interruption; data up to the last committed event kept")

    def close_as_aborted(self, session_id: str) -> None:
        self._finish_incomplete(session_id, SessionStatus.ABORTED, "Incomplete session closed as aborted")

    def open_readonly(self, session_id: str) -> SessionReader:
        return SessionReader(self._folder(session_id), session_id)

    def summaries(self) -> list[SessionSummary]:
        """One line per session for the history table."""
        incomplete = set(self.incomplete())
        out: list[SessionSummary] = []
        for sid in self.session_ids():
            try:
                with self.open_readonly(sid) as reader:
                    s = reader.session()
                    inst = reader.instruments()
                    results = reader.results()
            except (sqlite3.Error, SessionError) as exc:
                LOGGER.warning("Session %s can't be read: %s", sid, exc)
                continue
            out.append(SessionSummary(
                session_id=sid, status=s["status"], origin=s["origin"], start=s["start"], end=s["end"],
                operator=s["operator"],
                instrument=f"{inst[-1]['manufacturer']} {inst[-1]['model']}" if inst else "",
                tests=len(results), passed=sum(r["status"] == "PASS" for r in results),
                failed=sum(r["status"] == "FAIL" for r in results), incomplete=sid in incomplete))
        return out
