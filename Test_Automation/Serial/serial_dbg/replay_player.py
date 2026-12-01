"""Plays a saved log back as if it were arriving on the port (same pipeline as live data)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from . import config
from .decode.replay import Chunk, read_log

MAX_GAP_S = 2.0  # long pauses in the log are shortened to this


class ReplayPlayer(QObject):
    data = Signal(bytes, object)  # chunk, datetime (now, so trends and staleness behave as live)
    progress = Signal(int, int)  # chunks played, total
    finished = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._chunks: list[Chunk] = []
        self._index = 0
        self.path: Path | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._step)

    @property
    def running(self) -> bool:
        return self._timer.isActive()

    def start(self, path: Path) -> int:
        """Start playing ``path``; returns the number of chunks. Raises OSError."""
        self.stop()
        self._chunks = read_log(path)
        self._index = 0
        self.path = path
        self._timer.start(0)
        return len(self._chunks)

    def stop(self) -> None:
        if self._timer.isActive():
            self._timer.stop()
            self.finished.emit()

    @Slot()
    def _step(self) -> None:
        if self._index >= len(self._chunks):
            self.finished.emit()
            return
        chunk = self._chunks[self._index]
        self._index += 1
        self.data.emit(chunk.data, datetime.now())
        self.progress.emit(self._index, len(self._chunks))
        if self._index >= len(self._chunks):
            self.finished.emit()
            return
        self._timer.start(int(self._delay_s(chunk, self._chunks[self._index]) * 1000))

    @staticmethod
    def _delay_s(current: Chunk, following: Chunk) -> float:
        step = 1.0 / config.REPLAY_LINES_PER_S
        if current.at and following.at:
            gap = (following.at - current.at).total_seconds()
            if gap > 0:
                return max(step, min(gap, MAX_GAP_S))
        return step
