"""The acked update (UpdateSession: Software Update, Firmware Brownout) against a simulated charger.

The charger follows BLE_OTA_Protocol.md, plus the mode 1 rules of New_No_Ack/App_Team_BLE_OTA_Spec.md
section 7: the mode command first, no 00 CC within 2 s -> restart from 03 20 20 (never resend), and
24 24 24 on a CRC match (new firmware).
"""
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

GAP_S = 0.02
SETTINGS = UpdateSettings(arm_timeout_s=0.2, arm_retries=2, reply_timeout_s=0.5, packet_timeout_s=0.2,
                          packet_retries=0, verify_timeout_s=0.3, data_gap_s=GAP_S,
                          mode_reply_timeout_s=0.1, mode_retry_s=0.05, mode_lock_max_s=0.3)
IMAGE = bytes(range(256)) * 4  # four full blocks and 32 bytes of tail: 12 packets
PACKETS = 12


class Charger:
    """A mode 1 charger. ``modes``: byte 7 of each mode reply in turn (the last one repeats);
    None = firmware without modes (no reply). ``lose_ack``: data packet numbers (counted over the
    whole session) whose 00 CC is lost. ``pass_reply``: send 24 24 24 on a CRC match, then reset."""

    def __init__(self, *, modes: tuple[int | None, ...] = (1,), reply_delay_s: float = 0.001,
                 lose_ack: tuple[int, ...] = (), fail_at_packet: int = 0, crc_ok: bool = True,
                 pass_reply: bool = False, text_replies: bool = False,
                 start_reply: bytes = b"", start_reply_delay_s: float = 0.0) -> None:
        self.modes = list(modes)
        self.reply_delay_s = reply_delay_s
        self.lose_ack = set(lose_ack)
        self.fail_at_packet = fail_at_packet
        self.crc_ok = crc_ok
        self.pass_reply = pass_reply
        self.text_replies = text_replies
        self.start_reply = start_reply  # older firmware answered START with 00 00 00 00 00
        self.start_reply_delay_s = start_reply_delay_s
        self.session: UpdateSession | None = None
        self.sent: list[bytes] = []
        self.sent_times: list[float] = []
        self.data_times: list[float] = []
        self.reply_times: list[float] = []
        self.stored = bytearray()
        self.inits = 0

    def _feed(self, data: bytes) -> None:
        assert self.session is not None
        self.session.feed(data.hex().upper().encode() if self.text_replies else data)

    def _reply_to_data(self) -> None:
        self.reply_times.append(time.perf_counter())
        self._feed(protocol.ACK)

    def _verify(self) -> None:
        assert self.session is not None
        loop = asyncio.get_running_loop()
        ok = self.crc_ok and bytes(self.stored) == IMAGE
        if not ok:
            self._feed(bytes.fromhex("EEEE"))
        elif self.pass_reply:
            self._feed(protocol.PASS)
            loop.call_later(0.05, self.session.link_lost)  # resets 0.5 s later on the real charger
        else:
            self.session.link_lost()

    async def write(self, packet: bytes) -> None:
        assert self.session is not None
        self.sent.append(packet)
        self.sent_times.append(time.perf_counter())
        loop = asyncio.get_running_loop()
        if packet[0] in (0xFB, 0x07):
            self.data_times.append(time.perf_counter())
            number = len(self.data_times)
            self.stored += packet[3:]
            if self.fail_at_packet == number:
                loop.call_soon(self._feed, bytes.fromhex("EEEE"))
            elif number not in self.lose_ack:
                loop.call_later(self.reply_delay_s, self._reply_to_data)
        elif packet == protocol.MODE_1_FRAME:
            mode = self.modes.pop(0) if len(self.modes) > 1 else self.modes[0]
            if mode is not None:
                loop.call_soon(self._feed, protocol.MODE_REPLY_PREFIX + bytes([0, 0, 0, mode]))
        elif packet == protocol.ARM_FRAME:
            loop.call_soon(self._feed, protocol.ARM_FRAME)
        elif packet == protocol.INIT:
            self.inits += 1
            self.stored.clear()  # 03 20 20 deletes any old partial file
            loop.call_soon(self._feed, protocol.ACK)
        elif packet[0] == 0x0B:
            loop.call_soon(self._feed, protocol.ACK)
        elif packet == protocol.SYNC:
            loop.call_soon(self._feed, protocol.SYNC_OK)
        elif packet == protocol.START:
            if self.start_reply:
                loop.call_later(self.start_reply_delay_s, self._feed, self.start_reply)
        elif packet == protocol.VERIFY:
            loop.call_soon(self._verify)

    def sent_steps(self) -> list[bytes]:
        """Every non-data packet, in order."""
        return [p for p in self.sent if p[0] not in (0xFB, 0x07)]


def run_update(charger: Charger, **changes: object) -> tuple[bool | Exception, UpdateSession, list]:
    events: list[trace.PacketEvent] = []

    async def main() -> tuple[bool | Exception, UpdateSession]:
        session = UpdateSession(
            IMAGE, dataclasses.replace(SETTINGS, **changes), charger.write,
            on_stage=lambda _stage: None, on_progress=lambda _sent, _total: None,
            on_log=lambda _level, _text: None, on_packet=events.append)
        charger.session = session
        try:
            return await session.run(), session
        except UpdateError as exc:
            return exc, session

    result, session = asyncio.run(main())
    return result, session, events


class ModeSelectTest(unittest.TestCase):
    """Software Update selects mode 1 before ARM (App spec 7: byte 7 of the reply must be 01)."""

    def test_mode_1_is_selected_before_arm(self) -> None:
        charger = Charger()
        result, session, _ = run_update(charger)
        self.assertIs(result, True)
        steps = charger.sent_steps()
        self.assertEqual(steps[0], bytes.fromhex("10ACE70100000001"))
        self.assertEqual(steps[1], protocol.ARM_FRAME)
        self.assertEqual(session.mode, 1)

    def test_the_rest_of_the_flow_is_unchanged(self) -> None:
        charger = Charger()
        run_update(charger)
        steps = charger.sent_steps()
        self.assertEqual(steps[2:], [protocol.INIT, protocol.file_info_packet(len(IMAGE), protocol.crc32(IMAGE)),
                                     protocol.SYNC, protocol.START, protocol.VERIFY])
        self.assertEqual(charger.sent[charger.sent.index(protocol.VERIFY) - 1][:3],
                         bytes.fromhex("0700 24".replace(" ", "")))  # VERIFY right after the last data
        self.assertEqual(bytes(charger.stored), IMAGE)

    def test_data_packets_carry_00_in_byte_1(self) -> None:
        charger = Charger()
        run_update(charger)
        data = [p for p in charger.sent if p[0] in (0xFB, 0x07)]
        self.assertEqual(len(data), PACKETS)
        self.assertTrue(all(p[1] == 0x00 and p[2] == 0x24 for p in data))
        self.assertEqual(data[0][:3], bytes.fromhex("FB0024"))
        self.assertEqual(protocol.data_packet(bytes(4)), bytes.fromhex("07002400000000"))

    def test_file_info_is_the_new_documents_frame(self) -> None:
        # App spec 3.2 worked example: 711,904 bytes (0x000ADCE0), CRC-32 0x677A57BE.
        self.assertEqual(protocol.file_info_packet(711_904, 0x677A57BE).hex(" ").upper(),
                         "0B 00 21 00 00 00 00 00 0A DC E0 00 67 7A 57 BE")

    def test_a_hex_text_mode_reply_is_accepted(self) -> None:
        result, session, _ = run_update(Charger(text_replies=True))
        self.assertIs(result, True)
        self.assertEqual(session.mode, 1)

    def test_mode_locked_waits_and_tries_again(self) -> None:
        charger = Charger(modes=(0, 0, 1))
        result, session, events = run_update(charger)
        self.assertIs(result, True)
        self.assertEqual(charger.sent_steps()[:4], [protocol.MODE_1_FRAME] * 3 + [protocol.ARM_FRAME])
        self.assertEqual(sum(e.kind == trace.RETRY and e.step == "MODE" for e in events), 2)

    def test_mode_locked_for_too_long_fails_before_arm(self) -> None:
        charger = Charger(modes=(0,))
        result, _, _ = run_update(charger)
        self.assertIsInstance(result, UpdateError)
        self.assertIn(trace.CAUSES["MODE_LOCKED"], str(result))
        self.assertNotIn(protocol.ARM_FRAME, charger.sent)

    def test_firmware_without_modes_continues_with_the_acked_update(self) -> None:
        charger = Charger(modes=(None,))
        result, session, events = run_update(charger)
        self.assertIs(result, True)
        self.assertIsNone(session.mode)
        self.assertEqual(charger.sent_steps()[:3], [protocol.MODE_1_FRAME] * SETTINGS.arm_retries
                         + [protocol.ARM_FRAME])
        self.assertTrue(any(e.kind == trace.INFO and "35.32.10.1" in e.note for e in events))


class StartTest(unittest.TestCase):
    """START is CC 00 00 00 00 with no reply; the app waits 200 ms (App spec 3.2 / 6.3)."""

    def test_start_is_the_5_byte_frame(self) -> None:
        self.assertEqual(protocol.START, bytes.fromhex("CC00000000"))
        self.assertEqual(protocol.START_DELAY_S, 0.2)

    def test_no_reply_is_needed_and_data_waits_200_ms(self) -> None:
        charger = Charger()
        self.assertIs(run_update(charger)[0], True)
        start = charger.sent.index(protocol.START)
        self.assertEqual(charger.sent[start + 1][0], 0xFB)
        waited = charger.sent_times[start + 1] - charger.sent_times[start]
        self.assertGreaterEqual(waited, protocol.START_DELAY_S - 0.02)  # Windows timers wake early

    def test_a_reply_from_older_firmware_is_discarded(self) -> None:
        for text in (False, True):
            with self.subTest(text_replies=text):
                charger = Charger(start_reply=bytes(5), start_reply_delay_s=0.05, text_replies=text)
                result, _, _ = run_update(charger)
                self.assertIs(result, True)
                self.assertEqual(bytes(charger.stored), IMAGE)

    def test_ee_aa_after_start_fails(self) -> None:
        result, _, _ = run_update(Charger(start_reply=bytes.fromhex("EEAA")))
        self.assertIsInstance(result, UpdateError)
        self.assertIn(trace.CAUSES["EEAA"], str(result))


class RestartTest(unittest.TestCase):
    """Mode 1: no 00 CC within the timeout -> restart from 03 20 20, never resend the packet."""

    def test_a_lost_ack_restarts_from_init_and_completes(self) -> None:
        charger = Charger(lose_ack=(5,))
        result, session, events = run_update(charger, packet_retries=3)
        self.assertIs(result, True)
        self.assertEqual(charger.inits, 2)
        self.assertEqual(session.restarts, 1)
        self.assertEqual(len(charger.data_times), 5 + PACKETS)  # 5 before the stall, then all again
        self.assertEqual(bytes(charger.stored), IMAGE)
        # Not resent: the packet after the stalled one is INIT, not the same data packet again.
        stalled = [i for i, p in enumerate(charger.sent) if p[0] in (0xFB, 0x07)][4]
        self.assertEqual(charger.sent[stalled + 1], protocol.INIT)
        retry = [e for e in events if e.kind == trace.RETRY]
        self.assertEqual(len(retry), 1)
        self.assertIn("03 20 20", retry[0].note)
        self.assertEqual(protocol.MODE_1_FRAME, charger.sent_steps()[0])
        self.assertEqual(charger.sent.count(protocol.ARM_FRAME), 1)  # mode and ARM are not repeated

    def test_the_ack_timeout_is_the_setting(self) -> None:
        charger = Charger(lose_ack=(3,))
        run_update(charger, packet_retries=1, packet_timeout_s=0.3)
        index = [i for i, p in enumerate(charger.sent) if p[0] in (0xFB, 0x07)][2]
        self.assertEqual(charger.sent[index + 1], protocol.INIT)
        waited = charger.sent_times[index + 1] - charger.sent_times[index]
        self.assertGreaterEqual(waited, 0.28)  # Windows timers can wake a few ms early
        self.assertLess(waited, 0.3 + 0.25)

    def test_no_restarts_ends_the_update_at_the_first_lost_ack(self) -> None:
        charger = Charger(lose_ack=(3,))
        result, _, _ = run_update(charger, packet_retries=0)
        self.assertIsInstance(result, UpdateError)
        self.assertIn(trace.CAUSES["NO_ACK_STOP"], str(result))
        self.assertEqual(len(charger.data_times), 3)
        self.assertEqual(charger.inits, 1)

    def test_restarts_run_out(self) -> None:
        charger = Charger(lose_ack=(2, 4, 6))
        result, session, _ = run_update(charger, packet_retries=2)
        self.assertIsInstance(result, UpdateError)
        self.assertIn(trace.CAUSES["DATA_STUCK"], str(result))
        self.assertEqual(session.restarts, 2)
        self.assertEqual(charger.inits, 3)

    def test_the_default_timeout_is_the_specification_s(self) -> None:
        from ble_ate import config
        self.assertEqual(protocol.DATA_ACK_TIMEOUT_S, 2.0)
        self.assertEqual(config.OTA_PACKET_TIMEOUT_S, protocol.DATA_ACK_TIMEOUT_S)


class VerifyTest(unittest.TestCase):
    def test_pass_reply_is_success_and_waits_for_the_reset(self) -> None:
        charger = Charger(pass_reply=True)
        result, session, events = run_update(charger)
        self.assertIs(result, True)
        self.assertTrue(session._link_lost.is_set())  # returned only after the link dropped
        self.assertTrue(any("24 24 24" in e.note for e in events if e.kind == trace.INFO))

    def test_link_drop_without_reply_is_success(self) -> None:
        self.assertIs(run_update(Charger())[0], True)

    def test_crc_rejection_fails(self) -> None:
        result, _, events = run_update(Charger(crc_ok=False))
        self.assertIsInstance(result, UpdateError)
        fail = next(e for e in events if e.kind == trace.FAIL)
        self.assertEqual(fail.step, "VERIFY")
        self.assertIn(trace.CAUSES["EEEE_VERIFY"], fail.note)  # FirmwareBrownoutRunner looks for this

    def test_ee_ee_during_data_fails(self) -> None:
        result, _, _ = run_update(Charger(fail_at_packet=4))
        self.assertIsInstance(result, UpdateError)
        self.assertIn(trace.CAUSES["EEEE_DATA"], str(result))


class AckSessionGapTest(unittest.TestCase):
    """The gap setting in Software Update and Firmware Brownout: on top of the ACK, never instead of it."""

    def test_a_fast_ack_waits_out_the_gap(self) -> None:
        charger = Charger(reply_delay_s=0.001)
        self.assertIs(run_update(charger)[0], True)
        gaps = [b - a for a, b in zip(charger.data_times, charger.data_times[1:])]
        self.assertGreaterEqual(min(gaps), GAP_S)

    def test_a_slow_ack_is_still_waited_for(self) -> None:
        charger = Charger(reply_delay_s=GAP_S * 2)
        self.assertIs(run_update(charger)[0], True)
        for next_packet, ack in zip(charger.data_times[1:], charger.reply_times):
            self.assertGreaterEqual(next_packet, ack)  # never sent before the previous packet's ACK

    def test_zero_gap_adds_no_wait(self) -> None:
        charger = Charger(reply_delay_s=0.001)
        self.assertIs(run_update(charger, data_gap_s=0.0)[0], True)
        total = charger.data_times[-1] - charger.data_times[0]
        self.assertLess(total, GAP_S * (len(charger.data_times) - 1))


if __name__ == "__main__":
    unittest.main()
