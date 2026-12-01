"""BLE firmware update for firmware that no longer acknowledges data packets.

Source: BLE_OTA_NoAck_Change.md. Only step 6 of the sequence differs from UpdateSession:
data packets get no ``00 CC``, so they go out at a fixed pace and are never resent (the
charger has no sequence numbers, so a resent packet is stored twice). Every other step
still waits for its reply. The stored image is only checked by the CRC at VERIFY: packets
the charger drops because they came too fast show up there as ``EE EE``.
"""
from __future__ import annotations

import asyncio
import time

from . import protocol, trace
from .protocol import ChargerError
from .session import Log, Packet, Progress, Stage, UpdateSession, UpdateSettings, Write, _Context


class NoAckUpdateSession(UpdateSession):
    def __init__(self, image: bytes, settings: UpdateSettings, write: Write,
                 on_stage: Stage, on_progress: Progress, on_log: Log,
                 on_packet: Packet | None = None, *, first_gap_s: float,
                 stray_settle_s: float) -> None:
        super().__init__(image, settings, write, on_stage, on_progress, on_log, on_packet)
        self._gap_s = settings.data_gap_s
        self._first_gap_s = first_gap_s  # the charger allocates the file during the first packet
        self._stray_settle_s = stray_settle_s
        self._data_started = 0.0
        self._replies_seen = False

    async def _send_data(self, chunk: bytes, number: int, offset: int, timeout_s: float) -> None:
        """Send one packet and hold the pace; ``timeout_s`` is unused because nothing is awaited."""
        sent_at = time.perf_counter()
        if number == 1:
            self._data_started = sent_at
            self._log("INFO", f"Data packets are not acknowledged: sending one every "
                              f"{self._gap_s * 1000:g} ms, without resends.")
        await self._tx(protocol.data_packet(chunk), _Context("DATA", number, offset))
        await self._hold_pace(sent_at, self._first_gap_s if number == 1 else self._gap_s)
        self._check_replies()
        if number == self.packet_count:
            await self._finish_data()

    def _check_replies(self) -> None:
        """Stop on a failure code or a lost link. Replies are not cleared here, so a code split
        across two notifications is still found once its second half arrives."""
        if self._link_lost.is_set():
            raise self._fail("The connection to the charger was lost.", trace.CAUSES["LINK_LOST"])
        try:
            self._stream.find_failure()
        except ChargerError as exc:
            raise self._fail(f"{self._describe()}: {exc}", self._cause(exc)) from exc
        if self._stream.pending() and not self._replies_seen:
            self._replies_seen = True
            self._log("WARNING", "The charger is replying to data packets, so it may be running a "
                                 "firmware that still sends 00 CC. Sending continues without waiting.")

    async def _finish_data(self) -> None:
        count = self.packet_count
        elapsed = time.perf_counter() - self._data_started
        pace = f"{count:,} data packets in {elapsed:.1f} s, about {elapsed / count * 1000:.0f} ms each " \
               f"(gap {self._gap_s * 1000:g} ms)"
        self._emit(trace.INFO, note=pace)
        self._log("INFO", f"Sent {pace}.")
        if self._replies_seen:
            # A late 00 CC would otherwise be read as the reply to the SYNC that comes next.
            await asyncio.sleep(self._stray_settle_s)
            self._check_replies()

    def _cause(self, exc: Exception) -> str:
        text = str(exc)
        if text.startswith("EE EE"):
            if self._ctx.step == "VERIFY":
                # Starts with the shared text: the brownout recognises a CRC rejection by it.
                return (f"{trace.CAUSES['EEEE_VERIFY']}; with no ACKs, the likely reason is packets "
                        f"dropped because the {self._gap_s * 1000:g} ms gap was too short")
            return trace.CAUSES["EEEE_DATA_NO_ACK"]
        return super()._cause(exc)
