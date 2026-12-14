"""Runs BLE Command Function requests over the app's existing BLE link (no UI, no BLE stack).

The service gets three things from its owner: ``write(frame)`` (the existing transport),
a scheduler (Qt timers in the app, a fake clock in the tests) and the RX bytes / link
changes. One request runs at a time; a request is a generator of steps (send a frame,
pause, wait for a reboot), so multi-frame procedures read top to bottom.

Every frame becomes a log entry: OK, ECHO, REJECTED (FF), TIMEOUT, VERIFY PASS / FAIL or
ERROR (spec 8). After a frame that reboots the charger or its BLE module, the service waits
for the link to drop and come back before it sends anything else (spec 9).
"""
from __future__ import annotations

import datetime as _dt
from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol

from rootline_common import timeutil

from ..codec import from_hex_text
from . import codec, operations
from .registry import Command, Registry
from .settings import Settings


class Result(Enum):
    OK = "OK"
    ECHO = "ECHO"
    REJECTED = "REJECTED (FF)"
    TIMEOUT = "TIMEOUT"
    VERIFY_PASS = "VERIFY PASS"
    VERIFY_FAIL = "VERIFY FAIL"
    ERROR = "ERROR"

    @property
    def good(self) -> bool:
        return self in (Result.OK, Result.ECHO, Result.VERIFY_PASS)


@dataclass(frozen=True)
class LogEntry:
    time: _dt.datetime
    command_id: str
    op: str                          # GET / SET / ACTION / RAW
    tx: bytes
    rx: bytes | None
    decoded: str
    result: Result
    message: str = ""
    details: tuple[str, ...] = ()


@dataclass(frozen=True)
class Outcome:
    title: str
    result: Result
    text: str
    entries: tuple[LogEntry, ...] = ()
    data: Any = None


# ---- job steps ----------------------------------------------------------------

@dataclass(frozen=True)
class Send:
    frame: bytes
    long_reply: bool = False


@dataclass(frozen=True)
class Pause:
    seconds: float


@dataclass(frozen=True)
class AwaitReboot:
    pass


@dataclass(frozen=True)
class Reply:
    frame: bytes                      # what was sent
    data: bytes | None                # what came back (all bytes of a long reply)
    status: str                       # reply / timeout / mismatch / disconnected / send_failed
    message: str = ""


Job = Generator[Any, Any, Outcome]


class Timer(Protocol):
    def cancel(self) -> None: ...


class Scheduler(Protocol):
    def call_later(self, seconds: float, fn: Callable[[], None]) -> Timer: ...
    def now(self) -> float: ...


def _now() -> _dt.datetime:
    return timeutil.now()


# ---- classifying one exchange ----------------------------------------------------

def classify(command: Command | None, op: str, reply: Reply, registry: Registry | None = None) -> LogEntry:
    tx, rx = reply.frame, reply.data
    cid = command.id if command else f"0x{tx[2]:02X}" if len(tx) > 2 else "RAW"

    def entry(result: Result, decoded: str = "", message: str = "", details: tuple[str, ...] = ()) -> LogEntry:
        return LogEntry(_now(), cid, op, tx, rx, decoded, result, message, details)

    if reply.status == "timeout":
        return entry(Result.TIMEOUT, message=reply.message)
    if reply.status == "mismatch":
        return entry(Result.ERROR, message=reply.message)
    if reply.status != "reply" or rx is None:
        return entry(Result.ERROR, message=reply.message or reply.status)
    if codec.is_rejected(rx):
        return entry(Result.REJECTED, "Rejected", "The charger rejected the request (D4..D7 = FF FF FF FF).")
    if command is None and registry is not None and len(tx) >= 4:
        command = registry.by_code(tx[2], tx[3])
    if command is not None and command.echo_only:
        if rx[:codec.FRAME_LEN] == tx[:codec.FRAME_LEN]:
            return entry(Result.ECHO, "echo (no value: Echo only on SpinAir LC)")
        return entry(Result.ERROR, message="Echo-only command, but the reply is not an exact echo of the request.")
    if command is None:
        return entry(Result.OK, f"reply {codec.to_hex(rx[4:])}")
    sub = tx[3]
    if op == "GET" or (op == "RAW" and any(o.value == sub for o in command.get_options)):
        decoded = codec.decode_value(command, sub, rx)
        return entry(Result.OK, decoded.text, "" if decoded.confirmed else codec.UNCONFIRMED, decoded.details)
    if rx[:codec.FRAME_LEN] == tx[:codec.FRAME_LEN]:
        return entry(Result.OK, "echo")
    decoded = codec.decode_value(command, sub, rx)
    return entry(Result.OK, f"applied value: {decoded.text}", "The reply carries a value, not an echo.",
                 decoded.details)


# ---- the service --------------------------------------------------------------------

class CommandService:
    """States: idle, busy, waiting_reconnect."""

    def __init__(self, registry: Registry, write: Callable[[bytes], None], scheduler: Scheduler,
                 settings: Settings, *, on_log: Callable[[LogEntry], None] = lambda e: None,
                 on_finished: Callable[[Outcome], None] = lambda o: None,
                 on_state: Callable[[str], None] = lambda s: None,
                 blocker: Callable[[], str] = lambda: "") -> None:
        self.registry, self.settings = registry, settings
        self._write_fn, self._sched = write, scheduler
        self._on_log, self._on_finished, self._on_state, self._blocker = on_log, on_finished, on_state, blocker
        self.connected = False
        self.state = "idle"
        self.title = ""
        self._job: Job | None = None
        self._entries: list[LogEntry] = []
        self._pending: Send | None = None
        self._attempt = 0
        self._buffer = bytearray()
        self._mismatch: bytes | None = None
        self._timeout: Timer | None = None
        self._settle: Timer | None = None
        self._step_timer: Timer | None = None
        self._last_tx = -1e9
        self._link_dropped = False

    # ---- requests (return '' or why not) ----------------------------------------

    def blocker_text(self) -> str:
        if self.state == "waiting_reconnect":
            return "Waiting for the charger to reconnect after a reboot."
        if self.state != "idle":
            return f"Busy: {self.title}."
        if not self.connected:
            return "Not connected to a charger."
        return self._blocker()

    def run(self, title: str, job: Job) -> str:
        why = self.blocker_text()
        if why:
            job.close()
            return why
        self._job, self.title, self._entries = job, title, []
        self._set_state("busy")
        self._advance(None)
        return ""

    def get(self, command: Command, sub: int, request_data: bytes = bytes(4)) -> str:
        return self.run(f"GET {command.id}", self.job_get(command, sub, request_data))

    def send(self, command: Command | None, op: str, frames: Sequence[bytes], *, verify: bool = False,
             title: str = "") -> str:
        name = command.id if command else "raw frame"
        return self.run(title or f"{op}{' + Verify' if verify else ''} {name}",
                        self.job_send(command, op, list(frames), verify=verify))

    def cancel(self) -> None:
        if self._job is None:
            return
        self._entries.append(LogEntry(_now(), "-", "-", b"", None, "", Result.ERROR, "Cancelled by the operator."))
        self._end(Outcome(self.title, Result.ERROR, "Cancelled by the operator.", tuple(self._entries)))

    # ---- events from the link ---------------------------------------------------

    def on_rx(self, data: bytes) -> None:
        step = self._pending
        if step is None:
            return
        self._buffer.extend(data)
        response = self._drop_foreign(step)
        if (not step.long_reply and len(response) >= codec.FRAME_LEN
                and codec.header_matches(step.frame, response)):
            self._evaluate(final=False)
            return
        quiet = (self.settings.long_reply_quiet_ms if step.long_reply and codec.header_matches(step.frame, response)
                 else self.settings.rx_settle_ms)
        self._cancel("_settle")
        self._settle = self._sched.call_later(quiet / 1000, lambda: self._evaluate(final=False))

    def on_send_failed(self, message: str) -> None:
        if self._pending is not None:
            self._deliver(Reply(self._pending.frame, None, "send_failed", f"Send failed: {message}"))

    def on_link(self, connected: bool) -> None:
        was = self.connected
        self.connected = connected
        if not connected and was:
            self._link_dropped = True
            if self._pending is not None:
                self._deliver(Reply(self._pending.frame, None, "disconnected",
                                    "The link dropped before a reply arrived."))
        if connected and not was and self.state == "waiting_reconnect" and self._link_dropped:
            self._cancel("_step_timer")
            self._step_timer = self._sched.call_later(self.settings.reconnect_settle_s,
                                                      lambda: self._resume_after_reboot("reconnected"))

    def now(self) -> float:
        """The scheduler's clock (seconds), for timing a request."""
        return self._sched.now()

    @property
    def waiting_for_reconnect(self) -> bool:
        return self.state == "waiting_reconnect"

    # ---- jobs ---------------------------------------------------------------------

    def exchange(self, command: Command | None, op: str, frame: bytes, long_reply: bool | None = None
                 ) -> Generator[Any, Any, LogEntry]:
        """Send one frame and log the classified result (use with ``yield from``)."""
        long = long_reply if long_reply is not None else frame[2] in codec.LONG_REPLY_CODES
        reply = yield Send(frame, long)
        entry = classify(command, op, reply, self.registry)
        self._log(entry)
        return entry

    def job_get(self, command: Command, sub: int, request_data: bytes = bytes(4)) -> Job:
        subs = operations.ascii_get_subs(command)
        if subs:
            entries = []
            for s in subs:
                entry = yield from self.exchange(command, "GET", codec.get_frame(command.code, s))
                entries.append(entry)
                if not entry.result.good:
                    return self._outcome(entry.result, f"GET 0x{s:02X} failed: {entry.message or entry.result.value}")
            if all(e.result is Result.ECHO for e in entries):
                return self._outcome(Result.ECHO, "echo (Echo only on SpinAir LC)")
            text = codec.join_ascii([e.rx or b"" for e in entries])
            return self._outcome(Result.OK, f"{text!r} (from sub-indices {', '.join(f'0x{s:02X}' for s in subs)})",
                                 data=text)
        entry = yield from self.exchange(command, "GET", codec.get_frame(command.code, sub, request_data))
        return self._outcome(entry.result, entry.decoded or entry.message, data=entry)

    def job_send(self, command: Command | None, op: str, frames: list[bytes], *, verify: bool = False) -> Job:
        entry: LogEntry | None = None
        for frame in frames:
            entry = yield from self.exchange(command, op, frame)
            if not entry.result.good:
                break
        assert entry is not None
        if entry.result not in (Result.OK, Result.ECHO):
            # A frame that reboots may get no reply: the charger is already restarting.
            if not (entry.result in (Result.TIMEOUT, Result.ERROR) and operations.reboots(command, frames[-1])
                    and entry.tx == frames[-1]):
                return self._outcome(entry.result, entry.message or entry.decoded or entry.result.value)
        if operations.reboots(command, frames[-1]):
            how = yield AwaitReboot()
            text = ("Charger rebooted and reconnected." if how == "reconnected"
                    else "The link did not drop: the charger may not have rebooted.")
            return self._outcome(Result.OK, text)
        if command is None or op == "RAW":
            return self._outcome(entry.result, entry.decoded or entry.message)
        readback = verify or command.code in operations.CLAMPED_CODES
        if not readback:
            return self._outcome(entry.result, entry.decoded or entry.message)
        if command.echo_only:
            return self._outcome(Result.VERIFY_PASS if verify else Result.ECHO,
                                 "exact echo (Echo only: nothing is read back)")
        if operations.is_ascii_command(command):
            return (yield from self._verify_ascii(command, frames, verify))
        get_sub = operations.verify_sub(command, frames[-1][3])
        if get_sub is None:
            return self._outcome(entry.result, "No GET sub-index in the sheet to read the value back.")
        back = yield from self.exchange(command, "GET", codec.get_frame(command.code, get_sub))
        if not back.result.good:
            return self._outcome(Result.VERIFY_FAIL if verify else back.result,
                                 f"Read-back failed: {back.message or back.result.value}")
        same = back.rx is not None and back.rx[4:8] == frames[-1][4:8]
        applied = f"applied value {back.decoded}"
        if not verify:
            return self._outcome(Result.OK, applied + ("" if same else " (differs from what was sent: clamped "
                                                                       "or replaced by the default)"))
        return self._outcome(Result.VERIFY_PASS if same else Result.VERIFY_FAIL,
                             f"{applied}; sent {codec.to_hex(frames[-1][4:8])}, read {codec.to_hex(back.rx[4:8]) if back.rx else '-'}")

    def _verify_ascii(self, command: Command, frames: list[bytes], verify: bool) -> Job:
        sent = codec.join_ascii(frames if command.code not in (0xDD, 0xD9) else [])
        if command.code in (0xDD, 0xD9):
            data = b"".join(f[5:8] for f in frames if f[4] != 0xFF)
            sent = codec.printable(data.rstrip(b"\0"))
        subs = operations.ascii_get_subs(command)
        if not subs and command.get_options:
            subs = [command.get_options[0].value]
        if not subs:
            return self._outcome(Result.OK, "No GET sub-index in the sheet to read the value back.")
        replies = []
        for s in subs:
            back = yield from self.exchange(command, "GET", codec.get_frame(command.code, s), long_reply=len(subs) == 1)
            if not back.result.good:
                return self._outcome(Result.VERIFY_FAIL if verify else back.result,
                                     f"Read-back failed: {back.message or back.result.value}")
            replies.append(back.rx or b"")
        read = codec.join_ascii(replies)
        same = read == sent
        result = (Result.VERIFY_PASS if same else Result.VERIFY_FAIL) if verify else Result.OK
        return self._outcome(result, f"sent {sent!r}, read back {read!r}")

    def job_read_all(self, commands: Sequence[Command], title: str = "Read all") -> Job:
        results: dict[str, Any] = {}
        counts: dict[Result, int] = {}
        for command in commands:
            subs = operations.ascii_get_subs(command)
            options = [o.value for o in command.get_options][:4]   # e.g. 0x39 bits 0-31 and 32-63
            if subs:
                outcome = yield from self.job_get(command, subs[0])
                results[command.id] = {"value": outcome.text, "result": outcome.result.value}
                counts[outcome.result] = counts.get(outcome.result, 0) + 1
                continue
            for sub in options:
                entry = yield from self.exchange(command, "GET", codec.get_frame(command.code, sub))
                key = command.id if len(options) == 1 else f"{command.id} D3 0x{sub:02X}"
                results[key] = {"sub": f"0x{sub:02X}", "tx": codec.to_hex(entry.tx),
                                "rx": codec.to_hex(entry.rx) if entry.rx else None,
                                "value": entry.decoded, "result": entry.result.value}
                counts[entry.result] = counts.get(entry.result, 0) + 1
                if not self.connected:
                    return self._outcome(Result.ERROR, "The link dropped during the read.", data=results)
        summary = ", ".join(f"{n} {r.value}" for r, n in counts.items()) or "nothing to read"
        worst = Result.OK if set(counts) <= {Result.OK, Result.ECHO} else Result.ERROR
        return self._outcome(worst, f"{len(results)} read(s): {summary}", data=results)

    def _outcome(self, result: Result, text: str, data: Any = None) -> Outcome:
        return Outcome(self.title, result, text, tuple(self._entries), data)

    # ---- driver ---------------------------------------------------------------------

    def _advance(self, value: Any) -> None:
        job = self._job
        if job is None:
            return
        try:
            step = job.send(value)
        except StopIteration as stop:
            self._end(stop.value)
            return
        except Exception as exc:  # noqa: BLE001 - a bad input must not wedge the window
            self._end(Outcome(self.title, Result.ERROR, f"{type(exc).__name__}: {exc}", tuple(self._entries)))
            return
        if isinstance(step, Send):
            self._schedule_send(step)
        elif isinstance(step, Pause):
            self._step_timer = self._sched.call_later(step.seconds, lambda: self._advance(None))
        elif isinstance(step, AwaitReboot):
            self._await_reboot()
        else:
            self._end(Outcome(self.title, Result.ERROR, f"Unknown step {step!r}", tuple(self._entries)))

    def _schedule_send(self, step: Send) -> None:
        if not self.connected:
            self._later(lambda: self._advance(Reply(step.frame, None, "disconnected", "Not connected.")))
            return
        wait = self.settings.frame_gap_ms / 1000 - (self._sched.now() - self._last_tx)
        if wait > 0:
            self._step_timer = self._sched.call_later(wait, lambda: self._write(step, 0))
        else:
            self._write(step, 0)

    def _write(self, step: Send, attempt: int) -> None:
        if self._job is None:
            return
        self._pending, self._attempt = step, attempt
        self._buffer.clear()
        self._mismatch = None
        self._link_dropped = False
        self._last_tx = self._sched.now()
        self._timeout = self._sched.call_later(self.settings.response_timeout_ms / 1000, self._on_timeout)
        try:
            self._write_fn(step.frame)
        except Exception as exc:  # noqa: BLE001 - reported as the frame's result
            self._deliver(Reply(step.frame, None, "send_failed", f"Send failed: {exc}"))

    def _drop_foreign(self, step: Send) -> bytes:
        """Remove whole frames for other requests from the front of the buffer (they are noted as
        a mismatch, and the right reply may still follow); returns what is left, decoded."""
        while True:
            raw = bytes(self._buffer)
            response = from_hex_text(raw)
            if (len(response) >= codec.FRAME_LEN and response[:2] == codec.HEADER
                    and not codec.header_matches(step.frame, response)):
                self._mismatch = response[:codec.FRAME_LEN]
                rest = response[codec.FRAME_LEN:]
                self._buffer[:] = rest if response is raw or response == raw else rest.hex().upper().encode()
                continue
            return response

    def _evaluate(self, final: bool) -> None:
        step = self._pending
        if step is None or not self._buffer:
            return
        response = self._drop_foreign(step)
        if not response:
            return
        if response == codec.REJECTED_DATA:
            self._deliver(Reply(step.frame, response, "reply"))
        elif codec.header_matches(step.frame, response) and (len(response) >= codec.FRAME_LEN or step.long_reply or final):
            self._deliver(Reply(step.frame, response, "reply"))
        elif len(response) >= codec.FRAME_LEN or (final and response):
            self._mismatch = response                       # not ours: keep waiting for the right one
            self._buffer.clear()

    def _on_timeout(self) -> None:
        step = self._pending
        if step is None:
            return
        self._cancel("_settle")
        self._evaluate(final=True)
        if self._pending is None:
            return
        if self._attempt < self.settings.retries:
            self._write(step, self._attempt + 1)
            return
        if self._mismatch is not None:
            self._deliver(Reply(step.frame, self._mismatch, "mismatch",
                                f"Only a reply for another request arrived: {codec.to_hex(self._mismatch)}."))
        else:
            seconds = self.settings.response_timeout_ms / 1000
            self._deliver(Reply(step.frame, None, "timeout", f"No reply within {seconds:g} s."))

    def _deliver(self, reply: Reply) -> None:
        if self._pending is None:
            return
        self._pending = None
        self._cancel("_timeout")
        self._cancel("_settle")
        self._buffer.clear()
        self._later(lambda: self._advance(reply))

    def _await_reboot(self) -> None:
        self._set_state("waiting_reconnect")
        if self._link_dropped and not self.connected:
            return                                          # on_link(True) resumes
        self._step_timer = self._sched.call_later(self.settings.reboot_drop_grace_s, self._reboot_grace_over)

    def _reboot_grace_over(self) -> None:
        if self.state == "waiting_reconnect" and self.connected and not self._link_dropped:
            self._resume_after_reboot("no_drop")

    def _resume_after_reboot(self, how: str) -> None:
        if self.state != "waiting_reconnect":
            return
        self._set_state("busy")
        self._advance(how)

    def _end(self, outcome: Outcome) -> None:
        job, self._job = self._job, None
        self._pending = None
        for name in ("_timeout", "_settle", "_step_timer"):
            self._cancel(name)
        if job is not None:
            job.close()
        self._set_state("idle")
        self._on_finished(outcome)

    def _later(self, fn: Callable[[], None]) -> None:
        self._step_timer = self._sched.call_later(0, fn)

    def _cancel(self, name: str) -> None:
        timer = getattr(self, name)
        if timer is not None:
            timer.cancel()
            setattr(self, name, None)

    def _log(self, entry: LogEntry) -> None:
        self._entries.append(entry)
        self._on_log(entry)

    def _set_state(self, state: str) -> None:
        if state != self.state:
            self.state = state
            self._on_state(state)
