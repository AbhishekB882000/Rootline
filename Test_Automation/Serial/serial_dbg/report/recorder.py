"""Collect a logging session for its report (pure, no Qt).

Fed from the same pipeline as the dashboard while a log file is open: session notes
(connect, link lost, logging started/stopped), every line and every decoded block. A
block can be re-emitted when a cut line is joined back (same ``seq``), so blocks are
committed only when the next block of that name arrives, or when the session ends.

Nothing here judges the charger: no thresholds are defined, so the result only says
whether the capture itself was complete (no link loss, data gaps or malformed blocks).
"""
from __future__ import annotations

from dataclasses import dataclass, field, fields
from datetime import datetime
from pathlib import Path

from .. import config, params
from ..capture import raw_path_for
from ..decode.blocks import CALENDAR, Block, DecodeStats
from ..decode.framer import Line
from ..params import Param, Source

TONES = ("neutral", "info", "success", "warning", "danger")
EVENT_TONES = {"DERATE": "warning", "RECOVERY": "success"}
MAX_POINTS = 2000  # chart points kept per parameter (halved when full)
FIRST_BLOCK_FIELDS = 8  # fields quoted in the "first block" event

HEAP_FREE = Param("Free heap", (params.HEAP_FREE,), "B", 0)
HEAP_MIN_FREE = Param("Min ever free heap", (params.HEAP_MIN_FREE,), "B", 0)
# Rows of the measurement table, in order.
MEASURED: tuple[Param, ...] = (*params.TEMPERATURES, params.CURRENT, params.RATED, params.I_ALLOWED,
                               params.D30, params.S5, params.S20, params.N, params.LEAD5, params.LEAD20,
                               HEAP_FREE, HEAP_MIN_FREE)


@dataclass(frozen=True)
class Event:
    at: datetime
    text: str
    tone: str = "neutral"  # one of TONES


@dataclass
class Measure:
    param: Param
    count: int = 0
    total: float = 0.0
    low: tuple[datetime, float] | None = None
    high: tuple[datetime, float] | None = None
    last: tuple[datetime, float] | None = None
    points: list[tuple[datetime, float]] = field(default_factory=list)
    _stride: int = 1

    def add(self, at: datetime, value: float) -> None:
        self.count += 1
        self.total += value
        if self.low is None or value < self.low[1]:
            self.low = (at, value)
        if self.high is None or value > self.high[1]:
            self.high = (at, value)
        self.last = (at, value)
        if (self.count - 1) % self._stride == 0:
            self.points.append((at, value))
            if len(self.points) >= MAX_POINTS:  # long session: keep every other point
                self.points = self.points[::2]
                self._stride *= 2

    @property
    def average(self) -> float | None:
        return self.total / self.count if self.count else None


@dataclass
class DerateRow:
    at: datetime
    event: str
    step: str  # "30 → 29 A"
    values: dict[str, str]  # DERATE_COLUMNS key -> raw text


@dataclass
class FlagTrack:
    label: str
    source: Source
    first: str | None = None
    last: str | None = None
    changes: int = 0


@dataclass
class BlockCount:
    name: str
    count: int
    first: datetime
    last: datetime


@dataclass
class SessionReport:
    log_path: Path
    raw_path: Path
    port: str
    started: datetime
    ended: datetime
    lines: int
    incomplete_lines: int
    bytes_written: int
    stats: DecodeStats
    events: list[Event]
    omitted_events: int
    measures: list[Measure]
    derates: list[DerateRow]
    flags: list[FlagTrack]
    blocks: list[BlockCount]
    device_first: datetime | None
    device_last: datetime | None
    interruptions: int
    gaps: int
    longest_gap_s: float
    first_data: datetime | None
    last_data: datetime | None

    @property
    def duration_s(self) -> float:
        return max((self.ended - self.started).total_seconds(), 0.0)

    @property
    def derate_count(self) -> int:
        return sum(1 for row in self.derates if row.event == "DERATE")

    @property
    def recovery_count(self) -> int:
        return sum(1 for row in self.derates if row.event == "RECOVERY")

    @property
    def issues(self) -> list[str]:
        """Why the capture is not complete (empty when it is)."""
        found = []
        if self.lines == 0:
            found.append("no data was received while logging")
        if self.interruptions:
            found.append(f"serial link lost {self.interruptions}×")
        if self.gaps:
            found.append(f"{self.gaps} data gap(s) of {config.STALE_AFTER_S:g} s or more")
        if self.stats.malformed:
            found.append(f"{self.stats.malformed} malformed block(s)")
        if self.incomplete_lines:
            found.append(f"{self.incomplete_lines} incomplete line(s)")
        return found

    @property
    def result(self) -> tuple[str, str]:
        """(text, tone) of the capture result."""
        if self.lines == 0:
            return "NO DATA", "warning"
        return ("COMPLETE", "success") if not self.issues else ("COMPLETE WITH ISSUES", "warning")


class SessionRecorder:
    def __init__(self, log_path: Path, started: datetime, port: str, stats: DecodeStats) -> None:
        self.log_path = log_path
        self.started = started
        self.port = port
        self._events: list[Event] = []
        self._omitted = 0
        self._stats_offset = _scaled(stats, -1)  # count only what is decoded from now on
        self._pending: dict[str, Block] = {}
        self._seen: set[tuple[str, str]] = set()  # (block, field) received so far
        self._counts: dict[str, BlockCount] = {}
        self._measures = {p.label: Measure(p) for p in MEASURED}
        self._derates: list[DerateRow] = []
        self._flags = [FlagTrack(f.label, f.source) for f in (*params.ESTIMATION_FLAGS, *params.CALIBRATION_FLAGS)]
        self._device: list[datetime] = []
        self._lines = self._incomplete = 0
        self._last_line: datetime | None = None
        self._first_line: datetime | None = None
        self._gaps = 0
        self._longest_gap = 0.0
        self._interruptions = 0

    # ---- input ------------------------------------------------------------------

    def note(self, text: str, at: datetime, tone: str = "neutral") -> None:
        """A session event. A ``danger`` note is a link interruption (device lost)."""
        if tone == "danger":
            self._interruptions += 1
        self._add(at, text, tone)

    def line(self, line: Line) -> None:
        self._lines += 1
        if self._first_line is None:
            self._first_line = line.received
            self._add(line.received, "First data received from the device", "success")
        elif self._last_line is not None:
            gap = (line.received - self._last_line).total_seconds()
            if gap >= config.STALE_AFTER_S:
                self._gaps += 1
                self._longest_gap = max(self._longest_gap, gap)
                self._add(line.received, f"Data resumed after {duration_text(gap)} without packets "
                                         f"(last packet {self._last_line:%H:%M:%S})", "warning")
        if not line.complete:
            self._incomplete += 1
            self._add(line.received, f"Incomplete line (cut by a disconnect or too long): {_clip(line.text)}",
                      "warning")
        self._last_line = line.received

    def block(self, block: Block) -> None:
        pending = self._pending.get(block.name)
        if pending is not None and pending.seq != block.seq:
            self._commit(pending)
        self._pending[block.name] = block
        self._seen.update((block.name, key) for key, f in block.fields.items() if not f.unavailable)

    def decoder_reset(self, stats: DecodeStats) -> None:
        """The dashboard was reset (new decoder): keep what the old one counted."""
        self._stats_offset = _add(self._stats_offset, stats)

    def finish(self, ended: datetime, stats: DecodeStats, bytes_written: int) -> SessionReport:
        for block in sorted(self._pending.values(), key=lambda b: b.received):
            self._commit(block)
        self._pending.clear()
        events = sorted(self._events, key=lambda e: e.at)  # stable: same-time events keep their order
        return SessionReport(
            log_path=self.log_path, raw_path=raw_path_for(self.log_path), port=self.port,
            started=self.started, ended=ended, lines=self._lines, incomplete_lines=self._incomplete,
            bytes_written=bytes_written, stats=_add(self._stats_offset, stats), events=events,
            omitted_events=self._omitted, measures=list(self._measures.values()), derates=self._derates,
            flags=self._flags, blocks=sorted(self._counts.values(), key=lambda c: c.first),
            device_first=self._device[0] if self._device else None,
            device_last=self._device[-1] if self._device else None,
            interruptions=self._interruptions, gaps=self._gaps, longest_gap_s=self._longest_gap,
            first_data=self._first_line, last_data=self._last_line)

    # ---- blocks -----------------------------------------------------------------

    def _commit(self, block: Block) -> None:
        count = self._counts.get(block.name)
        if count is None:
            self._counts[block.name] = BlockCount(block.name, 1, block.received, block.received)
            if block.name != CALENDAR:
                quoted = ", ".join(f"{f.key}={f.raw}" for f in list(block.fields.values())[:FIRST_BLOCK_FIELDS])
                more = " …" if len(block.fields) > FIRST_BLOCK_FIELDS else ""
                self._add(block.received, f"First {block.name} block decoded: {quoted}{more}", "info")
        else:
            count.count += 1
            count.last = block.received
        if block.issues:
            self._add(block.received, f"{block.name} block malformed: {'; '.join(block.issues)}", "danger")
        if block.device_time is not None:
            self._device.append(block.device_time)
        if "event" in block.fields:
            self._derate(block)
        self._measure(block)
        self._track_flags(block)

    def _derate(self, block: Block) -> None:
        f = block.fields
        event = f["event"].raw
        unit = f" {f['step_unit'].raw}" if "step_unit" in f else ""
        step = f"{f['from'].raw} → {f['to'].raw}{unit}" if "from" in f and "to" in f else ""
        values = {key: f"{f[key].raw} {unit_}".rstrip() for _label, key, unit_ in params.DERATE_COLUMNS if key in f}
        self._derates.append(DerateRow(block.received, event, step, values))
        detail = ", ".join(f"{label} {values[key]}" for label, key, _unit in params.DERATE_COLUMNS if key in values)
        meaning = {"DERATE": "current limit lowered", "RECOVERY": "current limit raised"}.get(event, "event")
        self._add(block.received, f"{block.name} {event} {step} ({meaning}) - {detail}",
                  EVENT_TONES.get(event, "info"))

    def _measure(self, block: Block) -> None:
        for param in MEASURED:
            source = self._active_source(param)
            if source is None or source.block != block.name:
                continue
            f = block.fields.get(source.key)
            if f is None or f.number is None or f.unavailable:
                continue
            self._measures[param.label].add(block.received, f.number)

    def _active_source(self, param: Param) -> Source | None:
        """The source the dashboard would show: the first one that has sent a value for the field."""
        return next((s for s in param.sources if (s.block, s.key) in self._seen), None)

    def _track_flags(self, block: Block) -> None:
        for track in self._flags:
            if track.source.block != block.name or track.source.key not in block.fields:
                continue
            value = block.fields[track.source.key].raw
            if track.first is None:
                track.first = value
            elif value != track.last:
                track.changes += 1
                self._add(block.received, f"Flag {track.label} changed {track.last} → {value} "
                                          f"({track.source.label})", "info")
            track.last = value

    def _add(self, at: datetime, text: str, tone: str) -> None:
        if len(self._events) >= config.REPORT_MAX_EVENTS:
            self._omitted += 1
            return
        self._events.append(Event(at, text, tone))


def _scaled(stats: DecodeStats, factor: int) -> DecodeStats:
    return DecodeStats(**{f.name: getattr(stats, f.name) * factor for f in fields(DecodeStats)})


def _add(a: DecodeStats, b: DecodeStats) -> DecodeStats:
    return DecodeStats(**{f.name: getattr(a, f.name) + getattr(b, f.name) for f in fields(DecodeStats)})


def _clip(text: str, limit: int = 120) -> str:
    return text if len(text) <= limit else text[:limit] + " …"


def duration_text(seconds: float) -> str:
    """6h 10m 8s / 4m 2s / 42 s"""
    seconds = int(round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes}m {secs}s"
    return f"{minutes}m {secs}s" if minutes else f"{secs} s"
