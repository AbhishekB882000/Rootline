"""BLE_APP requests as jobs for the shared CommandService engine (one request at a time).

``EngineerService`` is the BLE Command Function's service with one more exchange that logs
with the Engineer decoders. Jobs are generators (see command_function.service): they yield
``Send`` / ``Pause`` / ``AwaitReboot`` steps and return an ``Outcome`` whose ``data`` maps a
field key to a ``Value``.
"""
from __future__ import annotations

import datetime as _dt
from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass
from typing import Any

from rootline_common import timeutil

from ..command_function import codec as cf_codec
from ..command_function.registry import Registry
from ..command_function.service import AwaitReboot, CommandService, Job, LogEntry, Outcome, Pause, Result, Send
from . import decode
from .catalog import Field, frame

EMPTY_REGISTRY = Registry((), ())

#: Wi-Fi scan (md section 9): poll every this many seconds, at most this many polls.
SCAN_POLL_S = 1.0
SCAN_MAX_POLLS = 20
SCAN_MAX_APS = 10
SCAN_DONE_STATES = (2, 3)
#: Engineer reset reboots the charger (md section 11: 10AC3b0101000000).
REBOOT_CODES = frozenset((0x3B,))


@dataclass(frozen=True)
class Value:
    text: str
    rx: bytes | None
    result: Result
    details: tuple[str, ...] = ()
    confirmed: bool = True
    at: _dt.datetime | None = None


class EngineerService(CommandService):
    #: Called with (field key, Value) as each reply is decoded (the window updates its tables live).
    on_value: Callable[[str, Value], None] | None = None

    def transact(self, label: str, op: str, tx: bytes, decoder: str = "auto", long_reply: bool = False,
                 key: str = "") -> Generator[Any, Any, Value]:
        """Send one frame; log and return it decoded with an Engineer decoder."""
        reply = yield Send(tx, long_reply)
        rx = reply.data
        now = timeutil.now()

        def done(result: Result, text: str, message: str = "", details: tuple[str, ...] = (),
                 confirmed: bool = True) -> Value:
            self._log(LogEntry(now, label, op, tx, rx, text, result,
                               message or ("" if confirmed else "decoder not defined in the md: likely reading"),
                               details))
            value = Value(text, rx, result, details, confirmed, now)
            if key and self.on_value is not None and (op == "GET" or result.good):
                self.on_value(key, value)
            return value

        if reply.status != "reply" or rx is None:
            result = Result.TIMEOUT if reply.status == "timeout" else Result.ERROR
            return done(result, "", reply.message or reply.status)
        if cf_codec.is_rejected(rx):
            return done(Result.REJECTED, "Rejected", "The charger answered FF FF FF FF.")
        if op == "SET" and rx[:8] == tx[:8]:
            return done(Result.ECHO, "echo")
        sub = tx[3] if len(tx) > 3 else 0
        d = decode.decode(decoder, rx, sub)
        return done(Result.OK, d.text, details=d.details, confirmed=d.confirmed)


# ---- reading ---------------------------------------------------------------------------

def in_read_all(field: Field) -> bool:
    """Read all skips actions and long streams: E2 starts a Wi-Fi scan, 70/68 page through logs."""
    return field.readable and field.sub is not None and field.decoder not in ("wifi_scan", "stream")


def read_field(svc: EngineerService, f: Field) -> Generator[Any, Any, Value]:
    """GET one field. A bank string sends one GET per bank and joins the banks' text; a group
    reads each part with its own decoder and shows them together."""
    if f.parts:
        return (yield from read_group(svc, f))
    if not f.bank_subs:
        assert f.get_frame is not None
        return (yield from svc.transact(f.name, "GET", f.get_frame, f.decoder, f.long_reply, f.key))
    parts: list[Value] = []
    for tx in f.get_frames:
        part = yield from svc.transact(f"{f.name} [{tx[3]:02X}]", "GET", tx, f.decoder)
        parts.append(part)
        if not part.result.good:
            break
    bad = next((p for p in parts if not p.result.good), None)
    text = bank_text(parts)
    details = tuple(f"bank {tx[3]:02X}: {decode.printable(decode.payload(p.rx)) if p.rx else '-'!r}   "
                    f"RX {p.rx.hex(' ').upper() if p.rx else p.result.value}" for tx, p in zip(f.get_frames, parts))
    value = Value(repr(text) if bad is None else f"{bad.result.value} at bank {f.get_frames[len(parts) - 1][3]:02X}",
                  b"".join(p.rx or b"" for p in parts) or None, bad.result if bad else Result.OK,
                  details + (f"{len(text)} characters from {len(parts)} bank(s)",), True, parts[-1].at)
    if svc.on_value is not None:
        svc.on_value(f.key, value)
    return value


def read_group(svc: EngineerService, f: Field) -> Generator[Any, Any, Value]:
    parts: list[Value] = []
    labels: list[str] = []
    for label, part in zip(f.part_labels, f.parts):
        if part.get_frame is None:                       # SET-only part (appointment date / time bytes)
            continue
        parts.append((yield from svc.transact(f"{f.name} [{label}]", "GET", part.get_frame, part.decoder,
                                              part.long_reply, part.key)))     # part values kept too (SET, masks)
        labels.append(label)
        if not svc.connected:
            break
    pairs = list(zip(labels, parts))
    if f.join == "alarms":
        active = [v.text for _l, v in pairs if v.result.good and v.text != "no active alarm"]
        text = ", ".join(active) if active else "no active alarm"
        if any(not v.result.good for _l, v in pairs):
            text += "  (" + ", ".join(f"{l} {v.result.value}" for l, v in pairs if not v.result.good) + ")"
    elif f.join == "hex" and all(v.result.good and v.rx for _l, v in pairs):
        text = "".join(decode.payload(v.rx).hex().upper() for _l, v in pairs if v.rx)
    else:
        text = " · ".join(f"{l} {v.text if v.result.good else v.result.value}" for l, v in pairs)
    good = [v for v in parts if v.result.good]
    result = (Result.OK if len(good) == len(parts) else
              Result.ERROR if good else next((v.result for v in parts if not v.result.good), Result.ERROR))
    details = tuple(f"{l}: {v.text or v.result.value}   RX {v.rx.hex(' ').upper() if v.rx else '-'}" for l, v in pairs)
    value = Value(text, b"".join(v.rx or b"" for v in parts) or None, result, details,
                  all(v.confirmed for v in good), parts[-1].at if parts else None)
    if svc.on_value is not None:
        svc.on_value(f.key, value)
    return value


def job_read(svc: EngineerService, fields: Sequence[Field]) -> Job:
    values: dict[str, Value] = {}
    counts: dict[Result, int] = {}
    for f in fields:
        assert f.get_frame is not None and f.code is not None
        value = yield from read_field(svc, f)
        values[f.key] = value
        counts[value.result] = counts.get(value.result, 0) + 1
        if not svc.connected:
            return Outcome(svc.title, Result.ERROR, "The link dropped during the read.", tuple(svc._entries), values)
    summary = ", ".join(f"{n} {r.value}" for r, n in counts.items()) or "nothing to read"
    worst = Result.OK if set(counts) <= {Result.OK, Result.ECHO} else Result.ERROR
    if len(fields) == 1 and values:
        only = next(iter(values.values()))
        return Outcome(svc.title, only.result, only.text or summary, tuple(svc._entries), values)
    return Outcome(svc.title, worst, f"{len(values)} read(s): {summary}", tuple(svc._entries), values)


def bank_text(values: Sequence[Value | None]) -> str:
    """Serial / part banks 00, 10, 20, 30 joined (md section 3: convertHexToString, concat)."""
    return "".join(decode.printable(decode.payload(v.rx)) for v in values if v is not None and v.rx
                   and v.result.good)


def job_stream(svc: EngineerService, f: Field, request: bytes) -> Job:
    """Alarm / session log stream (70, 70/10, 68): D4..D7 carry the record request."""
    assert f.code is not None
    value = yield from svc.transact(f.name, "GET", frame(f.code, f.sub or 0, request.ljust(4, b"\0")[:4]),
                                    "stream", True, f.key)
    return Outcome(svc.title, value.result, value.text or value.result.value, tuple(svc._entries), {f.key: value})


# ---- writing ---------------------------------------------------------------------------

def job_write(svc: EngineerService, f: Field, frames: Sequence[bytes], verify: bool = True) -> Job:
    last: Value | None = None
    for tx in frames:
        last = yield from svc.transact(f.name, "SET", tx, f.decoder, f.long_reply)
        if not last.result.good:
            break
    assert last is not None
    reboots = f.code in REBOOT_CODES
    if reboots:
        if last.result.good or last.result in (Result.TIMEOUT, Result.ERROR):
            how = yield AwaitReboot()
            text = ("Charger rebooted and reconnected." if how == "reconnected"
                    else "The link did not drop: the charger may not have rebooted.")
            return Outcome(svc.title, Result.OK, text, tuple(svc._entries))
    if not last.result.good:
        return Outcome(svc.title, last.result, last.text or last.result.value, tuple(svc._entries))
    if not (verify and f.readable and f.sub is not None and f.get_frame is not None):
        return Outcome(svc.title, last.result, f"{len(frames)} frame(s) sent: {last.text}", tuple(svc._entries))
    back = yield from read_field(svc, f)
    if not back.result.good:
        return Outcome(svc.title, Result.VERIFY_FAIL, f"Read-back failed: {back.text or back.result.value}",
                       tuple(svc._entries), {f.key: back})
    return Outcome(svc.title, Result.OK, f"written; read back {back.text}", tuple(svc._entries), {f.key: back})


# ---- Wi-Fi scan (md section 9) ---------------------------------------------------------

@dataclass(frozen=True)
class AccessPoint:
    index: int
    ssid: str
    rx: bytes


def job_wifi_scan(svc: EngineerService, wait_s: float) -> Job:
    start = yield from svc.transact("Wi-Fi scan start", "GET", frame(0xE2, 0x00), "wifi_scan", True)
    if not start.result.good:
        return Outcome(svc.title, start.result, f"Scan start failed: {start.text or start.result.value}",
                       tuple(svc._entries))
    yield Pause(wait_s)
    state = count = 0
    for _ in range(SCAN_MAX_POLLS):
        poll = yield from svc.transact("Wi-Fi scan poll", "GET", frame(0xE2, 0xFF), "wifi_scan", True)
        if not poll.result.good or not poll.rx:
            return Outcome(svc.title, poll.result, f"Scan poll failed: {poll.text or poll.result.value}",
                           tuple(svc._entries))
        state, count = decode.scan_state(poll.rx)
        if state in SCAN_DONE_STATES:
            break
        yield Pause(SCAN_POLL_S)
    else:
        return Outcome(svc.title, Result.TIMEOUT, f"Scan not done after {SCAN_MAX_POLLS} polls (state {state}).",
                       tuple(svc._entries))
    aps: list[AccessPoint] = []
    for n in range(1, min(count, SCAN_MAX_APS) + 1):
        rec = yield from svc.transact(f"Wi-Fi AP {n}", "GET", frame(0xE2, n), "wifi_scan", True)
        if rec.result.good and rec.rx:
            aps.append(AccessPoint(n, decode.ssid_of(rec.rx), rec.rx))
    return Outcome(svc.title, Result.OK, f"{len(aps)} network(s) found (state {state}, count {count})",
                   tuple(svc._entries), aps)


def job_set_part(svc: EngineerService, group: Field, part: Field, frames: Sequence[bytes]) -> Job:
    """Write one part of a group row, then re-read the whole row."""
    written = yield from job_write(svc, part, frames, verify=False)
    if written.result not in (Result.OK, Result.ECHO) or not group.readable:
        return written
    value = yield from read_field(svc, group)
    return Outcome(svc.title, Result.OK if value.result.good else value.result,
                   f"{part.name} written; row now {value.text}", tuple(svc._entries), {group.key: value})


def job_then_read(svc: EngineerService, job: Job, group: Field) -> Job:
    """Run a write job, then re-read a group row so the table shows the new values."""
    outcome = yield from job
    if outcome.result not in (Result.OK, Result.ECHO) or not group.readable:
        return outcome
    value = yield from read_field(svc, group)
    return Outcome(svc.title, outcome.result, f"{outcome.text}; row now {value.text}", tuple(svc._entries),
                   {group.key: value})


def job_write_many(svc: EngineerService, items: Sequence[tuple[Field, Sequence[bytes]]], verify: bool = True) -> Job:
    """Write several fields in turn (alarm masks 50/00 + 50/10, a string over its banks)."""
    values: dict[str, Value] = {}
    texts = []
    outcome: Outcome | None = None
    for f, frames in items:
        outcome = yield from job_write(svc, f, frames, verify)
        if isinstance(outcome.data, dict):
            values.update(outcome.data)
        texts.append(f"{f.code_text}: {outcome.text}")
        if outcome.result not in (Result.OK, Result.ECHO):
            break
    assert outcome is not None
    return Outcome(svc.title, outcome.result, " · ".join(texts), tuple(svc._entries), values)
