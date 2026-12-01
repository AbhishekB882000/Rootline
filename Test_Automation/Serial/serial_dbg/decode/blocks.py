"""Decode text lines into firmware blocks (the "Step 2" decoding).

Formats, from the firmware debug output::

    TRACK_TEMP :  ntc=35.4 Tavg=35.4 slp=-0.036 lead=-0.0 Tair=35.4 I=10.6 heat=4.5 Ttrk=46.5 Ttrk_f=47.0
    TRACK_TEMP : ntc=34.93 I_RPH=31.00 Rated=32.0 Ttrk=xx.xx Ttrk_f=84.03   (newer firmware)
    AMBIENT_EST :  ntc=35.44 mcu=51.39 I=10.6 idle=0.0 B=0.00(v0 x0) Braw=0.00(v0) ... valid=0 dflt=1 clamp=0
    LOCAL_TRACK_EST :  ntc=35.44 tavg=35.51 ... Ttrk_est=60.12 warmup=0 valid=0 ambcal=0 risecal=1 ambsus=0
    [RTOS HEAP]
      Total Heap : 268288 bytes (262 KB)
      Used Heap  : 155272 bytes (151 KB)
      Free Heap  : 113016 bytes (110 KB)
      Min Ever Free : 104384 bytes (101 KB)
    #exicom:[Calendar:  :  DATE:  02-11-2026  TIME:  10:53:45:230
    TRACK_DERATE : DERATE 30->29 A ntc=51.80 I_RPH=30.02 Rated=30.0 track=97.4 pred=98.2 band=95.0..100.0 I_allowed=29.9
    TRACK_DERATE : RECOVERY 29->30 A ntc=48.90 ... I_allowed=30.6

Any ``NAME : key=value ...`` line is decoded generically, so new blocks of that shape
need no code. Values are kept exactly as sent (``raw``); numbers are also parsed. An
``xx.xx`` value is the firmware's "not available" placeholder: no number, not malformed.

Firmware tasks print concurrently, so one line can be cut by another task's output:
``TRACK_TEMP : ... I=10.6 heat`` + the [RTOS HEAP] block + ``=4.5 Ttrk=46.5 Ttrk_f=47.0``.
A line that matches no rule but carries key=value data (or starts with ``=``) and arrives
soon after a key=value block is joined to that block, which is then re-emitted.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .framer import Line

HEAP = "RTOS_HEAP"
CALENDAR = "CALENDAR"

_UNAVAILABLE = re.compile(r"^[xX]+(?:\.[xX]+)?$")  # firmware placeholder, e.g. Ttrk=xx.xx
_KV_HEADER = re.compile(r"^\s*(?P<name>[A-Z][A-Z0-9_]*)\s*:\s*(?P<body>.*)$")
_TOKEN = re.compile(r"(?P<key>[A-Za-z_]\w*)=(?P<value>[^\s(]*)(?:\((?P<note>[^)]*)\))?")
# A key=value block body starts with a pair or an event ("DERATE 30->29 A"); a sentence that merely
# contains a pair ("BOOT: reset cause RSR=0x0", "MQTT: CONNACK received - ackFlags=0x00") is not a block.
_BODY_START = re.compile(r"^\s*(?:[A-Za-z_]\w*=|[A-Z][A-Z_]*\s+-?\d)")
# A continuation is a bare tail of key=value data, never a labelled line of another task.
_LABELLED = re.compile(r"[:#\[\]\"]|\bAT\+")
# "DERATE 30->29 A" at the start of a block body: event name, step from -> to, optional unit.
_EVENT = re.compile(r"^\s*(?P<event>[A-Z][A-Z_]*)\s+(?P<from>-?\d+(?:\.\d+)?)\s*->\s*(?P<to>-?\d+(?:\.\d+)?)"
                    r"(?:\s+(?P<unit>[A-Za-z%]+)(?=\s|$))?")
_RANGE = re.compile(r"^(-?\d+(?:\.\d+)?)\.\.(-?\d+(?:\.\d+)?)$")  # band=95.0..100.0
_HEAP_HEADER = re.compile(r"^\s*\[RTOS HEAP\]\s*$", re.IGNORECASE)
_HEAP_ITEM = re.compile(r"^\s*(?P<label>Total Heap|Used Heap|Free Heap|Min Ever Free)\s*:\s*(?P<bytes>\d+)\s*bytes",
                        re.IGNORECASE)
_HEAP_KEYS = {"total heap": "total", "used heap": "used", "free heap": "free", "min ever free": "min_ever_free"}
_CALENDAR = re.compile(r"#\w+:\[Calendar:.*?DATE:\s*(?P<date>\d{2}-\d{2}-\d{4})\s+TIME:\s*"
                       r"(?P<time>\d{1,2}:\d{2}:\d{2})(?::(?P<ms>\d{1,3}))?", re.IGNORECASE)


@dataclass(frozen=True)
class Field:
    key: str
    raw: str  # exactly as sent, e.g. "0.00(v0 x0)"
    number: float | None  # parsed value, None when not numeric

    @property
    def unavailable(self) -> bool:
        """The firmware sent its "no value" placeholder (``xx.xx``) instead of a number."""
        return bool(_UNAVAILABLE.match(self.raw))


@dataclass
class Block:
    name: str  # TRACK_TEMP, AMBIENT_EST, LOCAL_TRACK_EST, RTOS_HEAP, CALENDAR, ...
    seq: int  # unique per block instance; an update (continuation) keeps the same seq
    received: datetime
    fields: dict[str, Field] = field(default_factory=dict)
    source: list[str] = field(default_factory=list)  # the line(s) it was decoded from
    issues: list[str] = field(default_factory=list)  # why it is incomplete / malformed
    device_time: datetime | None = None  # CALENDAR only

    @property
    def complete(self) -> bool:
        return not self.issues

    def number(self, key: str) -> float | None:
        f = self.fields.get(key)
        return f.number if f else None


@dataclass
class DecodeStats:
    lines: int = 0
    blocks: int = 0
    continuations: int = 0  # cut lines that were joined back together
    unknown: int = 0  # lines matching no rule
    malformed: int = 0  # blocks with issues (truncated, bad values, cut lines)


def _number(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def parse_pairs(body: str) -> tuple[dict[str, Field], list[str]]:
    """``key=value(note)`` tokens of a line body, plus issues for anything left over.

    A leading event (``DERATE 30->29 A``) becomes ``event``, ``from``, ``to`` and ``step_unit``;
    a range value (``band=95.0..100.0``) also gets ``band_min`` / ``band_max``.
    """
    fields: dict[str, Field] = {}
    issues: list[str] = []
    gaps: list[str] = []
    end = 0
    event = _EVENT.match(body)
    if event:
        fields["event"] = Field("event", event.group("event"), None)
        for key in ("from", "to"):
            fields[key] = Field(key, event.group(key), _number(event.group(key)))
        if event.group("unit"):
            fields["step_unit"] = Field("step_unit", event.group("unit"), None)
        end = event.end()
    for match in _TOKEN.finditer(body, end):
        key, value, note = match.group("key"), match.group("value"), match.group("note")
        raw = value + (f"({note})" if note is not None else "")
        if not value:
            issues.append(f"{key} has no value")
        fields[key] = Field(key, raw, _number(value))
        span = _RANGE.match(value)
        if span:
            fields[f"{key}_min"] = Field(f"{key}_min", span.group(1), float(span.group(1)))
            fields[f"{key}_max"] = Field(f"{key}_max", span.group(2), float(span.group(2)))
        gaps.append(body[end:match.start()])
        end = match.end()
    gaps.append(body[end:])
    leftover = " ".join(gaps).split()
    if leftover:
        issues.append(f"unparsed text: {' '.join(leftover)}"
                      + (" (line cut short?)" if body.rstrip().endswith(leftover[-1]) else ""))
    return fields, issues


class BlockDecoder:
    def __init__(self, continuation_window_s: float) -> None:
        self._window = timedelta(seconds=continuation_window_s)
        self._seq = 0
        self._last_kv: tuple[Block, str] | None = None  # block + its raw body, for continuations
        self._heap: Block | None = None  # open [RTOS HEAP] block
        self.stats = DecodeStats()

    def feed(self, line: Line) -> list[Block]:
        """Blocks created or updated by this line (an updated block keeps its seq)."""
        self.stats.lines += 1
        text = line.text
        out: list[Block] = []

        if _HEAP_HEADER.match(text):
            self._close_heap()
            self._heap = self._new(HEAP, line)
            self._heap.issues.append("waiting for heap values")
            return [self._heap]
        item = _HEAP_ITEM.match(text)
        if item:
            return [self._heap_item(item, line)]

        calendar = _CALENDAR.search(text)
        if calendar:
            self._close_heap()
            return [self._calendar(calendar, line)]

        header = _KV_HEADER.match(text)
        if header and _BODY_START.match(header.group("body")) and _TOKEN.search(header.group("body")):
            self._close_heap()
            block = self._new(header.group("name"), line)
            body = header.group("body")
            block.fields, block.issues = parse_pairs(body)
            if not line.complete:
                block.issues.append("line ended without a terminator")
            self._last_kv = (block, body)
            self._count(block)
            out.append(block)
            return out

        joined = self._continuation(line)
        if joined is not None:
            return [joined]
        if text.strip():
            self.stats.unknown += 1
        return out

    # ---- rules ----------------------------------------------------------------

    def _new(self, name: str, line: Line) -> Block:
        self._seq += 1
        self.stats.blocks += 1
        return Block(name=name, seq=self._seq, received=line.received, source=[line.text])

    def _count(self, block: Block) -> None:
        if block.issues:
            self.stats.malformed += 1

    def _heap_item(self, item: re.Match[str], line: Line) -> Block:
        if self._heap is None:  # header lost (e.g. capture started mid-block)
            self._heap = self._new(HEAP, line)
            self._heap.source.clear()
        block = self._heap
        key = _HEAP_KEYS[item.group("label").lower()]
        block.fields[key] = Field(key, item.group("bytes"), float(item.group("bytes")))
        block.source.append(line.text)
        missing = [k for k in _HEAP_KEYS.values() if k not in block.fields]
        block.issues = [f"waiting for {', '.join(missing)}"] if missing else []
        if not missing:
            self._heap = None
        return block

    def _close_heap(self) -> None:
        """Another block started before the heap block was complete."""
        if self._heap is not None:
            missing = [k for k in _HEAP_KEYS.values() if k not in self._heap.fields]
            self._heap.issues = [f"incomplete: {', '.join(missing)} not received"]
            self.stats.malformed += 1
            self._heap = None

    def _calendar(self, match: re.Match[str], line: Line) -> Block:
        block = self._new(CALENDAR, line)
        date, clock, ms = match.group("date"), match.group("time"), match.group("ms")
        block.fields["date"] = Field("date", date, None)
        block.fields["time"] = Field("time", clock + (f":{ms}" if ms else ""), None)
        try:
            stamp = datetime.strptime(f"{date} {clock}", "%d-%m-%Y %H:%M:%S")
            block.device_time = stamp + timedelta(milliseconds=int(ms)) if ms else stamp
        except ValueError:
            block.issues.append(f"invalid date/time: {date} {clock}")
            self.stats.malformed += 1
        return block

    def _continuation(self, line: Line) -> Block | None:
        if self._last_kv is None:
            return None
        block, body = self._last_kv
        text = line.text
        if line.received - block.received > self._window:
            return None
        if not (text.lstrip().startswith("=") or (_TOKEN.search(text) and not _LABELLED.search(text))):
            return None
        body += text
        had_issues = bool(block.issues)
        block.fields, block.issues = parse_pairs(body)
        if not line.complete:
            block.issues.append("line ended without a terminator")
        block.source.append(text)
        self._last_kv = None  # one continuation per cut
        self.stats.continuations += 1
        if had_issues and not block.issues:
            self.stats.malformed -= 1
        elif block.issues and not had_issues:
            self.stats.malformed += 1
        return block
