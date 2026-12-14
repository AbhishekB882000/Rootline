"""One test session = one folder in the data root + session.json + an entry in sessions_index.json.

    with Session.start("THERMAL", "MW100-192-168-1-100") as s:
        with open(s.path(f"{s.stem}.csv"), "a", encoding="utf-8", buffering=1) as f: ...
    # leaving the block: completed; an exception: aborted

A session starts when logging/recording starts, not when the app opens (decision D6). The start
time is read ONCE and used for the folder, the file names and session.json [A3-004]."""
from __future__ import annotations

import contextlib
import datetime as _dt
import json
import logging
import os
import socket
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterator

from . import naming, paths, timeutil
from .platform import windows_user
from .version import APP_VERSION, git_describe

log = logging.getLogger("rootline.session")

INDEX_NAME = "sessions_index.json"
LOCK_TIMEOUT_S = 5.0
_thread_lock = threading.Lock()


def _atomic_write_json(path: Path, data: Any) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False, default=str)
        f.flush()
        os.fsync(f.fileno())
    for attempt in range(50):          # Windows: a reader holding the file makes replace fail briefly
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 49:
                raise
            time.sleep(0.02)


@contextlib.contextmanager
def _file_lock(lock_path: Path) -> Iterator[None]:
    """Cross-process lock on a .lock file (msvcrt on Windows, fcntl elsewhere), up to 5 s."""
    with _thread_lock:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        f = open(lock_path, "a+b")
        try:
            deadline = time.monotonic() + LOCK_TIMEOUT_S
            while True:
                try:
                    if sys.platform == "win32":
                        import msvcrt
                        f.seek(0)
                        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        raise TimeoutError(f"{lock_path} is locked by another program for more than "
                                           f"{LOCK_TIMEOUT_S:g} s") from None
                    time.sleep(0.05)
            try:
                yield
            finally:
                if sys.platform == "win32":
                    import msvcrt
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        finally:
            f.close()


def _read_index(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"schema": 1, "sessions": []}
    except ValueError:
        # Keep the damaged file for inspection and start a new index; the session folders
        # (with their own session.json) are the source of truth and are untouched.
        bad = path.with_name(f"{path.name}.corrupt-{int(time.time())}")
        os.replace(path, bad)
        log.error("sessions index was not valid JSON; kept as %s and started a new one", bad)
        return {"schema": 1, "sessions": []}
    if not isinstance(data, dict) or not isinstance(data.get("sessions"), list):
        return {"schema": 1, "sessions": []}
    return data


def update_index(root: Path, entry: dict[str, Any]) -> None:
    """Insert or update (by id) one entry in {root}\\sessions_index.json, under the file lock."""
    path = root / INDEX_NAME
    with _file_lock(root / f"{INDEX_NAME}.lock"):
        data = _read_index(path)
        for i, existing in enumerate(data["sessions"]):
            if existing.get("id") == entry["id"]:
                data["sessions"][i] = {**existing, **entry}
                break
        else:
            data["sessions"].append(entry)
        _atomic_write_json(path, data)


def close_stale(directory: os.PathLike[str] | str, status: str, reason: str) -> bool:
    """End a session that a dead process left 'running' (crash, kill, power cut): session.json and
    the index entry get ``status`` and ``reason``. Returns False when there is no session.json or
    the session had already ended. The tool's own data files are not touched."""
    folder = Path(directory)
    p = folder / "session.json"
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    if doc.get("status") != "running":
        return False
    doc.update(status=status, end=timeutil.iso(timeutil.now()), summary={"reason": reason})
    _atomic_write_json(p, doc)
    root = folder.parents[2]                                 # {root}\{TOOL}\{YYYY-MM}\{stem}
    keys = ("id", "tool", "device", "stem", "start", "end", "durationS", "status", "dir")
    update_index(root, {k: doc[k] for k in keys if k in doc})
    log.warning("session %s left running by a stopped process: marked %s (%s)", folder.name, status, reason)
    return True


def read_index(root: Path | None = None) -> list[dict[str, Any]]:
    root = root or paths.data_root()
    return list(_read_index(root / INDEX_NAME)["sessions"])


class Session:
    """Use ``Session.start(...)``; the constructor is internal."""

    def __init__(self, tool: str, device: str, root: Path, directory: Path, start_time: Any,
                 operator: str | None, meta: dict[str, Any] | None) -> None:
        self.tool = tool
        self.device = device
        self.root = root
        self.dir = directory
        self.stem = directory.name
        self.start_time = start_time
        self.id = uuid.uuid4().hex
        self._t0 = time.monotonic()
        self._lock = threading.Lock()
        self.status = "running"
        self.failure: str | None = None
        self.notes: dict[str, Any] = {}
        self.doc: dict[str, Any] = {
            "schema": 1, "id": self.id, "tool": tool, "device": device, "stem": self.stem,
            "start": timeutil.iso(start_time), "status": "running", "operator": operator or windows_user(),
            "host": socket.gethostname(), "windowsUser": windows_user(), "appVersion": APP_VERSION,
            "gitDescribe": git_describe(), "pid": os.getpid(), "dir": str(directory),
        }
        if meta:
            self.doc["meta"] = meta

    # ---------------------------------------------------------------- creation
    @classmethod
    def start(cls, tool_code: str, device: object, *, operator: str | None = None,
              meta: dict[str, Any] | None = None) -> "Session":
        """Read the clock once, check (and recreate) the data root, reserve the session folder,
        write session.json and add the run to sessions_index.json.
        Raises DataRootNotSet / DataRootUnavailable: nothing is written anywhere in that case."""
        start = timeutil.now()
        root = paths.ensure_data_root()
        stem = naming.session_stem(tool_code, device, start)
        directory = naming.unique(root / tool_code / f"{start:%Y-%m}" / stem, directory=True)
        s = cls(tool_code, naming.safe_part(device) or "NA", root, directory, start, operator, meta)
        s._write()
        update_index(root, s._index_entry())
        log.info("session started: %s", directory)
        return s

    @classmethod
    def reopen(cls, directory: os.PathLike[str] | str, reason: str) -> "Session":
        """Continue a session this tool started before, in the same folder (Load_Sim: a run that
        goes on after a crash, a power cut or a restart of the app). session.json is 'running'
        again, with this process's pid; the previous ending is kept in ``reopened[]``. The start
        time, id, notes and a recorded failure are kept. Raises OSError / ValueError (no readable
        session.json): the caller starts a new session instead."""
        folder = Path(directory)
        doc = json.loads((folder / "session.json").read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or not doc.get("id") or not doc.get("start") or not doc.get("tool"):
            raise ValueError(f"{folder / 'session.json'} is not a session")
        root = folder.parents[2]                                 # {root}\{TOOL}\{YYYY-MM}\{stem}
        start = _dt.datetime.fromisoformat(doc["start"])
        s = cls(doc["tool"], doc.get("device") or "NA", root, folder, start, doc.get("operator"), doc.get("meta"))
        now = timeutil.now()
        history = list(doc.get("reopened") or [])
        history.append({"at": timeutil.iso(now), "was": doc.get("status"), "end": doc.get("end"),
                        "reason": reason})
        s.id = doc["id"]
        s.doc = {k: v for k, v in doc.items() if k not in ("end", "durationS", "summary")}
        s.doc.update(status="running", pid=os.getpid(), dir=str(folder), reopened=history)
        s.failure = doc.get("failure")
        s.notes = dict(doc.get("notes") or {})
        s._t0 = time.monotonic() - max(0.0, (now - start).total_seconds())   # durationS from the first start
        s._write()
        update_index(root, s._index_entry())
        log.info("session reopened: %s (was %s; %s)", folder, doc.get("status"), reason)
        return s

    # ---------------------------------------------------------------- files
    def path(self, name: str) -> Path:
        """A path inside the session folder (sub-folders are created)."""
        p = self.dir / name
        if not p.resolve().is_relative_to(self.dir.resolve()):
            raise ValueError(f"{name!r} is outside the session folder")
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def main_file_stem(self) -> str:
        return self.stem

    # ---------------------------------------------------------------- state
    @property
    def finished(self) -> bool:
        return self.status != "running"

    def add_note(self, key: str, value: Any) -> None:
        with self._lock:
            self.notes[key] = value
            self.doc["notes"] = self.notes
            self._write()

    def mark_failed(self, reason: str) -> None:
        """Record a failure now (e.g. a log write error); the final status will be 'failed'."""
        with self._lock:
            if self.failure is None:
                self.failure = reason
                self.doc["failure"] = reason
                self._write()
                log.error("session %s marked failed: %s", self.stem, reason)

    def finish(self, status: str = "completed", summary: dict[str, Any] | None = None) -> None:
        if status == "completed" and self.failure:
            status = "failed"
        self._end(status, summary)

    def abort(self, reason: str) -> None:
        self._end("aborted", {"reason": reason})

    def _end(self, status: str, summary: dict[str, Any] | None) -> None:
        with self._lock:
            if self.finished:
                return
            end = timeutil.now()
            self.status = status
            self.doc.update(status=status, end=timeutil.iso(end),
                            durationS=round(time.monotonic() - self._t0, 3))
            if summary is not None:
                self.doc["summary"] = summary
            try:
                self._write()
                update_index(self.root, self._index_entry())
            except OSError as exc:      # the drive went away: the error is logged, not hidden
                log.error("could not record the end of session %s: %s", self.stem, exc)
                raise
        log.info("session %s: %s", self.stem, status)

    def _index_entry(self) -> dict[str, Any]:
        keys = ("id", "tool", "device", "stem", "start", "end", "durationS", "status", "dir")
        return {k: self.doc[k] for k in keys if k in self.doc}

    def _write(self) -> None:
        _atomic_write_json(self.dir / "session.json", self.doc)

    # ---------------------------------------------------------------- context manager
    def __enter__(self) -> "Session":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if exc_type is None:
            self.finish("completed")
        else:
            self.abort(f"{exc_type.__name__}: {exc}")
