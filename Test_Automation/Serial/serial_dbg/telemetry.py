"""Latest decoded blocks and the trend history of every numeric field (pure, no Qt)."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime

from .decode.blocks import Block, Field


@dataclass(frozen=True)
class Point:
    at: datetime
    value: float


EVENT_HISTORY = 200  # event blocks (e.g. TRACK_DERATE DERATE / RECOVERY) kept for the event table


class Telemetry:
    def __init__(self, history_points: int) -> None:
        self._max = history_points
        self.blocks: dict[str, Block] = {}  # latest block per name
        self.history: dict[str, deque[Point]] = {}  # "BLOCK.key" -> points
        self._last_seq: dict[str, int] = {}  # series -> seq of its newest point
        self.counts: dict[str, int] = {}  # blocks received per name
        self.events: deque[Block] = deque(maxlen=EVENT_HISTORY)  # blocks carrying an "event" field
        self.event_total = 0  # events ever received (the deque drops the oldest)
        self.last_packet: datetime | None = None
        self.revision = 0  # bumps on every change; views redraw when it moved

    def clear(self) -> None:
        self.blocks.clear()
        self.history.clear()
        self._last_seq.clear()
        self.counts.clear()
        self.events.clear()
        self.event_total = 0
        self.last_packet = None
        self.revision += 1

    def apply(self, block: Block) -> None:
        if self.blocks.get(block.name) is not block:
            self.counts[block.name] = self.counts.get(block.name, 0) + 1
            if "event" in block.fields:
                self.events.append(block)
                self.event_total += 1
        self.blocks[block.name] = block
        self.last_packet = max(self.last_packet or block.received, block.received)
        for key, f in block.fields.items():
            if f.number is None:
                continue
            series = f"{block.name}.{key}"
            points = self.history.setdefault(series, deque(maxlen=self._max))
            point = Point(block.received, f.number)
            if self._last_seq.get(series) == block.seq and points:
                points[-1] = point  # same block re-emitted (continuation): replace, don't duplicate
            else:
                points.append(point)
                self._last_seq[series] = block.seq
        self.revision += 1

    def field(self, block: str, key: str) -> Field | None:
        found = self.blocks.get(block)
        return found.fields.get(key) if found else None

    def series(self, block: str, key: str) -> deque[Point]:
        return self.history.get(f"{block}.{key}", deque())
