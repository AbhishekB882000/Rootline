"""Executes one command at a time and pairs it with its response.

Flow: send frame -> collect RX bytes -> once the RX stream goes quiet, check
the header + function -> decode the payload with the command's metadata.
Non-matching responses are noted and ignored (the right one may still come);
the request ends on a match, timeout, send failure or disconnect.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from .. import config
from ..codec import from_hex_text, to_hex
from .model import ERROR_REPLY, FUNCTIONS, PREFIX_BYTES, CommandDefinition, function_by_code, function_label
from .parser import Match, ParseError, decode_payload, describe_mismatch, match_prefix, payload_of


class CommandStatus(Enum):
    OK = "OK"
    RECEIVED = "Received"  # matched, nothing to parse (Set ack, or no saved definition)
    TIMEOUT = "Timeout"
    MISMATCH = "Mismatched response"
    MALFORMED = "Malformed response"
    PARSE_ERROR = "Parse error"
    DEVICE_ERROR = "Device error"  # device replied FF FF FF FF
    SEND_FAILED = "Send failed"
    DISCONNECTED = "Disconnected"


@dataclass(frozen=True)
class CommandRequest:
    frame: bytes
    definition: CommandDefinition | None

    @property
    def function_code(self) -> int:
        return self.frame[PREFIX_BYTES - 1]

    @property
    def title(self) -> str:
        label = function_label(self.function_code)
        if self.definition is None:
            return f"{to_hex(self.frame[:PREFIX_BYTES])} ({label})"
        return f"{self.definition.name} ({label})"


@dataclass(frozen=True)
class CommandResult:
    request: CommandRequest
    status: CommandStatus
    response: bytes | None = None
    value: str = ""  # parsed value with unit
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.status in (CommandStatus.OK, CommandStatus.RECEIVED)

    def summary(self) -> str:
        name = self.request.definition.name if self.request.definition else self.request.title
        if self.status is CommandStatus.OK:
            return f"{name}: {self.value}"
        if self.message:
            return f"{self.request.title}: {self.status.value}. {self.message}"
        return f"{self.request.title}: {self.status.value}"


def find_definition(frame: bytes, commands: Sequence[CommandDefinition]) -> CommandDefinition | None:
    """Saved command for a frame: same header, preferring one whose function matches too
    (e.g. Alarms first 32 bits = Get, last 32 bits = Get Low share header 10AC39)."""
    header, code = frame[:PREFIX_BYTES - 1], frame[PREFIX_BYTES - 1]
    candidates = [c for c in commands if c.header_bytes == header]
    exact = next((c for c in candidates if FUNCTIONS.get(c.function) and FUNCTIONS[c.function].code == code), None)
    return exact or (candidates[0] if candidates else None)


class CommandRunner(QObject):
    busy_changed = Signal(bool)
    finished = Signal(object)  # CommandResult

    def __init__(self, send: Callable[[bytes], None], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._send = send
        self._pending: CommandRequest | None = None
        self._buffer = bytearray()
        self._last_issue: tuple[CommandStatus, str, bytes] | None = None

        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.setInterval(config.COMMAND_TIMEOUT_MS)
        self._timeout.timeout.connect(self._on_timeout)
        self._settle = QTimer(self)  # RX stream quiet -> evaluate what arrived
        self._settle.setSingleShot(True)
        self._settle.setInterval(config.RX_COALESCE_MS)
        self._settle.timeout.connect(self._evaluate)

    @property
    def busy(self) -> bool:
        return self._pending is not None

    # ---- requests -------------------------------------------------------------

    def execute(self, definition: CommandDefinition, function: str, payload: bytes = b"") -> bool:
        if function not in FUNCTIONS:
            return False
        if not payload and not FUNCTIONS[function].writes:
            payload = bytes(config.GET_DATA_PADDING)  # optional D4–D7 = 00 on reads
        return self._start(CommandRequest(definition.frame(function, payload), definition))

    def execute_frame(self, frame: bytes, commands: Sequence[CommandDefinition]) -> bool:
        """Send a manually entered frame; parse the reply if its header is a saved command."""
        if len(frame) < PREFIX_BYTES:
            return False
        return self._start(CommandRequest(frame, find_definition(frame, commands)))

    def _start(self, request: CommandRequest) -> bool:
        if self._pending is not None:
            return False
        self._pending = request
        self._buffer.clear()
        self._last_issue = None
        self.busy_changed.emit(True)
        self._timeout.start()
        self._send(request.frame)
        return True

    # ---- events ---------------------------------------------------------------

    @Slot(object, str)
    def on_rx(self, data: bytes, source: str) -> None:
        if self._pending is None or source != "RX":
            return
        self._buffer.extend(data)
        definition = self._pending.definition
        response = from_hex_text(bytes(self._buffer))
        # Fast path: a complete response of known length needs no settle delay.
        if (definition and definition.payload_length
                and len(response) >= PREFIX_BYTES + definition.payload_length
                and match_prefix(self._pending.frame, response) is Match.OK):
            self._settle.stop()
            self._evaluate()
        else:
            self._settle.start()

    @Slot(str)
    def on_send_failed(self, message: str) -> None:
        if self._pending is not None:
            self._finish(CommandStatus.SEND_FAILED, message=message)

    def on_disconnected(self) -> None:
        if self._pending is not None:
            self._finish(CommandStatus.DISCONNECTED, message="Connection closed before a response arrived.")

    @Slot()
    def _evaluate(self) -> None:
        request = self._pending
        if request is None or not self._buffer:
            return
        response = from_hex_text(bytes(self._buffer))
        self._buffer.clear()
        if response.startswith(ERROR_REPLY):  # bare error reply, no header echo
            self._finish(CommandStatus.DEVICE_ERROR, response,
                         message="Device rejected the command (FF FF FF FF).")
            return
        match = match_prefix(request.frame, response)
        if match is not Match.OK:
            status = CommandStatus.MALFORMED if match is Match.INCOMPLETE else CommandStatus.MISMATCH
            self._last_issue = (status, describe_mismatch(match, request.frame, response), response)
            return  # keep waiting: the matching response may still arrive

        definition = request.definition
        payload = payload_of(response)
        function = function_by_code(request.function_code)
        if payload == ERROR_REPLY:
            self._finish(CommandStatus.DEVICE_ERROR, response,
                         message="Device returned the error code FF FF FF FF.")
        elif definition is None:
            self._finish(CommandStatus.RECEIVED, response,
                         message=f"No saved command with header {to_hex(response[:PREFIX_BYTES - 1])}; "
                                 f"payload {to_hex(payload) or '(none)'}.")
        elif function is None or function[1].writes:
            # Write responses have no documented payload format; report it raw.
            self._finish(CommandStatus.RECEIVED, response,
                         message=f"Acknowledged; payload {to_hex(payload) or '(none)'}.")
        else:
            try:
                value = decode_payload(definition, payload)
            except (ParseError, ValueError) as exc:
                self._finish(CommandStatus.PARSE_ERROR, response, message=str(exc))
            else:
                self._finish(CommandStatus.OK, response, value=value)

    @Slot()
    def _on_timeout(self) -> None:
        if self._pending is None:
            return
        self._settle.stop()
        self._evaluate()  # bytes still settling
        if self._pending is None:
            return
        if self._last_issue:
            status, message, response = self._last_issue
            self._finish(status, response, message=message)
        else:
            seconds = config.COMMAND_TIMEOUT_MS / 1000
            self._finish(CommandStatus.TIMEOUT, message=f"No response within {seconds:g} s.")

    def _finish(self, status: CommandStatus, response: bytes | None = None,
                value: str = "", message: str = "") -> None:
        request = self._pending
        if request is None:
            return
        self._pending = None
        self._timeout.stop()
        self._settle.stop()
        self._buffer.clear()
        self.finished.emit(CommandResult(request, status, response, value, message))
        self.busy_changed.emit(False)
