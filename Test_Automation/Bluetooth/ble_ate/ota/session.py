"""BLE firmware update procedure (async, radio-agnostic).

Sequence (BLE_OTA_Protocol.md §7; mode 1 of New_No_Ack/App_Team_BLE_OTA_Spec.md §7):

0. MODE  ``10 AC E7 01 00 00 00 01``     → ``10 AC E7 01 .. .. .. 01`` (byte 7 = mode in force).
   Byte 7 = 00: an update is still armed; wait 12 s and try again (at most 72 s). No reply:
   firmware before 35.32.10.1, which has no modes; carry on (it only knows this flow).
1. ARM   ``10 AC 41 01 00 00 00 00``     → echo
2. INIT  ``03 20 20``                     → ``00 CC``
3. FILE INFO (size + CRC-32)              → ``00 CC``
4. SYNC  ``03 23 23``                     → ``00 CC 03 40 40``
5. START ``CC 00 00 00 00``                → no reply; wait 200 ms (App spec §6.3)
6. DATA  248-byte blocks, then 4-byte pieces, stop-and-wait → ``00 CC`` each. No ``00 CC``
   within 2 s: restart from step 2 (``03 20 20``), never resend the frame; at most
   ``packet_retries`` restarts.
7. VERIFY ``03 25 25``: on a CRC match the charger replies ``24 24 24`` (new firmware) or
   reboots without replying (the link drops); both are success. A mismatch replies ``EE EE``.

The session needs only an async ``write``, the notification bytes (``feed``) and a
``link_lost()`` call, so the BLE controller owns the radio and this file stays testable.
Every TX / RX / retry / failure is also reported as a PacketEvent (``on_packet``),
tagged with the step, packet number, image offset and attempt (see trace.py).
"""
from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from . import protocol, trace
from .protocol import ChargerError, ProtocolError, ReplyStream
from .trace import PacketEvent


class UpdateError(Exception):
    """The update failed; the message is shown to the operator."""


@dataclass(frozen=True)
class UpdateSettings:
    arm_timeout_s: float
    arm_retries: int
    reply_timeout_s: float  # INIT, FILE INFO, SYNC, START
    packet_timeout_s: float  # data ACK (00 CC); 2 s in mode 1 (protocol.DATA_ACK_TIMEOUT_S)
    # Whole-update restarts (from 03 20 20) after a missing data ACK; 0: the first one ends the
    # update. A frame is never resent: if only its ACK was lost, the charger would store it twice.
    packet_retries: int
    verify_timeout_s: float  # wait for 24 24 24, the reboot (link drop) or EE EE after VERIFY
    retry_delay_s: float = 0.0  # pause before resending ARM
    data_gap_s: float = 0.0  # minimum time from one data packet to the next
    mode_reply_timeout_s: float = protocol.MODE_REPLY_TIMEOUT_S
    mode_retry_s: float = protocol.MODE_RETRY_S  # mode byte 7 != 01: an update is still armed
    mode_lock_max_s: float = protocol.MODE_LOCK_MAX_S


class _Stalled(Exception):
    """A data packet got no 00 CC in time: the update restarts from INIT."""


Write = Callable[[bytes], Awaitable[None]]
Stage = Callable[[str], None]
Progress = Callable[[int, int], None]
Log = Callable[[str, str], None]
Packet = Callable[[PacketEvent], None]


@dataclass(frozen=True)
class _Context:
    """The packet in flight: RX, retries and failures are reported against it."""

    step: str
    packet: int | None = None
    offset: int | None = None
    attempt: int = 1


class UpdateSession:
    def __init__(self, image: bytes, settings: UpdateSettings, write: Write,
                 on_stage: Stage, on_progress: Progress, on_log: Log,
                 on_packet: Packet | None = None) -> None:
        self._image = image
        self._chunks = protocol.split_image(image)  # raises ValueError if not a multiple of 4
        self._settings = settings
        self._write = write
        self._on_stage = on_stage
        self._on_progress = on_progress
        self._log = on_log
        self._on_packet = on_packet
        self._stream = ReplyStream()
        self._data_arrived = asyncio.Event()
        self._link_lost = asyncio.Event()
        self._ctx = _Context("ARM")
        self.verifying = False  # after VERIFY, a dropped link means success
        self.failure_reported = False  # a FAIL event was emitted for this session
        self.packet_retries = 0  # ARM resends and update restarts in this session
        self.restarts = 0  # restarts from 03 20 20 after a missing data ACK
        self.mode: int | None = None  # update mode in force; None: firmware without modes

    @property
    def crc(self) -> int:
        return protocol.crc32(self._image)

    @property
    def packet_count(self) -> int:
        return len(self._chunks)

    def feed(self, data: bytes) -> None:
        """Notification bytes from the charger (call on the session's event loop)."""
        self._emit(trace.RX, data=data)
        self._stream.feed(data)
        self._data_arrived.set()

    def link_lost(self) -> None:
        """The BLE link dropped (call on the session's event loop)."""
        self._link_lost.set()
        self._data_arrived.set()

    def report_failure(self, message: str, cause: str = "") -> None:
        """Emit a FAIL event at the packet in flight (once per session)."""
        if self.failure_reported:
            return
        self.failure_reported = True
        self._emit(trace.FAIL, note=f"{message.rstrip('.')} - cause: {cause}" if cause else message)

    async def run(self) -> bool:
        """Run the update. True when the charger accepted the image (24 24 24, or the link
        dropped after VERIFY); False when it neither did that nor reported an error
        within the timeout (confirm by reading the software version)."""
        s = self._settings
        size = len(self._image)
        await self._select_mode()
        await self._arm()
        self._log("INFO", f"Image: {size:,} bytes, CRC-32 0x{self.crc:08X}, "
                          f"{self.packet_count:,} data packets.")
        while True:
            try:
                await self._transfer(size)
                break
            except _Stalled as stall:
                if self.restarts >= s.packet_retries:
                    raise self._stalled_failure(str(stall)) from None
                self.restarts += 1
                self._retry(f"{stall} - {trace.NO_ACK}; restarting the update from 03 20 20 "
                            f"({self.restarts}/{s.packet_retries}); the packet is not resent, "
                            f"because {trace.DUPLICATE_RISK}")
                self._log("WARNING", f"{stall}; restarting the update from 03 20 20 "
                                     f"({self.restarts}/{s.packet_retries}).")

        # Straight to VERIFY after the last data packet (App spec §7, guide §5.4; the SYNC + START
        # that BLE_OTA_Protocol.md §7 sent here are not part of the mode 1 sequence).
        return await self._verify()

    async def _transfer(self, size: int) -> None:
        """INIT, FILE INFO, SYNC, START, then every data packet (raises _Stalled)."""
        self._on_stage("Preparing the charger…")
        await self._request(protocol.INIT, protocol.ACK, "INIT")
        await self._request(protocol.file_info_packet(size, self.crc), protocol.ACK, "FILE INFO")
        await self._request(protocol.SYNC, protocol.SYNC_OK, "SYNC")
        await self._start("START")

        self._on_stage("Sending firmware…" if not self.restarts
                       else f"Sending firmware (restart {self.restarts})…")
        self._on_progress(0, size)
        sent = 0
        for index, chunk in enumerate(self._chunks):
            await self._send_data(chunk, index + 1, sent)
            sent += len(chunk)
            self._on_progress(sent, size)

    # ---- steps --------------------------------------------------------------

    async def _select_mode(self) -> None:
        """Select mode 1 (App spec §7). Firmware before 35.32.10.1 has no modes and no reply."""
        s = self._settings
        self._on_stage("Selecting update mode 1…")
        deadline = time.monotonic() + s.mode_lock_max_s
        attempt = 0
        silent = 0
        while True:
            attempt += 1
            self._stream.clear()
            await self._tx(protocol.MODE_1_FRAME, _Context("MODE", attempt=attempt))
            reply = await self._expect_frame(protocol.MODE_REPLY_PREFIX, protocol.MODE_REPLY_LEN,
                                             s.mode_reply_timeout_s)
            if reply is None:
                silent += 1
                if silent < s.arm_retries:
                    self._retry(f"no reply to the mode command within {s.mode_reply_timeout_s:g} s, "
                                f"resending ({silent}/{s.arm_retries - 1})")
                    continue
                self._emit(trace.INFO, note="no reply to the mode command - firmware before 35.32.10.1 "
                                            "(no update modes); continuing with the acked update")
                self._log("WARNING", f"The charger did not answer the mode command after {silent} "
                                     "attempt(s): firmware without update modes (before 35.32.10.1). "
                                     "Continuing with the acked update.")
                return
            mode = reply[7]
            if mode == protocol.MODE_1:
                self.mode = mode
                self._log("INFO", "Update mode 1 (acked) is in force.")
                return
            if time.monotonic() + s.mode_retry_s > deadline:
                raise self._fail(f"The charger kept update mode {mode} for {s.mode_lock_max_s:g} s "
                                 "(mode 1 was requested).", trace.CAUSES["MODE_LOCKED"])
            self._retry(f"mode reply byte 7 = {mode:02X}, not 01: an update is still armed; trying again "
                        f"in {s.mode_retry_s:g} s")
            self._log("WARNING", f"The charger still has an armed update (mode {mode}); trying again in "
                                 f"{s.mode_retry_s:g} s.")
            self._on_stage("Charger has an earlier update armed, waiting…")
            await asyncio.sleep(s.mode_retry_s)

    async def _arm(self) -> None:
        s = self._settings
        self._on_stage("Arming firmware update…")
        for attempt in range(1, s.arm_retries + 1):
            self._stream.clear()
            await self._tx(protocol.ARM_FRAME, _Context("ARM", attempt=attempt))
            if await self._expect(protocol.ARM_FRAME, s.arm_timeout_s):
                self._log("SUCCESS", "Charger armed for the firmware update.")
                return
            self._log("WARNING", f"ARM attempt {attempt}: no echo.")
            if attempt < s.arm_retries:
                self._retry(f"no echo within {s.arm_timeout_s:g} s, resending ARM in {s.retry_delay_s:g} s "
                            f"({attempt}/{s.arm_retries - 1})")
                await asyncio.sleep(s.retry_delay_s)
        raise self._fail(f"The charger did not answer the ARM command "
                         f"({protocol.ARM_FRAME.hex(' ').upper()}) after {s.arm_retries} attempts.",
                         trace.CAUSES["NO_ARM"])

    async def _request(self, packet: bytes, reply: bytes, what: str) -> None:
        self._stream.clear()
        await self._tx(packet, _Context(what))
        if not await self._expect(reply, self._settings.reply_timeout_s):
            raise self._fail(f"No reply to {what} within {self._settings.reply_timeout_s:g} s "
                             f"(expected {reply.hex(' ').upper()}).", trace.CAUSES["NO_REPLY"])

    async def _start(self, what: str) -> None:
        """START gets no reply: wait, then drop anything that came back (older firmware answers
        ``00 00 00 00 00``), so it is not read as the next packet's reply."""
        await self._tx(protocol.START, _Context(what))
        await asyncio.sleep(protocol.START_DELAY_S)
        if self._link_lost.is_set():
            raise self._fail("The connection to the charger was lost.", trace.CAUSES["LINK_LOST"])
        try:
            self._stream.check_failure()
        except ChargerError as exc:
            raise self._fail(f"{what}: {exc}", self._cause(exc)) from exc
        self._stream.clear()

    async def _send_data(self, chunk: bytes, number: int, offset: int) -> None:
        s = self._settings
        # Stop-and-wait: anything still buffered is a stale (repeated) ACK.
        self._stream.clear()
        sent_at = time.perf_counter()
        await self._tx(protocol.data_packet(chunk), _Context("DATA", number, offset))
        if not await self._expect(protocol.ACK, s.packet_timeout_s):
            raise _Stalled(f"Data packet #{number} at offset 0x{offset:X}: no ACK (00 CC) within "
                           f"{s.packet_timeout_s:g} s")
        await self._hold_pace(sent_at, s.data_gap_s)

    def _stalled_failure(self, stall: str) -> UpdateError:
        s = self._settings
        if not s.packet_retries:
            return self._fail(f"{stall}; the update was stopped (restarts are off).",
                              trace.CAUSES["NO_ACK_STOP"])
        return self._fail(f"{stall}, after {s.packet_retries} restart(s) of the update.",
                          trace.CAUSES["DATA_STUCK"])

    async def _hold_pace(self, sent_at: float, gap_s: float) -> None:
        """Wait out the rest of the gap. Never shorter than ``gap_s``, and a late packet is not
        made up for by sending the next one sooner. It loops because asyncio's timers can wake a
        few ms early on Windows."""
        while (remaining := gap_s - (time.perf_counter() - sent_at)) > 0:
            await asyncio.sleep(remaining)

    async def _verify(self) -> bool:
        s = self._settings
        self._on_stage("Verifying CRC…")
        self._stream.clear()
        self.verifying = True
        try:
            await self._tx(protocol.VERIFY, _Context("VERIFY"))
        except Exception:
            if self._link_lost.is_set():
                return True  # rebooted while the write was completing
            raise
        deadline = time.monotonic() + s.verify_timeout_s
        while not self._link_lost.is_set():
            try:
                self._stream.check_failure()
            except ChargerError as exc:
                raise self._fail(f"CRC verification failed: {exc}", self._cause(exc)) from exc
            if self._stream.take_frame(protocol.PASS, len(protocol.PASS)) is not None:
                self._emit(trace.INFO, note="24 24 24 after VERIFY - CRC accepted, charger rebooting")
                self._log("SUCCESS", "The charger accepted the image (24 24 24) and is rebooting to "
                                     "install it.")
                # It resets 0.5 s later (App spec §3.4): let the link drop before reporting, so the
                # version is not read on the old link. If it stays up, the caller reads it there.
                while not self._link_lost.is_set() and await self._wait_for_data(deadline):
                    pass
                return True
            if not await self._wait_for_data(deadline):
                self._emit(trace.INFO, note=f"no reboot and no error within {s.verify_timeout_s:g} s "
                                            "of VERIFY")
                self._log("WARNING", f"The charger did not reboot within {s.verify_timeout_s:g} s "
                                     "of VERIFY and reported no error.")
                return False
        self._emit(trace.INFO, note="link dropped after VERIFY - CRC accepted, charger rebooting")
        self._log("SUCCESS", "The charger accepted the image and is rebooting to install it.")
        return True

    # ---- I/O helpers ----------------------------------------------------------

    async def _tx(self, packet: bytes, ctx: _Context) -> None:
        self._ctx = ctx
        self._emit(trace.TX, data=packet)
        await self._write(packet)

    async def _expect_frame(self, prefix: bytes, length: int, timeout_s: float) -> bytes | None:
        """The first ``length``-byte reply starting with ``prefix``; None on timeout."""
        deadline = time.monotonic() + timeout_s
        while True:
            frame = self._stream.take_frame(prefix, length)
            if frame is not None:
                return frame
            if self._link_lost.is_set():
                raise self._fail("The connection to the charger was lost.", trace.CAUSES["LINK_LOST"])
            if not await self._wait_for_data(deadline):
                return None

    async def _expect(self, reply: bytes, timeout_s: float) -> bool:
        """True once ``reply`` arrives; False on timeout. Raises on failures."""
        what = self._describe()
        deadline = time.monotonic() + timeout_s
        while True:
            try:
                if self._stream.take(reply):
                    return True
            except (ChargerError, ProtocolError) as exc:
                raise self._fail(f"{what}: {exc}", self._cause(exc)) from exc
            if self._link_lost.is_set():
                raise self._fail("The connection to the charger was lost.", trace.CAUSES["LINK_LOST"])
            if not await self._wait_for_data(deadline):
                return False

    async def _wait_for_data(self, deadline: float) -> bool:
        """Wait for more notification bytes (or a link drop); False once ``deadline`` passes."""
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        self._data_arrived.clear()
        try:
            await asyncio.wait_for(self._data_arrived.wait(), remaining)
        except TimeoutError:
            return False
        return True

    def _describe(self) -> str:
        ctx = self._ctx
        if ctx.step == "DATA":
            return f"Data packet #{ctx.packet} at offset 0x{ctx.offset:X}"
        return ctx.step

    def _cause(self, exc: Exception) -> str:
        if isinstance(exc, ProtocolError):
            return trace.CAUSES["OUT_OF_SEQUENCE"]
        text = str(exc)
        if text.startswith("EE AA"):
            return trace.CAUSES["EEAA"]
        return trace.CAUSES["EEEE_VERIFY" if self._ctx.step == "VERIFY" else "EEEE_DATA"]

    def _retry(self, note: str) -> None:
        self.packet_retries += 1
        self._emit(trace.RETRY, note=note)

    def _fail(self, message: str, cause: str) -> UpdateError:
        self.report_failure(message, cause)
        return UpdateError(f"{message} Cause: {cause}.")

    def _emit(self, kind: str, *, data: bytes = b"", note: str = "") -> None:
        if self._on_packet is None:
            return
        ctx = self._ctx
        self._on_packet(PacketEvent(
            kind=kind, step=ctx.step, data=data, packet=ctx.packet,
            total=self.packet_count if ctx.packet is not None else None,
            offset=ctx.offset, attempt=ctx.attempt, note=note,
        ))
