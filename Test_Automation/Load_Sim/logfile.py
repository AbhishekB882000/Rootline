"""Log files for Load_Sim, in Load_Sim/logs/ (or the folder the operator picked):

  load_sim_YYYY-MM-DD_NNN.log   every line of the bus log: time, source, TX/RX, CAN id,
                                data bytes, plain-English reading -- INCLUDING the
                                keep-alive polls the screen hides by default.
  raw_COM17_YYYY-MM-DD_NNN.log  the USB-CAN Analyzer's raw serial bytes, both ways,
                                exactly as they crossed the USB cable (hex), before
                                any decoding. At most RAW_CAP_BYTES a day.

Long runs (48 h+, 2026-11-13 audit): one module polling writes ~2.5 kB/s, about
215 MB a day. So files are split into PART_BYTES parts (_001, _002, ...); when all
bus/raw logs together pass TOTAL_CAP_BYTES the oldest parts are deleted (never the
CSV data under logs/tests or logs/data); and writing pauses while the disk has less
than MIN_FREE_BYTES free. Only the current day's files stay open.

Files are appended to and flushed every line, so they survive a crash and can be
read while the app runs.
"""
from __future__ import annotations

import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, TextIO

LOG_DIR = Path(__file__).resolve().parent / "logs"
PART_BYTES = 100 * 1024 * 1024
RAW_CAP_BYTES = 50 * 1024 * 1024
TOTAL_CAP_BYTES = 3 * 1024 * 1024 * 1024
MIN_FREE_BYTES = 1024 * 1024 * 1024
HOUSEKEEP_EVERY_S = 60.0
BUS_LOG = "load_sim"
#: The only files the size cap may ever delete: this module's own part files.
OWN_PART = re.compile(r"^(load_sim|raw_[A-Za-z0-9]+)_\d{4}-\d{2}-\d{2}_\d{3}\.log$")

_lock = threading.Lock()
_open: Dict[str, Dict[str, Any]] = {}      # name -> {"date", "part", "f", "size", "day_bytes"}
_paused_low_disk = False
_next_housekeep = 0.0


def _stamp() -> str:
    t = time.time()
    return time.strftime("%H:%M:%S", time.localtime(t)) + f".{int(t * 1000) % 1000:03d}"


def _path(name: str, date: str, part: int) -> Path:
    return LOG_DIR / f"{name}_{date}_{part:03d}.log"


def _handle(name: str) -> Optional[Dict[str, Any]]:
    """The open file for `name` today, rolling to a new part / new day as needed."""
    date = time.strftime("%Y-%m-%d")
    h = _open.get(name)
    if h is not None and (h["date"] != date or h["size"] >= PART_BYTES):
        try:
            h["f"].close()
        except OSError:
            pass
        part = h["part"] + 1 if h["date"] == date else 1
        day_bytes = h["day_bytes"] if h["date"] == date else 0
        h = None
    else:
        part, day_bytes = 1, 0
    if h is None:
        try:
            LOG_DIR.mkdir(exist_ok=True)
            if name not in _open or _open[name]["date"] != date:   # first open today: continue the last part
                while _path(name, date, part + 1).exists():
                    part += 1
            p = _path(name, date, part)
            size = p.stat().st_size if p.exists() else 0
            if size >= PART_BYTES:
                part, size = part + 1, 0
                p = _path(name, date, part)
            f = open(p, "a", encoding="utf-8", buffering=1)
        except OSError:
            return None
        h = {"date": date, "part": part, "f": f, "size": size, "day_bytes": day_bytes + size}
        _open[name] = h
    return h


def _housekeep() -> None:
    """Every minute: the disk-space guard and the total-size cap."""
    global _paused_low_disk, _next_housekeep
    now = time.monotonic()
    if now < _next_housekeep:
        return
    _next_housekeep = now + HOUSEKEEP_EVERY_S
    try:
        LOG_DIR.mkdir(exist_ok=True)
        free = shutil.disk_usage(LOG_DIR).free
        was = _paused_low_disk
        _paused_low_disk = free < MIN_FREE_BYTES
        if _paused_low_disk and not was:
            _write_raw_line(BUS_LOG, f"{_stamp()}  --    --    log writing PAUSED: under "
                                     f"{MIN_FREE_BYTES // 1024 ** 3} GB free on the disk\n", force=True)
        # ONLY our own part files: never any other .log that happens to sit in the
        # folder the operator picked. (2026-11-13: a test's cap swept "*.log" and
        # deleted an older-format bench log; the pattern below can't match those.)
        files = sorted((p for p in LOG_DIR.glob("*.log") if p.is_file() and OWN_PART.match(p.name)),
                       key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in files)
        current = {str(Path(h["f"].name)) for h in _open.values()}
        for p in files:                         # oldest first; never the files being written
            if total <= TOTAL_CAP_BYTES:
                break
            if str(p) in current:
                continue
            size = p.stat().st_size
            p.unlink()
            total -= size
    except OSError:
        pass


def _write_raw_line(name: str, text: str, force: bool = False) -> None:
    if _paused_low_disk and not force:
        return
    h = _handle(name)
    if h is None:
        return
    try:
        h["f"].write(text)
        n = len(text.encode("utf-8"))
        h["size"] += n
        h["day_bytes"] += n
    except OSError:
        pass


def line(source: str, row: Dict[str, Any]) -> None:
    """One bus-log row -> load_sim_<date>_<part>.log."""
    text = (f"{_stamp()}  {source:<8} {row.get('dir', ''):<5} {row.get('id', ''):<8}  "
            f"{row.get('data', ''):<23}  {row.get('text', '')}\n")
    with _lock:
        _housekeep()
        _write_raw_line(BUS_LOG, text)


def raw(port: str, direction: str, data: bytes) -> None:
    """Raw serial bytes of a USB-CAN Analyzer -> raw_<port>_<date>_<part>.log."""
    name = "raw_" + "".join(c for c in str(port) if c.isalnum())
    with _lock:
        _housekeep()
        h = _handle(name)
        if h is None or h["day_bytes"] > RAW_CAP_BYTES:
            return
        text = f"{_stamp()}  {direction}  {data.hex(' ')}\n"
        if h["day_bytes"] + len(text) > RAW_CAP_BYTES:
            text = f"{_stamp()}  --  raw log reached {RAW_CAP_BYTES // 1048576} MB today; stopped\n"
        _write_raw_line(name, text)


def status() -> Dict[str, Any]:
    with _lock:
        return {"paused_low_disk": _paused_low_disk,
                "open": {k: str(Path(v["f"].name).name) for k, v in _open.items()}}


DEFAULT_DIR = LOG_DIR


def folder() -> str:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    return str(LOG_DIR)


def set_folder(path: str) -> str:
    """Point every log at `path` ('' = the default Load_Sim/logs). Creates it, proves
    it is writable, closes the files open in the old folder. Returns '' or why not."""
    global LOG_DIR, _next_housekeep
    new = Path(path).expanduser() if str(path).strip() else DEFAULT_DIR
    try:
        new.mkdir(parents=True, exist_ok=True)
        probe = new / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        return f"Can't write to {new}: {exc}"
    with _lock:
        for h in _open.values():
            try:
                h["f"].close()
            except OSError:
                pass
        _open.clear()
        LOG_DIR = new
        _next_housekeep = 0.0
    return ""


def sub(name: str) -> Path:
    """A subfolder of the current log folder (tests/, data/)."""
    p = LOG_DIR / name
    p.mkdir(parents=True, exist_ok=True)
    return p
