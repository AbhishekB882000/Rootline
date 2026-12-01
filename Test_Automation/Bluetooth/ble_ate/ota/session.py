"""BLE firmware update procedure (async, radio-agnostic).

Sequence (BLE_OTA_Protocol.md §7):

1. ARM   ``10 AC 41 01 00 00 00 00``     → echo
2. INIT  ``03 20 20``                     → ``00 CC``
3. FILE INFO (size + CRC-32)              → ``00 CC``
4. SYNC  ``03 23 23``                     → ``00 CC 03 40 40``
5. START ``CC 00 00 00 00 00 00 00``      → ``00 00 00 00 00``
6. DATA  248-byte blocks, then 4-byte pieces, stop-and-wait → ``00 CC`` each
7. SYNC, START again
8. VERIFY ``03 25 25``: on a CRC match the charger reboots without replying (the
   link drops = success); on a mismatch it replies ``EE EE``.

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
    first_packet_timeout_s: float
    packet_timeout_s: float
    packet_retries: int  # 0: the first missing data ACK ends the transfer (no resend)
    verify_timeout_s: float  # wait for the reboot (link drop) or EE EE after VERIFY
    retry_delay_s: float = 0.0  # pause before resending ARM or a data packet
    data_gap_s: float = 0.0  # minimum time from one data packet to the next
    # No-Ack firmware detected (silence after data packet #1): the rest go unacknowledged at
    # max(data_gap_s, no_ack_min_gap_s), and late stray replies get this long to arrive before SYNC.
    no_ack_min_gap_s: float = 0.05
    stray_settle_s: float = 1.0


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
        self.packet_retries = 0  # data/control resends in this session
        self._rx_count = 0  # notifications received, to tell "silent" from "wrong reply"
        self.no_ack = False  # the charger turned out not to acknowledge data packets
        self._stray_replies = False  # replies arrived while sending unacknowledged

    @property
    def crc(self) -> int:
        return protocol.crc32(self._image)

    @property
    def packet_count(self) -> int:
        return len(self._chunks)

    def feed(self, data: bytes) -> None:
        """Notification bytes from the charger (call on the session's event loop)."""
        self._emit(trace.RX, data=data)
        self._rx_count += 1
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
        """Run the update. True when the charger accepted the image and rebooted (link
        dropped after VERIFY); False when it neither rebooted nor reported an error
        within the timeout (confirm by reading the software version)."""
        s = self._settings
        size = len(self._image)
        await self._arm()

        self._on_stage("Preparing the charger…")
        await self._request(protocol.INIT, protocol.ACK, "INIT")
        self._log("INFO", f"Image: {size:,} bytes, CRC-32 0x{self.crc:08X}, "
                          f"{self.packet_count:,} data packets.")
        await self._request(protocol.file_info_packet(size, self.crc), protocol.ACK, "FILE INFO")
        await self._request(protocol.SYNC, protocol.SYNC_OK, "SYNC")
        await self._request(protocol.START, protocol.START_OK, "START")

        self._on_stage("Sending firmware…")
        self._on_progress(0, size)
        sent = 0
        for index, chunk in enumerate(self._chunks):
            # The first write is slow: the charger allocates the file on NAND.
            timeout = s.first_packet_timeout_s if index == 0 else s.packet_timeout_s
            await self._send_data(chunk, index + 1, sent, timeout)
            sent += len(chunk)
            self._on_progress(sent, size)

        self._on_stage("Finishing transfer…")
        await self._request(protocol.SYNC, protocol.SYNC_OK, "SYNC after data")
        await self._request(protocol.START, protocol.START_OK, "START after data")
        return await self._verify()

    # ---- steps --------------------------------------------------------------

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

    async def _send_data(self, chunk: bytes, number: int, offset: int, timeout_s: float) -> None:
        s = self._settings
        packet = protocol.data_packet(chunk)
        if self.no_ack:
            await self._send_unacked(packet, number, offset)
            return
        for attempt in range(1, s.packet_retries + 2):
            # Stop-and-wait: anything still buffered is a stale (repeated) ACK.
            self._stream.clear()
            sent_at = time.perf_counter()
            rx_before = self._rx_count
            await self._tx(packet, _Context("DATA", number, offset, attempt))
            if await self._expect(protocol.ACK, timeout_s):
                await self._hold_pace(sent_at, s.data_gap_s)
                return
            if number == 1 and self._rx_count == rx_before:
                # Every control step was answered, then silence: the firmware doesn't ACK data packets
                # (BLE_OTA_NoAck_Change.md). It stored this block, so carry on without ACKs; never resend.
                self._switch_to_no_ack(timeout_s)
                return
            if attempt <= s.packet_retries:
                # The charger has no sequence numbers: if only the ACK was lost, this
                # resend is written twice and the charger rejects the image (EE EE).
                self._retry(f"no ACK (00 CC) within {timeout_s:g} s - {trace.NO_ACK}; resending in "
                            f"{s.retry_delay_s:g} s ({attempt}/{s.packet_retries}); {trace.DUPLICATE_RISK}")
                self._log("WARNING", f"Data packet #{number} at offset 0x{offset:X}: no ACK within "
                                     f"{timeout_s:g} s, resending ({attempt}/{s.packet_retries}).")
                await asyncio.sleep(s.retry_delay_s)
        if not s.packet_retries:
            raise self._fail(f"Data packet #{number} at offset 0x{offset:X} was not acknowledged within "
                             f"{timeout_s:g} s; transfer stopped instead of resending.",
                             trace.CAUSES["NO_ACK_STOP"])
        raise self._fail(f"Data packet #{number} at offset 0x{offset:X} was not acknowledged after "
                         f"{s.packet_retries} retries.", trace.CAUSES["DATA_STUCK"])

    @property
    def _no_ack_gap_s(self) -> float:
        return max(self._settings.data_gap_s, self._settings.no_ack_min_gap_s)

    def _switch_to_no_ack(self, waited_s: float) -> None:
        self.no_ack = True
        gap_ms = self._no_ack_gap_s * 1000
        self._emit(trace.INFO, note=f"no reply to data packet #1 within {waited_s:g} s - the firmware does "
                                    f"not acknowledge data packets; sending the rest every {gap_ms:g} ms "
                                    "without waiting or resending")
        self._log("WARNING", f"The charger does not acknowledge data packets (No-Ack firmware). Sending the "
                             f"rest one every {gap_ms:g} ms without waiting for 00 CC.")

    async def _send_unacked(self, packet: bytes, number: int, offset: int) -> None:
        """No-Ack firmware: send at a fixed pace, never resend; stop on EE EE / EE AA or a lost link."""
        sent_at = time.perf_counter()
        await self._tx(packet, _Context("DATA", number, offset))
        await self._hold_pace(sent_at, self._no_ack_gap_s)
        self._check_unacked()
        if number == self.packet_count and self._stray_replies:
            # A late reply would otherwise be read as the answer to the SYNC that comes next.
            await asyncio.sleep(self._settings.stray_settle_s)
            self._check_unacked()

    def _check_unacked(self) -> None:
        if self._link_lost.is_set():
            raise self._fail("The connection to the charger was lost.", trace.CAUSES["LINK_LOST"])
        try:
            self._stream.find_failure()  # not cleared: a code split over two notifications is still found
        except ChargerError as exc:
            raise self._fail(f"{self._describe()}: {exc}", trace.CAUSES["EEEE_DATA_NO_ACK"]) from exc
        if self._stream.pending():
            self._stray_replies = True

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
