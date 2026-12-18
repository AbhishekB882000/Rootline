"""Firmware Brownout data (pure): sequence steps, results, events and the report snapshot."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

from ..firmware import FirmwareImage


class BrownoutState(Enum):
    IDLE = "Idle"
    READING_INITIAL_VERSION = "Reading initial version"
    WAITING_CONNECTION = "Waiting for connection"
    SENDING_FIRMWARE = "Sending firmware"
    WAITING_RECONNECT = "Waiting for reconnect"
    WAITING_VERSION = "Reading version"
    RETRY_FIRMWARE = "Retrying firmware"
    COMPLETED = "Completed"
    STOPPED = "Stopped"
    FAILED = "Failed"

    @property
    def running(self) -> bool:
        return self not in (BrownoutState.IDLE, BrownoutState.COMPLETED,
                            BrownoutState.STOPPED, BrownoutState.FAILED)


class EventType(Enum):
    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True)
class FirmwareStep:
    image: FirmwareImage
    expected_version: str
    ack: bool = True  # True: BLE OTA mode 1 (acked); False: mode 0 (no ack: CRC-16, NACK, resend)
    name: str = ""  # the operator's label for the file (Combined Software Update)

    @property
    def mechanism(self) -> str:
        return mechanism_label(self.ack)

    @property
    def label(self) -> str:
        """``name (file.bin)``, or the file name when no name was given."""
        return f"{self.name} ({self.image.name})" if self.name else self.image.name


def mechanism_label(ack: bool) -> str:
    return "ACK (mode 1)" if ack else "No-ACK (mode 0)"


@dataclass(frozen=True)
class HistoryEntry:
    """One flash-and-verify result for a firmware step (after its retries)."""

    cycle: int  # 1-based
    fw_index: int  # 0-based index in the configured sequence
    file_name: str
    expected: str
    actual: str
    passed: bool
    timestamp: datetime
    retries: int
    transfer_s: float  # duration of the last (successful or failed) transfer
    packet_retries: int = 0  # BLE packet resends over all transfers of this step

    @property
    def result(self) -> str:
        return "PASS" if self.passed else "FAIL"


@dataclass(frozen=True)
class EventEntry:
    timestamp: datetime
    type: EventType
    message: str


@dataclass(frozen=True)
class StepSummary:
    """A firmware step as recorded in the report (no image bytes)."""

    file_name: str
    path: str
    size: int
    crc32: int
    expected_version: str
    ack: bool = True
    name: str = ""

    @property
    def mechanism(self) -> str:
        return mechanism_label(self.ack)


@dataclass
class BrownoutReport:
    automation_name: str
    device: str
    start_time: datetime
    end_time: datetime
    cycle_count: int
    current_cycle: int
    steps: list[StepSummary]
    initial_version: str
    start_fw_index: int
    overall_result: str  # PASS | FAIL | STOPPED
    history: list[HistoryEntry] = field(default_factory=list)
    events: list[EventEntry] = field(default_factory=list)
    trace_path: str = ""  # per-run packet trace file (every TX / RX, full bytes)

    @property
    def packet_retries(self) -> int:
        return sum(entry.packet_retries for entry in self.history)

    @property
    def duration_s(self) -> float:
        return max(0.0, (self.end_time - self.start_time).total_seconds())

    @property
    def passed(self) -> int:
        return sum(entry.passed for entry in self.history)

    @property
    def failed(self) -> int:
        return sum(not entry.passed for entry in self.history)

    @property
    def retries(self) -> int:
        return sum(entry.retries for entry in self.history)

    @property
    def success_rate(self) -> float:
        total = len(self.history)
        return self.passed / total * 100 if total else 0.0


def normalize_version(text: str) -> str:
    """``V35.39.4.4`` / ``35.39.4.4 `` -> ``35.39.4.4`` for comparison."""
    text = text.strip()
    if text[:1] in ("V", "v"):
        text = text[1:]
    return text.strip()


def versions_match(expected: str, actual: str) -> bool:
    return bool(expected.strip()) and normalize_version(expected) == normalize_version(actual)


def rotation_start(initial_version: str, expected_versions: list[str]) -> int:
    """Index to start the sequence at, so the charger's current version isn't flashed first."""
    if not initial_version:
        return 0
    for index, expected in enumerate(expected_versions):
        if versions_match(expected, initial_version):
            return (index + 1) % len(expected_versions)
    return 0


def format_duration(seconds: float) -> str:
    seconds = max(0, round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes}m {secs}s"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"
