"""The no-ACK update procedure against a simulated charger (BLE_OTA_NoAck_Change.md)."""
from __future__ import annotations

import asyncio
import dataclasses
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ble_ate.ota import protocol, trace  # noqa: E402
from ble_ate.ota.session import UpdateError, UpdateSession, UpdateSettings  # noqa: E402
from ble_ate.ota.session_no_ack import NoAckUpdateSession  # noqa: E402

GAP_S = 0.02
FIRST_GAP_S = 0.06
SETTINGS = UpdateSettings(arm_timeout_s=0.2, arm_retries=1, reply_timeout_s=0.5, first_packet_timeout_s=0.2,
                          packet_timeout_s=0.2, packet_retries=0, verify_timeout_s=0.3, data_gap_s=GAP_S)
IMAGE = bytes(range(256)) * 4  # four full blocks and 32 bytes of tail: 12 packets


class Charger:
    """Answers the control packets per the spec; data packets get no reply unless ``data_reply`` is set."""

    def __init__(self, *, data_reply: bytes = b"", reply_delay_s: float = GAP_S * 1.5,
                 fail_at_packet: int = 0, crc_ok: bool = True, silent_from_packet: int = 0) -> None:
        self.data_reply = data_reply
        self.silent_from_packet = silent_from_packet  # stop answering data packets from this one
        self.reply_delay_s = reply_delay_s
        self.fail_at_packet = fail_at_packet
        self.crc_ok = crc_ok
        self.session: UpdateSession | None = None
        self.sent: list[bytes] = []
        self.data_times: list[float] = []
        self.reply_times: list[float] = []
        self.stored = bytearray()

    def _reply_to_data(self) -> None:
        assert self.session is not None
        self.reply_times.append(time.perf_counter())
        self.session.feed(self.data_reply)

    async def write(self, packet: bytes) -> None:
        assert self.session is not None
        self.sent.append(packet)
        loop = asyncio.get_running_loop()
        if packet[0] in (0xFB, 0x07):
            self.data_times.append(time.perf_counter())
            self.stored += packet[3:]
            if self.fail_at_packet == len(self.data_times):
                loop.call_soon(self.session.feed, bytes.fromhex("EEEE"))
            elif self.silent_from_packet and len(self.data_times) >= self.silent_from_packet:
                pass
            elif self.data_reply:  # by default later than the gap: the last one lands after the data phase
                loop.call_later(self.reply_delay_s, self._reply_to_data)
        elif packet == protocol.ARM_FRAME:
            loop.call_soon(self.session.feed, protocol.ARM_FRAME)
        elif packet == protocol.INIT or packet[0] == 0x0B:
            loop.call_soon(self.session.feed, protocol.ACK)
        elif packet == protocol.SYNC:
            loop.call_soon(self.session.feed, protocol.SYNC_OK)
        elif packet == protocol.START:
            loop.call_soon(self.session.feed, protocol.START_OK)
        elif packet == protocol.VERIFY:
            if self.crc_ok:
                loop.call_soon(self.session.link_lost)
            else:
                loop.call_soon(self.session.feed, bytes.fromhex("EEEE"))


def run_update(charger: Charger, image: bytes = IMAGE) -> tuple[bool | Exception, list[trace.PacketEvent], list[str]]:
    events: list[trace.PacketEvent] = []
    logs: list[str] = []

    async def main() -> bool | Exception:
        session = NoAckUpdateSession(
            image, SETTINGS, charger.write, on_stage=lambda _stage: None, on_progress=lambda _sent, _total: None,
            on_log=lambda level, text: logs.append(f"{level}: {text}"), on_packet=events.append,
            first_gap_s=FIRST_GAP_S, stray_settle_s=0.05)
        charger.session = session
        try:
            return await session.run()
        except UpdateError as exc:
            return exc

    return asyncio.run(main()), events, logs


class SequenceTest(unittest.TestCase):
    def test_full_sequence_matches_the_spec(self) -> None:
        charger = Charger()
        result, _events, _logs = run_update(charger)
        self.assertIs(result, True)
        chunks = protocol.split_image(IMAGE)
        expected = [protocol.ARM_FRAME, protocol.INIT,
                    protocol.file_info_packet(len(IMAGE), protocol.crc32(IMAGE)),
                    protocol.SYNC, protocol.START,
                    *[protocol.data_packet(chunk) for chunk in chunks],
                    protocol.SYNC, protocol.START, protocol.VERIFY]
        self.assertEqual(charger.sent, expected)  # also: one packet per write, none resent
        self.assertEqual(bytes(charger.stored), IMAGE)

    def test_packets_never_go_faster_than_the_gap(self) -> None:
        charger = Charger()
        run_update(charger)
        gaps = [b - a for a, b in zip(charger.data_times, charger.data_times[1:])]
        self.assertGreaterEqual(gaps[0], FIRST_GAP_S)
        self.assertGreaterEqual(min(gaps[1:]), GAP_S)

    def test_the_log_reports_the_pace_reached(self) -> None:
        _result, _events, logs = run_update(Charger())
        self.assertTrue(any("12 data packets" in line and "gap 20 ms" in line for line in logs), logs)


class FailureTest(unittest.TestCase):
    def test_crc_rejection_stays_recognisable_to_the_brownout(self) -> None:
        result, events, _logs = run_update(Charger(crc_ok=False))
        self.assertIsInstance(result, UpdateError)
        fail = next(e for e in events if e.kind == trace.FAIL)
        self.assertEqual(fail.step, "VERIFY")
        self.assertIn(trace.CAUSES["EEEE_VERIFY"], fail.note)  # BrownoutRunner._on_packet looks for this
        self.assertIn("20 ms gap", fail.note)

    def test_failure_during_data_stops_at_once(self) -> None:
        charger = Charger(fail_at_packet=3)
        result, events, _logs = run_update(charger)
        self.assertIsInstance(result, UpdateError)
        self.assertEqual(len(charger.data_times), 3)
        self.assertNotIn(protocol.VERIFY, charger.sent)
        self.assertIn(trace.CAUSES["EEEE_DATA_NO_ACK"], next(e for e in events if e.kind == trace.FAIL).note)

    def test_failure_code_split_across_notifications_is_found(self) -> None:
        stream = protocol.ReplyStream()
        stream.feed(b"\xEE")
        stream.find_failure()
        stream.feed(b"\xEE")
        with self.assertRaises(protocol.ChargerError):
            stream.find_failure()

    def test_failure_code_after_other_bytes_is_found(self) -> None:
        stream = protocol.ReplyStream()
        stream.feed(protocol.ACK + bytes.fromhex("EEAA"))
        with self.assertRaises(protocol.ChargerError):
            stream.find_failure()


class OlderFirmwareTest(unittest.TestCase):
    """A charger still sending 00 CC must not break the transfer: the operator gets a warning."""

    def check(self, reply: bytes) -> None:
        charger = Charger(data_reply=reply)
        result, _events, logs = run_update(charger)
        self.assertIs(result, True)
        self.assertEqual(sum("still sends 00 CC" in line for line in logs), 1, logs)

    def test_raw_acks(self) -> None:
        self.check(protocol.ACK)

    def test_hex_text_acks(self) -> None:
        self.check(b"00CC")  # the form the DUT's trace shows: 30 30 43 43


class AckSessionGapTest(unittest.TestCase):
    """The gap setting in Software Update and Firmware Brownout: on top of the ACK, never instead of it."""

    @staticmethod
    def run_ack_update(charger: Charger, gap_s: float, retries: int = 0) -> bool | Exception:
        async def main() -> bool | Exception:
            session = UpdateSession(
                IMAGE, dataclasses.replace(SETTINGS, data_gap_s=gap_s, packet_retries=retries), charger.write,
                on_stage=lambda _stage: None, on_progress=lambda _sent, _total: None,
                on_log=lambda _level, _text: None)
            charger.session = session
            try:
                return await session.run()
            except UpdateError as exc:
                return exc

        return asyncio.run(main())

    def test_a_fast_ack_waits_out_the_gap(self) -> None:
        charger = Charger(data_reply=protocol.ACK, reply_delay_s=0.001)
        self.assertIs(self.run_ack_update(charger, GAP_S), True)
        gaps = [b - a for a, b in zip(charger.data_times, charger.data_times[1:])]
        self.assertGreaterEqual(min(gaps), GAP_S)

    def test_a_slow_ack_is_still_waited_for(self) -> None:
        charger = Charger(data_reply=protocol.ACK, reply_delay_s=GAP_S * 2)
        self.assertIs(self.run_ack_update(charger, GAP_S), True)
        for next_packet, ack in zip(charger.data_times[1:], charger.reply_times):
            self.assertGreaterEqual(next_packet, ack)  # never sent before the previous packet's ACK

    def test_a_missing_ack_mid_transfer_still_stops_the_transfer(self) -> None:
        charger = Charger(data_reply=protocol.ACK, reply_delay_s=0.001, silent_from_packet=3)
        self.assertIsInstance(self.run_ack_update(charger, GAP_S), UpdateError)
        self.assertEqual(len(charger.data_times), 3)

    def test_no_ack_firmware_still_updates_without_resends(self) -> None:
        charger = Charger()  # No-Ack firmware: no reply to any data packet
        self.assertIs(self.run_ack_update(charger, GAP_S, retries=3), True)
        self.assertEqual(bytes(charger.stored), IMAGE)  # packet #1 not resent, none dropped
        gaps = [b - a for a, b in zip(charger.data_times[1:], charger.data_times[2:])]
        self.assertGreaterEqual(min(gaps), SETTINGS.no_ack_min_gap_s)

    def test_no_ack_firmware_crc_rejection_still_fails(self) -> None:
        self.assertIsInstance(self.run_ack_update(Charger(crc_ok=False), GAP_S), UpdateError)

    def test_zero_gap_adds_no_wait(self) -> None:
        charger = Charger(data_reply=protocol.ACK, reply_delay_s=0.001)
        self.assertIs(self.run_ack_update(charger, 0.0), True)
        total = charger.data_times[-1] - charger.data_times[0]
        self.assertLess(total, GAP_S * (len(charger.data_times) - 1))


if __name__ == "__main__":
    unittest.main()
