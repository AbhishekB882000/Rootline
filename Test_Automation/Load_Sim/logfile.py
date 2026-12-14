"""Log files for Load_Sim, inside the current Rootline session folder [A3-002]:

  bus_NNN.log            every line of the bus log: time (ISO 8601 with UTC offset), source,
                         TX/RX, CAN id, data bytes, plain-English reading -- INCLUDING the
                         keep-alive polls the screen hides by default.
  raw_COM17_NNN.log      the USB-CAN Analyzer's raw serial bytes, both ways, exactly as they
                         crossed the USB cable (hex), before any decoding. At most RAW_CAP_BYTES
                         a day.
  events.log             starts, stops, alarms, exceptions, recovery attempts and resumes
                         (recovery.EventLog). Never deleted by the size cap.

The session starts at Connect, Start recording or a resumed run, and ends when Load_Sim is
idle again (load_sim.py). With no session nothing is written: the screen log still shows
everything, and app messages go to the app log (%LOCALAPPDATA%\\Rootline\\Logs\\LOAD-SIM.log).

Long runs (48 h+): one module polling writes ~2.5 kB/s, about 215 MB a day. So files are
split into PART_BYTES parts (_001, _002, ...); when the bus/raw logs of THIS session pass
TOTAL_CAP_BYTES its oldest parts are deleted, and each deletion is listed in session.json
``notes.rotatedOut`` [B3-002]. Other sessions and the CSV data are never touched. Writing
pauses while the disk has less than MIN_FREE_BYTES free.

A failed write is counted (``status()``: write_errors, last_error, since), logged, and marks
the session failed (first time only) [B3-001]. The file is then reopened at most once a
minute; lines in between are lost and counted. Files are appended to and flushed every line,
so they survive a crash and can be read while the app runs.
"""
from __future__ import annotations

import datetime as _dt
import logging
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from rootline_common import timeutil

log = logging.getLogger("load_sim.logfile")

PART_BYTES = 100 * 1024 * 1024
RAW_CAP_BYTES = 50 * 1024 * 1024
TOTAL_CAP_BYTES = 3 * 1024 * 1024 * 1024
MIN_FREE_BYTES = 1024 * 1024 * 1024
HOUSEKEEP_EVERY_S = 60.0
REOPEN_EVERY_S = 60.0
BUS_LOG = "bus"
EVENTS = "events"
#: The only files the size cap may ever delete: this module's own part files.
OWN_PART = re.compile(r"^(bus|raw_[A-Za-z0-9]+)_\d{3}\.log$")

_lock = threading.RLock()
_open: Dict[str, Dict[str, Any]] = {}      # name -> {"part", "f", "size", "day", "day_bytes"}
_retry_at: Dict[str, float] = {}           # name -> monotonic time of the next reopen attempt
_paused_low_disk = False
_next_housekeep = 0.0
_session: Any = None                       # the current rootline_common Session (dir, mark_failed, add_note)
LOG_DIR: Optional[Path] = None             # its folder; None = no session, nothing is written
_rotated: List[str] = []

_err_lock = threading.Lock()
_errors: Dict[str, Any] = {"count": 0, "last": None}
_failing: Dict[str, str] = {}              # what -> since (ISO): writes failing now


# ---- the session ---------------------------------------------------------------------------

def open_session(session: Any) -> None:
    """Every log goes into ``session.dir`` from now on (counters start again)."""
    global _session, LOG_DIR, _next_housekeep, _paused_low_disk
    with _lock:
        _close_all()
        _session, LOG_DIR = session, Path(session.dir)
        _rotated[:] = list((getattr(session, "notes", None) or {}).get("rotatedOut") or [])
        _next_housekeep, _paused_low_disk = 0.0, False
        _retry_at.clear()
    with _err_lock:
        _errors.update(count=0, last=None)
        _failing.clear()


def close_session() -> None:
    """Close the files; nothing is written until the next open_session()."""
    global _session, LOG_DIR
    with _lock:
        _close_all()
        _session, LOG_DIR = None, None


def session() -> Any:
    return _session


def _close_all() -> None:
    for name, h in list(_open.items()):
        try:
            h["f"].close()
        except OSError as exc:
            write_failed(f"{name} log", exc)
    _open.clear()


# ---- write errors [B3-001] -----------------------------------------------------------------

def write_failed(what: str, exc: BaseException) -> None:
    """A data or log write failed: counted, logged, and the session is marked failed (first time)."""
    reason = getattr(exc, "strerror", None) or str(exc) or exc.__class__.__name__
    with _err_lock:
        _errors["count"] += 1
        _errors["last"] = f"{what}: {reason}"
        first = what not in _failing
        if first:
            _failing[what] = timeutil.iso(timeutil.now())
        text = _errors["last"]
    log.error("LOGGING FAILED: %s", text)
    s = _session
    if first and s is not None:
        try:
            s.mark_failed(f"log write error: {text}")
        except OSError as exc2:             # session.json is on the same failing drive
            log.error("could not record the failure in session.json: %s", exc2)


def write_lost(what: str) -> None:
    """A line not written because ``what`` is still failing (between reopen attempts): counted."""
    with _err_lock:
        _errors["count"] += 1


def write_ok(what: str) -> None:
    with _err_lock:
        since = _failing.pop(what, None)
    if since is not None:
        log.warning("%s: writing again (failing since %s)", what, since)


# ---- files ---------------------------------------------------------------------------------

def _stamp() -> str:
    return timeutil.iso(timeutil.now())


def _path(name: str, part: int) -> Path:
    assert LOG_DIR is not None
    return LOG_DIR / ("events.log" if name == EVENTS else f"{name}_{part:03d}.log")


def _handle(name: str) -> Optional[Dict[str, Any]]:
    """The open file for `name`, rolling to a new part as needed. None: no session, or the file
    can't be opened now (counted; tried again after REOPEN_EVERY_S)."""
    if LOG_DIR is None:
        return None
    today = _dt.date.today().isoformat()
    h = _open.get(name)
    if h is not None and name != EVENTS and h["size"] >= PART_BYTES:
        try:
            h["f"].close()
        except OSError as exc:
            write_failed(f"{name} log", exc)
        part, day, day_bytes = h["part"] + 1, h["day"], h["day_bytes"]
        del _open[name]
        h = None
    elif h is None:
        part, day, day_bytes = 1, today, 0
    if h is None:
        if time.monotonic() < _retry_at.get(name, 0.0):
            write_lost(f"{name} log")
            return None
        try:
            if name != EVENTS:
                while _path(name, part + 1).exists():      # after a reopened session: go on after the last part
                    part += 1
            p = _path(name, part)
            size = p.stat().st_size if p.exists() else 0
            if name != EVENTS and size >= PART_BYTES:
                part, size = part + 1, 0
                p = _path(name, part)
            f = open(p, "a", encoding="utf-8", buffering=1)    # a file this session created
        except OSError as exc:
            _retry_at[name] = time.monotonic() + REOPEN_EVERY_S
            write_failed(f"{name} log", exc)
            return None
        _retry_at.pop(name, None)
        h = {"part": part, "f": f, "size": size, "day": day, "day_bytes": day_bytes}
        _open[name] = h
    if h["day"] != today:
        h["day"], h["day_bytes"] = today, 0
    return h


def _write(name: str, text: str, force: bool = False) -> None:
    if (_paused_low_disk and not force) or LOG_DIR is None:
        return
    h = _handle(name)
    if h is None:
        return
    try:
        h["f"].write(text)
    except OSError as exc:
        try:
            h["f"].close()
        except OSError:
            pass  # reviewed: the handle is already broken; the failure is counted just below
        _open.pop(name, None)
        _retry_at[name] = time.monotonic() + REOPEN_EVERY_S
        write_failed(f"{name} log", exc)
        return
    n = len(text.encode("utf-8"))
    h["size"] += n
    h["day_bytes"] += n
    write_ok(f"{name} log")


def _housekeep() -> None:
    """Every minute: the disk-space guard and the size cap of this session's bus/raw logs."""
    global _paused_low_disk, _next_housekeep
    now = time.monotonic()
    if now < _next_housekeep or LOG_DIR is None:
        return
    _next_housekeep = now + HOUSEKEEP_EVERY_S
    try:
        free = shutil.disk_usage(LOG_DIR).free
    except OSError as exc:
        log.warning("free space of %s unknown: %s", LOG_DIR, exc)
        return
    was = _paused_low_disk
    _paused_low_disk = free < MIN_FREE_BYTES
    if _paused_low_disk and not was:            # not written to the (full) disk: the app log and status()
        log.warning("log writing PAUSED: under %d GB free on the disk of %s", MIN_FREE_BYTES // 1024 ** 3, LOG_DIR)
    elif was and not _paused_low_disk:
        log.warning("log writing resumed: enough free space on the disk of %s", LOG_DIR)
    # ONLY this session's own part files: never any other file in the session or another session.
    try:
        files = sorted((p for p in LOG_DIR.iterdir() if p.is_file() and OWN_PART.match(p.name)),
                       key=lambda p: (p.stat().st_mtime, p.name))
        total = sum(p.stat().st_size for p in files)
    except OSError as exc:
        log.warning("size cap of %s not checked: %s", LOG_DIR, exc)
        return
    current = {Path(h["f"].name).name for h in _open.values()}
    removed: List[str] = []
    for p in files:                             # oldest first; never the files being written
        if total <= TOTAL_CAP_BYTES:
            break
        if p.name in current:
            continue
        try:
            size = p.stat().st_size
            p.unlink()
        except OSError as exc:
            log.warning("size cap: %s not deleted: %s", p, exc)
            continue
        total -= size
        removed.append(p.name)
    if removed:
        _rotated.extend(removed)
        log.info("size cap %d GB: deleted %s from %s", TOTAL_CAP_BYTES // 1024 ** 3, ", ".join(removed), LOG_DIR)
        s = _session
        if s is not None:
            try:
                s.add_note("rotatedOut", list(_rotated))
            except OSError as exc:
                write_failed("session.json", exc)


def line(source: str, row: Dict[str, Any]) -> None:
    """One bus-log row -> bus_<part>.log."""
    if LOG_DIR is None:
        return
    text = (f"{_stamp()}  {source:<8} {row.get('dir', ''):<5} {row.get('id', ''):<8}  "
            f"{row.get('data', ''):<23}  {row.get('text', '')}\n")
    with _lock:
        _housekeep()
        _write(BUS_LOG, text)


def raw(port: str, direction: str, data: bytes) -> None:
    """Raw serial bytes of a USB-CAN Analyzer -> raw_<port>_<part>.log."""
    if LOG_DIR is None:
        return
    name = "raw_" + "".join(c for c in str(port) if c.isalnum())
    with _lock:
        _housekeep()
        h = _handle(name)
        if h is None or h["day_bytes"] > RAW_CAP_BYTES:
            return
        text = f"{_stamp()}  {direction}  {data.hex(' ')}\n"
        if h["day_bytes"] + len(text) > RAW_CAP_BYTES:
            text = f"{_stamp()}  --  raw log reached {RAW_CAP_BYTES // 1048576} MB today; stopped\n"
        _write(name, text)


def event(text: str) -> bool:
    """One event-log entry -> events.log of the session. False when there is no session."""
    with _lock:
        if LOG_DIR is None:
            return False
        _write(EVENTS, text, force=True)        # small: written even while the disk is low
        return True


def status() -> Dict[str, Any]:
    with _lock:
        out: Dict[str, Any] = {"dir": str(LOG_DIR) if LOG_DIR is not None else "",
                               "paused_low_disk": _paused_low_disk, "rotated_out": len(_rotated),
                               "open": {k: Path(v["f"].name).name for k, v in _open.items()}}
    with _err_lock:
        out.update(write_errors=_errors["count"], last_error=_errors["last"],
                   since=min(_failing.values()) if _failing else None, failing=sorted(_failing))
    return out


def folder() -> Optional[Path]:
    """The current session folder, or None."""
    return LOG_DIR
