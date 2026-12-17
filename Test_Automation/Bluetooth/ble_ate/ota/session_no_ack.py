"""BLE firmware update, mode 0 ("Software No Ack"): the update procedure (async, radio-agnostic).

Replaces the earlier no-ACK procedure (248-byte frames sent at a fixed gap, never resent).
Sources: New_No_Ack/App_Team_BLE_OTA_Spec.md section 6, BLE_OTA_MODE.pdf, and
4_Validation_Python_BLE_OTA_Guide.md section 5. The frames are in protocol_no_ack.py.

    1. MODE   10 AC E7 01 00 00 00 00   -> byte 7 must be 00; otherwise an update is still
                                           armed: wait 12 s and try again
    2. ARM    10 AC 41 01 00 00 00 00   -> echo; FF FF FF FF = busy: retry every 3 s, up to 60 s
    3. INIT   03 20 20                  -> 00 CC        each reply within 2 s, or the handshake
       FILE INFO 0B 00 21 .. size, CRC  -> 00 CC        restarts from 03 20 20
       READY  03 23 23                  -> 00 CC 03 40 40   (up to 3 attempts)
       BEGIN DATA CC 00 00 00 00        (no reply), then 200 ms
    4. DATA   LL LL 24 NN NN <payload> CC CC, back to back; one write with response at a time.
              A good packet gets no reply. 00 EE NN NN (NACK): go back to packet NN and resend
              from there (go-back-N). EE AA / EE EE: the charger aborted.
    5. VERIFY 03 25 25                  -> 24 24 24 pass (the charger reboots and installs)
                                           EE EE fail · 00 EE NN NN: resend from NN, then again
              No reply within 6 s: send it again, up to 4 times. A disconnect right after it
              most likely means the charger passed and is rebooting.

The session needs only an async ``write``, the notifications (``feed``, one reply each) and a
``link_lost()`` call, so the BLE controller owns the radio and this file stays testable. Every
TX / RX / NACK / failure is reported as a PacketEvent (``on_packet``); data events carry the
packet number as sent on the air (from 0, as in the charger's NACKs and serial log).

It shares nothing with the ACK procedure (session.py) except the trace event type.
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from . import protocol_no_ack as p0
from . import trace
from .trace import PacketEvent


class NoAckUpdateError(Exception):
    """The mode 0 update failed; the message is shown to the operator."""


# Plain-language causes, with the user messages of App_Team_BLE_OTA_Spec.md section 8.
CAUSES = {
    "NO_MODE_REPLY": ("the charger did not answer the mode command (10 AC E7) - mode 0 needs firmware "
                      "SD 35.32.10.2 / NAND 35.39.5.2 or later"),
    "MODE_LOCKED": ("the charger still has an armed update from an earlier attempt; it clears after a "
                    "10 s data abort or its 60 s watchdog"),
    "NO_ARM_REPLY": "the charger did not answer the arm command (10 AC 41 01)",
    "BUSY": "Charger is busy (charging). Stop charging and try again",
    "HANDSHAKE": "Could not start the update. Move closer to the charger and retry",
    "LINK_LOST": ("Connection lost during update. Retry: nothing was installed; wait "
                  f"{p0.DISCONNECT_RESTART_WAIT_S:g} s, reconnect and start again"),
    "EEAA": "Connection lost during update. Retry (the charger stored nothing for 10 s; nothing was installed)",
    "EEEE_DATA": ("Update file rejected by the charger during the transfer (a packet past the end of the "
                  "file, or a storage write error)"),
    "REJECTED": "Update file rejected by the charger (wrong file or file corrupted)",
    "SIZE_MISMATCH": "Update file size mismatch (the charger asked for a packet past the end): app bug, log it",
    "NO_END_REPLY": "the charger did not answer 03 25 25",
    "CANCELLED": "stopped by the operator; the charger aborts after 10 s and keeps its firmware",
    "WRITE_FAILED": "Windows could not write to the charger (BLE stack error or the link is going down)",
}

# Trace steps (App spec names in brackets).
MODE, ARM, INIT, FILE_INFO, READY, BEGIN, DATA, VERIFY = (
    "MODE", "ARM", "INIT", "FILE INFO", "READY", "BEGIN DATA", "DATA", "VERIFY")
# INIT [Start] 03 20 20 · FILE INFO [Size and CRC-32] 0B · READY 03 23 23 · BEGIN DATA CC 00 00 00 00
# VERIFY [End] 03 25 25: the name the trace and the brownout use for the final CRC check.


@dataclass(frozen=True)
class NoAckSettings:
    """App-side timing and retry rules; the defaults are the documented values (protocol_no_ack)."""

    reply_timeout_s: float = p0.REPLY_TIMEOUT_S
    mode_retry_s: float = p0.MODE_RETRY_S
    mode_lock_max_s: float = p0.MODE_LOCK_MAX_S
    arm_retry_s: float = p0.ARM_RETRY_S
    arm_wait_s: float = p0.ARM_WAIT_S
    handshake_timeout_s: float = p0.HANDSHAKE_TIMEOUT_S
    handshake_attempts: int = p0.HANDSHAKE_ATTEMPTS
    data_start_delay_s: float = p0.DATA_START_DELAY_S
    stale_nack_s: float = p0.STALE_NACK_S
    end_timeout_s: float = p0.END_TIMEOUT_S
    end_attempts: int = p0.END_ATTEMPTS
    write_timeout_s: float = p0.WRITE_TIMEOUT_S


@dataclass
class TransferStats:
    """What happened, for the log and for validation pass criteria."""

    total: int = 0
    payload: int = 0
    frames_sent: int = 0           # data frames written (including resends)
    write_errors: int = 0
    rewinds: int = 0               # go-back-N restarts
    nacks: list[tuple[float, int]] = field(default_factory=list)  # (s since data start, packet)
    stale_nacks: int = 0
    handshake_attempts: int = 0
    arm_refusals: int = 0
    mode_locked: int = 0
    end_attempts: int = 0
    outcome: str = ""              # PASS | PASS_NO_REPLY | FAIL_EE | NACK_PAST_END | DISCONNECTED | ...
    seconds: float = 0.0

    @property
    def extra_frames(self) -> int:
        return max(0, self.frames_sent - self.total)


Write = Callable[[bytes], Awaitable[None]]
Stage = Callable[[str], None]
Progress = Callable[[int, int], None]
Log = Callable[[str, str], None]
Packet = Callable[[PacketEvent], None]

_LINK_LOST = object()  # queued by link_lost() so a waiting step wakes at once

# End-phase outcomes (_end).
PASSED, PASSED_NO_REPLY, RESEND = "PASS", "PASS_NO_REPLY", "RESEND"


@dataclass(frozen=True)
class _Context:
    step: str
    packet: int | None = None
    offset: int | None = None
    attempt: int = 1


class NoAckUpdateSession:
    def __init__(self, image: bytes, write: Write, on_stage: Stage, on_progress: Progress, on_log: Log,
                 on_packet: Packet | None = None, *, payload: int, settings: NoAckSettings | None = None,
                 declared_size: int | None = None, declared_crc: int | None = None) -> None:
        """``payload``: bytes per packet for the whole transfer (``protocol_no_ack.payload_for_mtu``).
        ``declared_size`` / ``declared_crc``: send these in the 0B frame instead of the real values.
        Only for validation (guide section 6: a wrong CRC-32 makes the charger receive the whole
        file and then refuse it with EE EE, installing nothing)."""
        if not image:
            raise ValueError("The firmware image is empty.")
        if not p0.MIN_PAYLOAD <= payload <= p0.MAX_PAYLOAD:
            raise ValueError(f"The BLE link allows a {payload}-byte payload; mode 0 needs "
                             f"{p0.MIN_PAYLOAD}..{p0.MAX_PAYLOAD} (MTU of at least "
                             f"{p0.MIN_FRAME + p0.ATT_HEADER}). Reconnect and try again.")
        total = p0.packet_total(len(image), payload)
        if total > p0.MAX_PACKETS:
            raise ValueError(f"The image needs {total:,} packets of {payload} bytes; mode 0 numbers at most "
                             f"{p0.MAX_PACKETS:,}.")
        self._image = image
        self._payload = payload
        self._settings = settings or NoAckSettings()
        self._write = write
        self._on_stage = on_stage
        self._on_progress = on_progress
        self._log = on_log
        self._on_packet = on_packet
        self._size = declared_size if declared_size is not None else len(image)
        self._crc = declared_crc if declared_crc is not None else p0.file_crc32(image)
        self._rx: asyncio.Queue[object] = asyncio.Queue()
        self._link_lost = False
        self._ctx = _Context(MODE)
        self._data_t0 = 0.0
        self.stats = TransferStats(total=total, payload=payload)
        self.verifying = False  # after 03 25 25: a dropped link most likely means the charger passed
        self.failure_reported = False

    # ---- interface used by the BLE controller ----------------------------------

    @property
    def packet_count(self) -> int:
        return self.stats.total

    @property
    def payload(self) -> int:
        return self._payload

    @property
    def crc(self) -> int:
        return self._crc

    def feed(self, data: bytes) -> None:
        """One notification from the charger (call on the session's event loop)."""
        self._emit(trace.RX, data=data)
        self._rx.put_nowait(bytes(data))

    def link_lost(self) -> None:
        """The BLE link dropped (call on the session's event loop)."""
        self._link_lost = True
        self._rx.put_nowait(_LINK_LOST)

    def report_failure(self, message: str, cause: str = "") -> None:
        """Emit a FAIL event at the step in flight (once per session)."""
        if self.failure_reported:
            return
        self.failure_reported = True
        self._emit(trace.FAIL, note=f"{message.rstrip('.')} - cause: {cause}" if cause else message)

    async def run(self) -> bool:
        """Run the update. True: the charger replied 24 24 24 (file CRC-32 passed; it reboots and
        installs). False: the link dropped right after 03 25 25 with no reply - the charger most
        likely passed and is rebooting; confirm by reading the software version. Raises
        NoAckUpdateError on any failure (nothing is installed then)."""
        started = time.monotonic()
        try:
            await self._select_mode()
            await self._arm()
            await self._handshake()
            return await self._transfer()
        finally:
            self.stats.seconds = round(time.monotonic() - started, 1)

    # ---- steps ------------------------------------------------------------------

    async def _select_mode(self) -> None:
        s = self._settings
        self._on_stage("Selecting update mode 0…")
        deadline = time.monotonic() + s.mode_lock_max_s
        attempt = 0
        while True:
            attempt += 1
            reply = await self._request(p0.set_mode_frame(p0.MODE_0), _Context(MODE, attempt=attempt),
                                        lambda d: p0.is_settings_reply(d, p0.MODE_CMD, p0.SUB_SET),
                                        s.reply_timeout_s)
            if reply is None:
                raise self._fail(f"No reply to the mode command within {s.reply_timeout_s:g} s.",
                                 CAUSES["NO_MODE_REPLY"])
            mode = reply[7]
            if mode == p0.MODE_0:
                self._log("INFO", "Update mode 0 (packet number + CRC) is in force.")
                return
            self.stats.mode_locked += 1
            if time.monotonic() + s.mode_retry_s > deadline:
                raise self._fail(f"The charger kept update mode {mode} for {s.mode_lock_max_s:g} s.",
                                 CAUSES["MODE_LOCKED"])
            self._retry(f"mode reply byte 7 = {mode:02X}, not 00: an update is still armed; "
                        f"trying again in {s.mode_retry_s:g} s")
            self._log("WARNING", f"The charger still has an armed update (mode {mode}); trying again in "
                                 f"{s.mode_retry_s:g} s.")
            self._on_stage("Charger has an earlier update armed, waiting…")
            await asyncio.sleep(s.mode_retry_s)

    async def _arm(self) -> None:
        s = self._settings
        self._on_stage("Arming firmware update…")
        deadline = time.monotonic() + s.arm_wait_s
        attempt = 0
        while True:
            attempt += 1
            reply = await self._request(p0.ARM_FRAME, _Context(ARM, attempt=attempt),
                                        lambda d: p0.is_settings_reply(d, p0.ARM_CMD, p0.SUB_SET),
                                        s.reply_timeout_s)
            if reply is None:
                raise self._fail(f"No reply to the arm command within {s.reply_timeout_s:g} s.",
                                 CAUSES["NO_ARM_REPLY"])
            if reply[4:8] != p0.ARM_REFUSED:
                self._log("SUCCESS", "Charger armed for the firmware update.")
                return
            self.stats.arm_refusals += 1
            if time.monotonic() >= deadline:
                raise self._fail(f"The charger refused the update for {s.arm_wait_s:g} s (FF FF FF FF).",
                                 CAUSES["BUSY"])
            self._retry(f"arm refused (FF FF FF FF: charging, or booting for ~10 s); trying again in "
                        f"{s.arm_retry_s:g} s")
            self._on_stage("Charger busy, waiting…")
            await asyncio.sleep(s.arm_retry_s)

    async def _handshake(self) -> None:
        """03 20 20 -> 0B -> 03 23 23. A missing reply restarts from 03 20 20, which resets the
        charger to a clean start (never resend only the missing frame)."""
        s = self._settings
        self._on_stage("Preparing the charger…")
        self._log("INFO", f"Image: {len(self._image):,} bytes, CRC-32 0x{p0.file_crc32(self._image):08X} "
                          f"(padded to 4 with FF), {self.packet_count:,} packets of {self._payload} bytes.")
        if self._size != len(self._image) or self._crc != p0.file_crc32(self._image):
            self._log("WARNING", f"Validation: declaring size {self._size:,} and CRC-32 0x{self._crc:08X} "
                                 "in the 0B frame instead of the real values.")
        steps = ((INIT, p0.INIT, p0.is_ack), (FILE_INFO, p0.size_frame(self._size, self._crc), p0.is_ack),
                 (READY, p0.READY, p0.is_ready))
        for attempt in range(1, s.handshake_attempts + 1):
            self.stats.handshake_attempts = attempt
            self._drain()  # replies left from an earlier attempt would be matched to this one
            for step, frame, match in steps:
                reply = await self._request(frame, _Context(step, attempt=attempt), match, s.handshake_timeout_s,
                                            write_errors_are_misses=True)
                if reply is None:
                    if attempt < s.handshake_attempts:
                        self._retry(f"no reply to {step} within {s.handshake_timeout_s:g} s; restarting the "
                                    f"handshake from 03 20 20 ({attempt}/{s.handshake_attempts - 1})")
                    break
            else:
                await self._tx(p0.BEGIN_DATA, _Context(BEGIN))
                await asyncio.sleep(s.data_start_delay_s)
                return
        raise self._fail(f"The handshake failed {s.handshake_attempts} times.", CAUSES["HANDSHAKE"])

    async def _transfer(self) -> bool:
        """Stream with go-back-N, then 03 25 25; NACKs at the end send it back to streaming."""
        st, s = self.stats, self._settings
        self._on_stage("Sending firmware…")
        self._data_t0 = time.monotonic()
        nxt = 0
        rewound_to, rewound_at = -1, 0.0
        self._progress(0)
        while True:
            # Act on everything the charger said so far (App spec 6.4) ...
            for d in self._poll():
                if p0.is_nack(d):
                    n = p0.nack_number(d)
                    self._note_nack(n)
                    if n >= st.total:
                        raise self._nack_past_end(n)
                    if n == rewound_to and time.monotonic() - rewound_at < s.stale_nack_s:
                        st.stale_nacks += 1
                        self._info(f"NACK {n} ignored: sent before the resend from {n} arrived "
                                   f"(stale, < {s.stale_nack_s * 1000:g} ms)")
                    elif n < nxt:
                        self._rewind(n, nxt)
                        nxt, rewound_to, rewound_at = n, n, time.monotonic()
                        self._progress(nxt)
                    else:
                        self._info(f"NACK {n}: packet {n} is next anyway")
                elif p0.is_fail(d):
                    raise self._charger_failed(d, CAUSES["EEEE_DATA"] if d == p0.FAIL_ERROR else CAUSES["EEAA"])
                else:
                    self._info(f"{d.hex(' ').upper()}: not a mode 0 reply - ignored")
            if self._link_lost:
                raise self._lost()
            # ... then send the next packet, or end the transfer once every packet is out.
            if nxt < st.total:
                await self._send_packet(nxt)
                nxt += 1
                self._progress(nxt)
                continue
            outcome, resend_from = await self._end(rewound_to, rewound_at)
            if outcome != RESEND:
                return outcome == PASSED
            nxt, rewound_to, rewound_at = resend_from, resend_from, time.monotonic()
            self._progress(nxt)
            self._on_stage("Sending firmware…")

    async def _send_packet(self, n: int) -> None:
        offset = n * self._payload
        frame = p0.data_packet(n, self._image[offset:offset + self._payload])  # same bytes on every resend
        ctx = _Context(DATA, n, offset)
        try:
            await self._tx(frame, ctx)
        except Exception as exc:  # noqa: BLE001 - App spec 6.4: keep going, the charger NACKs it
            if self._link_lost:
                raise self._lost() from exc
            self.stats.write_errors += 1
            self._retry(f"write error ({type(exc).__name__}: {exc}); continuing - the charger NACKs a "
                        "lost packet")
        else:
            self.stats.frames_sent += 1
        await asyncio.sleep(0)  # let notifications in even if the write completed without waiting

    async def _end(self, rewound_to: int, rewound_at: float) -> tuple[str, int]:
        """03 25 25. Returns (PASSED, 0) for 24 24 24, (PASSED_NO_REPLY, 0) when the link dropped
        (probably passed), or (RESEND, n) for 00 EE NN NN."""
        st, s = self.stats, self._settings
        self._on_stage("Verifying the file CRC-32…")
        for attempt in range(1, s.end_attempts + 1):
            st.end_attempts += 1
            self.verifying = True
            try:
                await self._tx(p0.END, _Context(VERIFY, attempt=attempt))
            except Exception as exc:  # noqa: BLE001 - see below
                if self._link_lost:
                    return self._passed_no_reply(), 0
                self._retry(f"write error on 03 25 25 ({type(exc).__name__}: {exc})")
                continue
            deadline = time.monotonic() + s.end_timeout_s
            while True:
                d = await self._expect(lambda r: p0.is_pass(r) or p0.is_fail(r) or p0.is_nack(r),
                                       deadline - time.monotonic())
                if d is None:
                    break
                if p0.is_pass(d):
                    st.outcome = PASSED
                    self._summary()
                    self._log("SUCCESS", "24 24 24: the file CRC-32 passed. The charger reboots and installs "
                                         f"the image (about {p0.INSTALL_TIME_S:g} s).")
                    self._on_stage("Installing… (about 1 minute)")
                    return PASSED, 0
                if p0.is_fail(d):
                    raise self._charger_failed(d, CAUSES["REJECTED"] if d == p0.FAIL_ERROR else CAUSES["EEAA"])
                n = p0.nack_number(d)
                self._note_nack(n)
                if n >= st.total:
                    raise self._nack_past_end(n)
                if n == rewound_to and time.monotonic() - rewound_at < s.stale_nack_s:
                    st.stale_nacks += 1
                    self._info(f"NACK {n} ignored at the end: stale (< {s.stale_nack_s * 1000:g} ms)")
                    continue
                self.verifying = False
                self._rewind(n, st.total, at_end=True)
                return RESEND, n
            if self._link_lost:
                return self._passed_no_reply(), 0
            self.verifying = False
            if attempt < s.end_attempts:
                self._retry(f"no reply to 03 25 25 within {s.end_timeout_s:g} s; sending it again "
                            f"({attempt}/{s.end_attempts - 1})")
        st.outcome = "TIMEOUT"
        raise self._fail(f"No reply to 03 25 25 after {s.end_attempts} attempts of {s.end_timeout_s:g} s.",
                         CAUSES["NO_END_REPLY"])

    # ---- outcomes -----------------------------------------------------------------

    def _passed_no_reply(self) -> str:
        self.stats.outcome = PASSED_NO_REPLY
        self._summary()
        self._info("link dropped after 03 25 25 with no reply - the charger most likely passed and is rebooting")
        self._log("WARNING", "The charger disconnected right after 03 25 25 without replying: it most likely "
                             "passed and is installing. Confirm by reading the software version.")
        return PASSED_NO_REPLY

    def _nack_past_end(self, n: int) -> NoAckUpdateError:
        self.stats.outcome = "NACK_PAST_END"
        return self._fail(f"The charger asked for packet {n}, but the file has {self.stats.total} "
                          f"(0..{self.stats.total - 1}).", CAUSES["SIZE_MISMATCH"])

    def _charger_failed(self, d: bytes, cause: str) -> NoAckUpdateError:
        self.stats.outcome = "FAIL_EE"
        return self._fail(f"{self._describe()}: {p0.describe_fail(d)}.", cause)

    def _lost(self) -> NoAckUpdateError:
        self.stats.outcome = "DISCONNECTED"
        return self._fail("The connection to the charger was lost.", CAUSES["LINK_LOST"])

    # ---- I/O helpers ---------------------------------------------------------------

    async def _tx(self, frame: bytes, ctx: _Context) -> None:
        self._ctx = ctx
        self._emit(trace.TX, data=frame)
        await asyncio.wait_for(self._write(frame), self._settings.write_timeout_s)

    async def _request(self, frame: bytes, ctx: _Context, match: Callable[[bytes], bool], timeout_s: float,
                       *, write_errors_are_misses: bool = False) -> bytes | None:
        """Send ``frame`` and return the first notification ``match`` accepts, or None on timeout."""
        try:
            await self._tx(frame, ctx)
        except Exception as exc:  # noqa: BLE001 - a lost handshake write is handled as a missing reply
            if self._link_lost:
                raise self._lost() from exc
            if not write_errors_are_misses:
                raise
            self._info(f"write error ({type(exc).__name__}: {exc})")
            return None
        reply = await self._expect(match, timeout_s)
        if reply is None and self._link_lost:
            raise self._lost()
        return reply

    async def _expect(self, match: Callable[[bytes], bool], timeout_s: float) -> bytes | None:
        """The first notification ``match`` accepts; others are ignored (App spec 2: match replies
        by content, not by order). None on timeout or when the link drops."""
        deadline = time.monotonic() + timeout_s
        while not self._link_lost:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            try:
                item = await asyncio.wait_for(self._rx.get(), remaining)
            except TimeoutError:
                return None
            if item is _LINK_LOST:
                return None
            assert isinstance(item, bytes)
            if match(item):
                return item
            self._info(f"{item.hex(' ').upper()}: not the reply to {self._ctx.step} - ignored")
        return None

    def _poll(self) -> list[bytes]:
        out: list[bytes] = []
        while not self._rx.empty():
            item = self._rx.get_nowait()
            if isinstance(item, bytes):
                out.append(item)
        return out

    def _drain(self) -> None:
        for d in self._poll():
            self._info(f"{d.hex(' ').upper()}: left from an earlier step - discarded")

    def _note_nack(self, n: int) -> None:
        self.stats.nacks.append((round(time.monotonic() - self._data_t0, 3), n))

    def _rewind(self, n: int, nxt: int, *, at_end: bool = False) -> None:
        self.stats.rewinds += 1
        self._ctx = _Context(DATA, n, n * self._payload)
        where = "03 25 25 answered NACK" if at_end else "NACK"
        self._retry(f"{where} {n}: going back to packet {n} and resending from there (go-back-N, "
                    f"{nxt - n} packet(s))")

    def _progress(self, nxt: int) -> None:
        self._on_progress(min(nxt * self._payload, len(self._image)), len(self._image))

    def _summary(self) -> None:
        st = self.stats
        elapsed = time.monotonic() - self._data_t0
        rate = len(self._image) / 1024 / elapsed if elapsed > 0 else 0.0
        text = (f"{st.total:,} packets of {st.payload} bytes; {st.frames_sent:,} frames sent "
                f"({st.extra_frames:,} resent), {len(st.nacks)} NACK(s), {st.rewinds} go-back(s), "
                f"{st.write_errors} write error(s); data phase {elapsed:.1f} s ({rate:.1f} KB/s)")
        self._info(text)
        self._log("INFO", f"Transfer: {text}.")

    def _describe(self) -> str:
        ctx = self._ctx
        if ctx.step == DATA:
            return f"Data packet {ctx.packet} at offset 0x{ctx.offset:X}"
        return ctx.step

    def _info(self, note: str) -> None:
        self._emit(trace.INFO, note=note)

    def _retry(self, note: str) -> None:
        self._emit(trace.RETRY, note=note)

    def _fail(self, message: str, cause: str) -> NoAckUpdateError:
        if not self.stats.outcome:
            self.stats.outcome = "FAIL"
        self.report_failure(message, cause)
        return NoAckUpdateError(f"{message} {cause}.")

    def _emit(self, kind: str, *, data: bytes = b"", note: str = "") -> None:
        if self._on_packet is None:
            return
        ctx = self._ctx
        self._on_packet(PacketEvent(
            kind=kind, step=ctx.step, data=data, packet=ctx.packet,
            total=self.packet_count if ctx.packet is not None else None,
            offset=ctx.offset, attempt=ctx.attempt, note=note,
        ))
