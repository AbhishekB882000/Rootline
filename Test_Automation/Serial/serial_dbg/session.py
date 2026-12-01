"""The receive pipeline: bytes -> capture + lines -> decoded blocks -> telemetry + messages.

Live serial data and log replays both enter through ``feed``. Views don't get a call per
line; they collect what changed with ``take_updates`` / ``take_messages`` on a timer, so a
fast stream is drawn in batches and the window stays responsive.
"""
from __future__ import annotations

from datetime import datetime

from . import config
from .capture import CaptureLog
from .decode.blocks import Block, BlockDecoder
from .decode.framer import Line, LineFramer
from .decode.messages import Message, MessageDecoder
from .report.recorder import SessionRecorder
from .telemetry import Telemetry


class Session:
    def __init__(self) -> None:
        self.framer = LineFramer(config.MAX_LINE_BYTES)
        self.decoder = BlockDecoder(config.CONTINUATION_WINDOW_S)
        self.messages = MessageDecoder()
        self.telemetry = Telemetry(config.HISTORY_POINTS)
        self.capture = CaptureLog()
        self.recorder: SessionRecorder | None = None  # set while logging: collects the session report
        self.rx_bytes = 0
        self._new_lines: list[Line] = []
        self._changed: dict[int, Block] = {}  # seq -> block, in arrival order
        self._changed_messages: dict[int, Message] = {}  # seq -> message, in first-change order

    def feed(self, data: bytes, received: datetime) -> None:
        """Received bytes. Raises CaptureError if the log file can't be written (data is still decoded)."""
        self.rx_bytes += len(data)
        error = None
        try:
            self.capture.write_raw(data)
        except OSError as exc:
            error = exc
        for line in self.framer.feed(data, received):
            error = self._line(line) or error
        if error is not None:
            raise error

    def end_of_stream(self, now: datetime) -> None:
        """The source stopped (disconnect, unplug, replay end): keep the unterminated rest."""
        rest = self.framer.flush(now)
        error = self._line(rest) if rest is not None else None
        self._collect(self.messages.flush())
        if error is not None:
            raise error

    def take_updates(self) -> tuple[list[Line], list[Block]]:
        lines, blocks = self._new_lines, list(self._changed.values())
        self._new_lines, self._changed = [], {}
        return lines, blocks

    def take_messages(self) -> list[Message]:
        """Decoded messages created or changed since the last call (conversations that went quiet are closed)."""
        self._collect(self.messages.poll())
        messages = list(self._changed_messages.values())
        self._changed_messages = {}
        return messages

    def reset(self) -> None:
        """Forget decoded values and history (the capture file and its report are untouched)."""
        if self.recorder is not None:
            self.recorder.decoder_reset(self.decoder.stats)
        self.framer = LineFramer(config.MAX_LINE_BYTES)
        self.decoder = BlockDecoder(config.CONTINUATION_WINDOW_S)
        self.messages = MessageDecoder()
        self.telemetry.clear()
        self.rx_bytes = 0
        self._new_lines, self._changed, self._changed_messages = [], {}, {}

    def _collect(self, messages: list[Message]) -> None:
        for message in messages:
            self._changed_messages.setdefault(message.seq, message)

    def _line(self, line: Line) -> OSError | None:
        error = None
        try:
            self.capture.write_line(line)
        except OSError as exc:
            error = exc
        self._new_lines.append(line)
        if self.recorder is not None:
            self.recorder.line(line)
        blocks = self.decoder.feed(line)
        for block in blocks:
            if self.recorder is not None:
                self.recorder.block(block)
            self.telemetry.apply(block)
            self._changed.pop(block.seq, None)
            self._changed[block.seq] = block
        self._collect(self.messages.feed(line, blocks))
        return error
