"""Named serial commands, sent once or periodically. See MD_Files/COMMANDS.md."""
from __future__ import annotations

import threading
import uuid
from dataclasses import asdict, dataclass, field
from typing import Callable, Dict, List, Optional


@dataclass
class Command:
    name: str
    fmt: str = "HEX"
    data: str = ""
    interval: float = 0.0
    use_checksum: bool = False
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])

    def to_bytes(self) -> bytes:
        """Raises ValueError when the data isn't valid for its format."""
        if self.fmt == "HEX":
            try:
                payload = bytes.fromhex(self.data)
            except ValueError:
                raise ValueError("Data must be hex bytes, like AA BB CC") from None
        elif self.fmt == "ASCII":
            payload = self.data.encode("ascii", "replace")
        else:
            raise ValueError(f"Unknown format: {self.fmt}")
        if self.use_checksum:
            cs = sum(payload) & 0xFFFF
            payload += bytes([cs >> 8, cs & 0xFF])
        return payload

    def validate(self) -> None:
        if not self.name.strip():
            raise ValueError("Name is required")
        if self.interval < 0:
            raise ValueError("Interval can't be negative")
        if not self.to_bytes():
            raise ValueError("Data is empty")

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Command":
        """Raises ValueError when a field has the wrong type or the command isn't valid."""
        try:
            cmd = cls(
                name=str(d.get("name", "")),
                fmt=str(d.get("fmt", "HEX")),
                data=str(d.get("data", "")),
                interval=float(d.get("interval", 0) or 0),
                use_checksum=bool(d.get("use_checksum", False)),
                id=str(d.get("id") or uuid.uuid4().hex[:8]),
            )
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid command: {exc}") from exc
        cmd.validate()
        return cmd


class CommandScheduler:
    def __init__(
        self,
        send_fn: Callable[[bytes], bool],
        sent_callback: Optional[Callable[[str, bytes], None]] = None,
    ):
        self._send = send_fn
        self._sent_callback = sent_callback
        self._commands: Dict[str, Command] = {}
        self._timers: Dict[str, threading.Timer] = {}
        self._lock = threading.Lock()

    def get(self, cmd_id: str) -> Optional[Command]:
        with self._lock:
            return self._commands.get(cmd_id)

    def add(self, cmd: Command) -> str:
        with self._lock:
            self._commands[cmd.id] = cmd
        return cmd.id

    def remove(self, cmd_id: str) -> None:
        self.stop_periodic(cmd_id)
        with self._lock:
            self._commands.pop(cmd_id, None)

    def update(self, cmd: Command) -> None:
        running = self.is_periodic(cmd.id)
        self.stop_periodic(cmd.id)
        with self._lock:
            self._commands[cmd.id] = cmd
        if running:
            self.start_periodic(cmd.id)

    def send_once(self, cmd_id: str) -> bool:
        cmd = self.get(cmd_id)
        if cmd is None:
            return False
        payload = cmd.to_bytes()
        if not self._send(payload):
            return False
        if self._sent_callback:
            self._sent_callback(cmd.name, payload)
        return True

    def start_periodic(self, cmd_id: str) -> bool:
        cmd = self.get(cmd_id)
        if cmd is None or cmd.interval <= 0:
            return False
        with self._lock:
            if cmd_id in self._timers:
                return True
            self._schedule(cmd_id, cmd.interval)
        return True

    def stop_periodic(self, cmd_id: str) -> None:
        with self._lock:
            timer = self._timers.pop(cmd_id, None)
        if timer:
            timer.cancel()

    def stop_all(self) -> None:
        with self._lock:
            timers, self._timers = self._timers, {}
        for timer in timers.values():
            timer.cancel()

    def is_periodic(self, cmd_id: str) -> bool:
        with self._lock:
            return cmd_id in self._timers

    def to_list(self) -> List[dict]:
        with self._lock:
            return [cmd.to_dict() for cmd in self._commands.values()]

    def from_list(self, data: list) -> None:
        """Restore saved commands, skipping any that aren't valid any more."""
        self.stop_all()
        restored = {}
        for item in data or []:
            try:
                cmd = Command.from_dict(item)
            except (ValueError, AttributeError):
                continue
            restored[cmd.id] = cmd
        with self._lock:
            self._commands = restored

    def _schedule(self, cmd_id: str, interval: float) -> None:
        timer = threading.Timer(interval, self._fire, args=(cmd_id, interval))
        timer.name = f"timer-{cmd_id}"
        timer.daemon = True
        self._timers[cmd_id] = timer
        timer.start()

    def _fire(self, cmd_id: str, interval: float) -> None:
        self.send_once(cmd_id)
        with self._lock:
            if cmd_id in self._timers:
                self._schedule(cmd_id, interval)
