"""Software No Ack: BLE OTA mode 0 (New_No_Ack/*), against the documents' worked examples and a
simulated charger (validation/mode0_sim.py). The ACK update's tests are in test_ack_session.py."""
from __future__ import annotations

import asyncio
import os
import sys
import time
import unittest
import zlib
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ble_ate.ota import protocol_no_ack as p0  # noqa: E402
from ble_ate.ota import trace  # noqa: E402
from ble_ate.ota.session_no_ack import CAUSES, NoAckUpdateError, NoAckUpdateSession  # noqa: E402
from validation.mode0_cases import scaled_settings  # noqa: E402
from validation.mode0_sim import Mode0ChargerSim  # noqa: E402

SCALE = 0.05  # every documented time x 0.05: 1 s NACK interval -> 50 ms, 10 s abort -> 0.5 s
IMAGE = bytes((i * 7 + i // 251) & 0xFF for i in range(10_001))  # 20 packets of 502; size not a multiple of 4
PAYLOAD = 502
TOTAL = p0.packet_total(len(IMAGE), PAYLOAD)


def is_data(frame: bytes) -> bool:
    return len(frame) >= p0.MIN_FRAME and frame[2] == p0.DATA_MARKER and (frame[0] | frame[1] << 8) == len(frame)


def number(frame: bytes) -> int:
    return frame[3] | frame[4] << 8


class Run:
    """One update against the simulated charger, with every frame written and every event kept."""

    def __init__(self, sim: Mode0ChargerSim | None = None, image: bytes = IMAGE, **session_kwargs) -> None:
        self.sim = sim or Mode0ChargerSim(scale=SCALE)
        self.image = image
        self.kwargs = {"payload": PAYLOAD, **session_kwargs}
        self.frames: list[bytes] = []
        self.events: list[trace.PacketEvent] = []
        self.logs: list[str] = []
        self.progress: list[tuple[int, int]] = []
        self.before_write = None  # async hook(frame) -> bool: False = don't write it
        self.session: NoAckUpdateSession | None = None
        self.result: bool | Exception | None = None

    async def _write(self, frame: bytes) -> None:
        self.frames.append(frame)
        if self.before_write is not None and not await self.before_write(frame):
            return
        await self.sim.write(frame)

    def go(self, settings=None) -> Run:
        async def main() -> None:
            self.session = NoAckUpdateSession(
                self.image, self._write, on_stage=lambda _s: None,
                on_progress=lambda a, b: self.progress.append((a, b)),
                on_log=lambda level, text: self.logs.append(f"{level}: {text}"),
                on_packet=self.events.append, settings=settings or scaled_settings(SCALE), **self.kwargs)
            self.sim.notify = self.session.feed
            self.sim.on_disconnect = self.session.link_lost
            self.sim.connect()
            try:
                self.result = await self.session.run()
            except NoAckUpdateError as exc:
                self.result = exc
            finally:
                await self.sim.close()

        asyncio.run(main())
        return self

    @property
    def data_frames(self) -> list[bytes]:
        return [f for f in self.frames if is_data(f)]

    def fail_event(self) -> trace.PacketEvent:
        return next(e for e in self.events if e.kind == trace.FAIL)


class ProtocolTest(unittest.TestCase):
    """The documents' worked examples (App spec 3-4, guide 3, BLE_OTA_MODE.pdf)."""

    def test_crc16_check_value(self) -> None:
        self.assertEqual(p0.crc16(b"123456789"), 0x29B1)
        self.assertEqual(p0.crc16(bytes([0x0B, 0x00, 0x24, 0x05, 0x00, 1, 2, 3, 4])), 0xFDFB)

    def test_worked_packet(self) -> None:
        self.assertEqual(p0.data_packet(5, bytes([1, 2, 3, 4])).hex(" ").upper(), "0B 00 24 05 00 01 02 03 04 FB FD")

    def test_full_and_248_byte_packets(self) -> None:
        full = p0.data_packet(0x0102, bytes(502))
        self.assertEqual((len(full), full[:5].hex(" ").upper()), (509, "FD 01 24 02 01"))
        self.assertEqual(p0.data_packet(0, bytes(248))[:3].hex(" ").upper(), "FF 00 24")

    def test_payload_limits(self) -> None:
        for bad in (b"", bytes(503)):
            with self.assertRaises(ValueError):
                p0.data_packet(0, bad)
        with self.assertRaises(ValueError):
            p0.data_packet(0x10000, b"x")

    def test_size_frame_example(self) -> None:
        self.assertEqual(p0.size_frame(711_904, 0x677A57BE).hex(" ").upper(),
                         "0B 00 21 00 00 00 00 00 0A DC E0 00 67 7A 57 BE")

    def test_file_crc32_pads_with_ff_to_4(self) -> None:
        self.assertEqual(p0.file_crc32(b"\x01\x02\x03\x04\x05"), zlib.crc32(b"\x01\x02\x03\x04\x05\xFF\xFF\xFF"))
        self.assertEqual(p0.file_crc32(b"\x01\x02\x03\x04"), zlib.crc32(b"\x01\x02\x03\x04"))

    def test_settings_frames(self) -> None:
        self.assertEqual(p0.set_mode_frame(0).hex(" ").upper(), "10 AC E7 01 00 00 00 00")
        self.assertEqual(p0.set_mode_frame(1).hex(" ").upper(), "10 AC E7 01 00 00 00 01")
        self.assertEqual(p0.read_mode_frame().hex(" ").upper(), "10 AC E7 00 00 00 00 00")
        self.assertEqual(p0.ARM_FRAME.hex(" ").upper(), "10 AC 41 01 00 00 00 00")

    def test_payload_from_mtu_and_totals(self) -> None:
        self.assertEqual((p0.payload_for_mtu(512), p0.payload_for_mtu(185)), (502, 175))
        self.assertEqual(p0.packet_total(711_904, 502), 1419)  # guide 7

    def test_reply_classifiers(self) -> None:
        nack = bytes.fromhex("00EEC502")
        self.assertTrue(p0.is_nack(nack))
        self.assertEqual(p0.nack_number(nack), 709)  # guide 8: C502 = 709
        self.assertFalse(p0.is_nack(bytes.fromhex("00EEC5")))
        self.assertTrue(p0.is_fail(bytes.fromhex("EEAA")) and p0.is_fail(bytes.fromhex("EEEE")))
        self.assertTrue(p0.is_pass(bytes.fromhex("242424")))
        self.assertTrue(p0.is_ack(bytes.fromhex("00CC")) and p0.is_ready(bytes.fromhex("00CC034040")))
        self.assertFalse(p0.is_ready(bytes.fromhex("00CC")))


class SequenceTest(unittest.TestCase):
    def test_full_update_follows_the_documented_sequence(self) -> None:
        run = Run().go()
        self.assertIs(run.result, True)
        crc = p0.file_crc32(IMAGE)
        expected = [p0.set_mode_frame(0), p0.ARM_FRAME, p0.INIT, p0.size_frame(len(IMAGE), crc), p0.READY,
                    p0.BEGIN_DATA,
                    *[p0.data_packet(n, IMAGE[n * PAYLOAD:(n + 1) * PAYLOAD]) for n in range(TOTAL)],
                    p0.END]
        self.assertEqual(run.frames, expected)
        self.assertEqual(run.sim.installed, IMAGE)  # the real bytes: no FF padding was sent
        self.assertEqual(run.session.stats.outcome, "PASS")
        self.assertEqual(run.progress[-1], (len(IMAGE), len(IMAGE)))

    def test_trace_uses_the_on_air_packet_numbers(self) -> None:
        run = Run().go()
        data = [e for e in run.events if e.kind == trace.TX and e.step == "DATA"]
        self.assertEqual([e.packet for e in data], list(range(TOTAL)))
        self.assertEqual(data[3].offset, 3 * PAYLOAD)

    def test_small_mtu_payload(self) -> None:
        run = Run(payload=175).go()
        self.assertIs(run.result, True)
        self.assertEqual(len(run.data_frames), p0.packet_total(len(IMAGE), 175))
        self.assertEqual(run.sim.installed, IMAGE)

    def test_invalid_inputs_are_refused_before_anything_is_sent(self) -> None:
        for kwargs in ({"payload": 0}, {"payload": 503}):
            with self.assertRaises(ValueError):
                NoAckUpdateSession(IMAGE, None, None, None, None, **kwargs)
        with self.assertRaises(ValueError):
            NoAckUpdateSession(b"", None, None, None, None, payload=502)
        with self.assertRaises(ValueError):
            NoAckUpdateSession(bytes(0x10000 * 2 + 1), None, None, None, None, payload=2)


class RecoveryTest(unittest.TestCase):
    """Go-back-N and the documented app rules (App spec 6.4-6.6)."""

    def test_lost_packet_is_resent_from_the_nack_with_the_same_bytes(self) -> None:
        run = Run()
        dropped: list[int] = []

        async def lose_7(frame: bytes) -> bool:
            if is_data(frame) and number(frame) == 7 and not dropped:
                dropped.append(7)
                return False
            return True

        run.before_write = lose_7
        run.go()
        self.assertIs(run.result, True)
        sevens = [f for f in run.data_frames if number(f) == 7]
        self.assertEqual(len(sevens), 2)
        self.assertEqual(sevens[0], sevens[1])
        self.assertEqual(run.session.stats.rewinds, 1)
        self.assertEqual(run.session.stats.nacks[0][1], 7)
        self.assertEqual(run.sim.installed, IMAGE)
        retry = next(e for e in run.events if e.kind == trace.RETRY)
        self.assertIn("going back to packet 7", retry.note)

    def test_last_packet_lost_is_recovered_at_the_end(self) -> None:
        run = Run()
        state = {"dropped": False}

        async def lose_last(frame: bytes) -> bool:
            if is_data(frame) and number(frame) == TOTAL - 1 and not state["dropped"]:
                state["dropped"] = True
                return False
            return True

        run.before_write = lose_last
        run.go()
        self.assertIs(run.result, True)
        self.assertEqual(run.frames.count(p0.END), 2)  # NACK in reply to the first 03 25 25
        self.assertEqual(run.sim.installed, IMAGE)

    def _stale_nack_run(self, repeat_after_s: float) -> Run:
        """Lose packet 5; the charger's NACK 5 is delivered twice, ``repeat_after_s`` apart."""
        run = Run()
        state = {"dropped": False, "doubled": False}

        async def lose_5(frame: bytes) -> bool:
            if is_data(frame) and number(frame) == 5 and not state["dropped"]:
                state["dropped"] = True
                return False
            return True

        def notify(d: bytes) -> None:
            run.session.feed(d)
            if p0.is_nack(d) and not state["doubled"]:
                state["doubled"] = True
                asyncio.get_running_loop().call_later(repeat_after_s, run.session.feed, d)

        run.before_write = lose_5
        original_connect = run.sim.connect

        def connect() -> None:
            original_connect()
            run.sim.notify = notify

        run.sim.connect = connect
        return run.go()

    def test_a_stale_nack_within_500_ms_is_ignored(self) -> None:
        run = self._stale_nack_run(p0.STALE_NACK_S * SCALE * 0.4)
        self.assertIs(run.result, True)
        self.assertEqual(run.session.stats.rewinds, 1)
        self.assertEqual(run.session.stats.stale_nacks, 1)
        self.assertEqual(len([f for f in run.data_frames if number(f) == 5]), 2)

    def test_a_repeat_nack_after_500_ms_is_acted_on(self) -> None:
        run = self._stale_nack_run(p0.STALE_NACK_S * SCALE * 2.5)
        self.assertIs(run.result, True)
        self.assertEqual(run.session.stats.stale_nacks, 0)
        self.assertGreaterEqual(len([f for f in run.data_frames if number(f) == 5]), 2)
        self.assertEqual(run.sim.installed, IMAGE)

    def test_write_error_mid_transfer_keeps_going(self) -> None:
        sim = Mode0ChargerSim(scale=SCALE)
        failed: list[int] = []

        def fail_packet_4(frame: bytes) -> bool:
            if is_data(frame) and number(frame) == 4 and not failed:
                failed.append(4)
                return True
            return False

        sim.fail_write = fail_packet_4
        run = Run(sim).go()
        self.assertIs(run.result, True)
        self.assertEqual(run.session.stats.write_errors, 1)
        self.assertEqual(sim.installed, IMAGE)

    def test_pause_shorter_than_10_s_resumes_at_the_nack(self) -> None:
        run = Run()

        async def pause_at_8(frame: bytes) -> bool:
            if is_data(frame) and number(frame) == 8 and not getattr(run, "paused", False):
                run.paused = True
                await asyncio.sleep(9 * SCALE)  # 9 s: NACKs every second, no EE AA
                return False
            return True

        run.before_write = pause_at_8
        run.go()
        self.assertIs(run.result, True)
        self.assertGreaterEqual(len([n for _t, n in run.session.stats.nacks if n == 8]), 6)
        self.assertEqual(run.sim.installed, IMAGE)

    def test_unexpected_notifications_are_ignored(self) -> None:
        run = Run()

        async def chatter(frame: bytes) -> bool:
            if is_data(frame) and number(frame) in (2, 9):
                for junk in (bytes.fromhex("00CC"), bytes.fromhex("10AC5200000000AA"), b"\x99", bytes.fromhex("0000000000")):
                    asyncio.get_running_loop().call_soon(run.session.feed, junk)
            return True

        run.before_write = chatter
        run.go()
        self.assertIs(run.result, True)
        self.assertEqual(run.session.stats.rewinds, 0)


class StartTest(unittest.TestCase):
    """Mode select, arm and handshake (App spec 6.2-6.3)."""

    def test_mode_still_locked_from_an_armed_update_is_waited_out(self) -> None:
        sim = Mode0ChargerSim(scale=SCALE)
        sim.mode, sim.armed, sim.stage = p0.MODE_1, True, "armed"  # an earlier update left armed in mode 1
        sim.last_progress = time.monotonic()
        run = Run(sim).go()
        self.assertIs(run.result, True)
        self.assertGreaterEqual(run.session.stats.mode_locked, 1)
        self.assertGreaterEqual(run.frames.count(p0.set_mode_frame(0)), 2)

    def test_arm_refused_while_booting_is_retried(self) -> None:
        sim = Mode0ChargerSim(scale=SCALE)
        sim.booted_at = time.monotonic()  # BLE just came up after a reboot
        sim.available_at = sim.booted_at
        run = Run(sim).go()
        self.assertIs(run.result, True)
        self.assertGreaterEqual(run.session.stats.arm_refusals, 1)

    def test_arm_refused_for_60_s_means_charging(self) -> None:
        run = Run(Mode0ChargerSim(scale=SCALE, charging=True)).go()
        self.assertIsInstance(run.result, NoAckUpdateError)
        self.assertIn(CAUSES["BUSY"], str(run.result))
        self.assertNotIn(p0.INIT, run.frames)
        # Every 3 s for 60 s: about 20 refusals (scaled timers on Windows can wake a few ms early).
        expected = p0.ARM_WAIT_S / p0.ARM_RETRY_S
        self.assertTrue(0.8 * expected <= run.session.stats.arm_refusals <= 1.3 * expected,
                        run.session.stats.arm_refusals)

    def test_no_reply_to_the_mode_command(self) -> None:
        sim = Mode0ChargerSim(scale=SCALE)
        sim.lose_notification = lambda _d: True  # e.g. firmware older than mode 0
        run = Run(sim).go()
        self.assertIsInstance(run.result, NoAckUpdateError)
        self.assertIn(CAUSES["NO_MODE_REPLY"], str(run.result))
        self.assertEqual(run.frames, [p0.set_mode_frame(0)])

    def test_a_dropped_handshake_frame_restarts_from_03_20_20(self) -> None:
        sim = Mode0ChargerSim(scale=SCALE)
        lost: list[bytes] = []

        def lose_first_0b(frame: bytes) -> bool:
            if frame[:3] == bytes([0x0B, 0x00, 0x21]) and not lost:
                lost.append(frame)
                return True
            return False

        sim.lose_frame = lose_first_0b
        run = Run(sim).go()
        self.assertIs(run.result, True)
        self.assertEqual(run.frames.count(p0.INIT), 2)
        self.assertEqual(run.session.stats.handshake_attempts, 2)

    def test_handshake_fails_after_3_attempts(self) -> None:
        sim = Mode0ChargerSim(scale=SCALE)
        sim.lose_frame = lambda frame: frame == p0.READY
        run = Run(sim).go()
        self.assertIsInstance(run.result, NoAckUpdateError)
        self.assertIn(CAUSES["HANDSHAKE"], str(run.result))
        self.assertEqual(run.frames.count(p0.INIT), p0.HANDSHAKE_ATTEMPTS)
        self.assertFalse(run.data_frames)


class FailureTest(unittest.TestCase):
    def test_wrong_crc32_is_rejected_at_the_end(self) -> None:
        run = Run(declared_crc=p0.file_crc32(IMAGE) ^ 1).go()
        self.assertIsInstance(run.result, NoAckUpdateError)
        fail = run.fail_event()
        self.assertEqual(fail.step, "VERIFY")
        self.assertIn(CAUSES["REJECTED"], fail.note)  # NoAckBrownoutRunner looks for this
        self.assertEqual(run.sim.calculated_crc, p0.file_crc32(IMAGE))  # the transfer itself was byte-perfect
        self.assertIsNone(run.sim.installed)
        self.assertEqual(len([e for e in run.events if e.kind == trace.FAIL]), 1)

    def test_size_too_small_aborts_during_the_data(self) -> None:
        run = Run(declared_size=len(IMAGE) - 600).go()
        self.assertIsInstance(run.result, NoAckUpdateError)
        self.assertEqual(run.fail_event().step, "DATA")
        self.assertIn(CAUSES["EEEE_DATA"], str(run.result))
        self.assertNotIn(p0.END, run.frames)

    def test_size_too_large_is_a_nack_past_the_end(self) -> None:
        run = Run(declared_size=len(IMAGE) + 1000).go()
        self.assertIsInstance(run.result, NoAckUpdateError)
        self.assertEqual(run.session.stats.outcome, "NACK_PAST_END")
        self.assertIn(CAUSES["SIZE_MISMATCH"], str(run.result))

    def test_silence_over_10_s_is_ee_aa(self) -> None:
        run = Run()

        async def stall_at_6(frame: bytes) -> bool:
            if is_data(frame) and number(frame) == 6:
                await asyncio.sleep(12 * SCALE)
                return False
            return True

        run.before_write = stall_at_6
        run.go()
        self.assertIsInstance(run.result, NoAckUpdateError)
        self.assertIn("EE AA", str(run.result))
        self.assertIn(CAUSES["EEAA"], str(run.result))

    def test_disconnect_mid_transfer_stops_at_once(self) -> None:
        run = Run()

        async def drop_at_10(frame: bytes) -> bool:
            if is_data(frame) and number(frame) == 10:
                run.sim.drop_link()
                return False
            return True

        run.before_write = drop_at_10
        run.go()
        self.assertIsInstance(run.result, NoAckUpdateError)
        self.assertEqual(run.session.stats.outcome, "DISCONNECTED")
        self.assertIn(CAUSES["LINK_LOST"], str(run.result))
        self.assertLessEqual(len(run.data_frames), 12)
        self.assertNotIn(p0.END, run.frames)

    def test_disconnect_right_after_03_25_25_means_probably_passed(self) -> None:
        sim = Mode0ChargerSim(scale=SCALE)
        sim.lose_notification = lambda d: d == p0.PASS  # the charger passes, the 24 24 24 is lost
        run = Run(sim).go()
        self.assertIs(run.result, False)
        self.assertEqual(run.session.stats.outcome, "PASS_NO_REPLY")
        self.assertEqual(sim.installed, IMAGE)

    def test_no_reply_to_03_25_25_after_4_attempts(self) -> None:
        sim = Mode0ChargerSim(scale=SCALE)
        sim.lose_frame = lambda frame: frame == p0.END
        state = {"data": False}

        def quiet_after_data(d: bytes) -> bool:  # nothing comes back once the data has started
            return state["data"]

        async def mark(frame: bytes) -> bool:
            if is_data(frame):
                state["data"] = True
            return True

        sim.lose_notification = quiet_after_data
        run = Run(sim)
        run.before_write = mark
        run.go()
        self.assertIsInstance(run.result, NoAckUpdateError)
        self.assertEqual(run.session.stats.outcome, "TIMEOUT")
        self.assertEqual(run.frames.count(p0.END), p0.END_ATTEMPTS)


class ControllerTest(unittest.TestCase):
    """BleController.start_update_no_ack: payload from the MTU, the file sent as it is, signals."""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def run_controller(self, properties: tuple[str, ...], mtu: int = 512) -> tuple[list, list, Mode0ChargerSim]:
        from ble_ate import ble_controller as bc

        controller = bc.BleController()
        sim = Mode0ChargerSim(scale=SCALE)
        started: list = []
        finished: list = []

        class Char:
            uuid = "49535343-8841-43f4-a8d4-ecbe34729bb3"
            max_write_without_response_size = mtu - 3

        Char.properties = list(properties)

        class Client:
            is_connected = True
            mtu_size = mtu
            address = "AA:BB:CC:DD:EE:FF"

            async def write_gatt_char(self, _char, data, response):
                self.responses.append(response)
                await sim.write(bytes(data))

        client = Client()
        client.responses = []

        async def attach() -> None:
            controller._client, controller._tx_char = client, Char()
            sim.notify = lambda d: controller._on_notify(Char(), bytearray(d))
            sim.connect()

        controller.update_started.connect(lambda total, chunk: started.append((total, chunk)))
        controller.update_finished.connect(lambda ok, msg: finished.append((ok, msg)))
        try:
            asyncio.run_coroutine_threadsafe(attach(), controller._loop).result(5)
            controller.start_update_no_ack(IMAGE)
            deadline = time.monotonic() + 30
            while not finished and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            asyncio.run_coroutine_threadsafe(sim.close(), controller._loop).result(5)
        finally:
            controller._client = None
            controller.shutdown()
        self.responses = client.responses
        return started, finished, sim

    def test_update_through_the_controller(self) -> None:
        started, finished, sim = self.run_controller(("read", "write", "write-without-response"))
        self.assertEqual(started, [(len(IMAGE), 502)])
        self.assertEqual(len(finished), 1)
        self.assertTrue(finished[0][0], finished[0][1])
        self.assertIn("24 24 24", finished[0][1])
        self.assertEqual(sim.installed, IMAGE)
        self.assertTrue(all(self.responses))  # write with response, every time

    def test_payload_follows_the_mtu(self) -> None:
        started, finished, sim = self.run_controller(("write",), mtu=185)
        self.assertEqual(started, [(len(IMAGE), 175)])
        self.assertTrue(finished[0][0])

    def test_write_without_response_only_is_refused(self) -> None:
        started, finished, _sim = self.run_controller(("write-without-response",))
        self.assertEqual(started, [])
        self.assertFalse(finished[0][0])
        self.assertIn("write with response", finished[0][1])


class BrownoutNoAckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def make_runner(self):
        from PySide6.QtCore import QObject, Signal

        from ble_ate.brownout.runner_no_ack import NoAckBrownoutRunner

        class Controller(QObject):
            connection_state_changed = Signal(object, str)
            update_finished = Signal(bool, str)
            update_progress = Signal(int, int)
            update_packet = Signal(object)

            def __init__(self) -> None:
                super().__init__()
                self.sent: list[bytes] = []

            def start_update_no_ack(self, image: bytes) -> None:
                self.sent.append(image)

        class Commands(QObject):
            finished = Signal(object)

        controller = Controller()
        return NoAckBrownoutRunner(controller, Commands(), lambda: []), controller

    def test_the_image_goes_as_it_is(self) -> None:
        from types import SimpleNamespace

        runner, controller = self.make_runner()
        step = SimpleNamespace(image=SimpleNamespace(data=IMAGE))
        runner._steps, runner._order, runner._position = [step], [0], 0
        runner._start_transfer(IMAGE + b"\xFF\xFF\xFF")  # what BrownoutRunner passes: padded to 4
        self.assertEqual(controller.sent, [IMAGE])

    def test_ee_ee_at_the_end_is_a_fail_not_a_retry(self) -> None:
        from ble_ate.brownout.model import BrownoutState

        runner, controller = self.make_runner()
        runner._state = BrownoutState.SENDING_FIRMWARE
        runner._open_trace = lambda: None
        runner._trace_line = lambda _line: None
        controller.update_packet.emit(trace.PacketEvent(kind=trace.FAIL, step="VERIFY",
                                                        note=f"VERIFY: EE EE - cause: {CAUSES['REJECTED']}"))
        self.assertTrue(runner._crc_rejected)
        runner._crc_rejected = False
        controller.update_packet.emit(trace.PacketEvent(kind=trace.FAIL, step="DATA",
                                                        note=f"EE EE - cause: {CAUSES['EEEE_DATA']}"))
        self.assertFalse(runner._crc_rejected)


class MainWindowNoAckTest(unittest.TestCase):
    """Software No Ack starts mode 0 with the unpadded file; Software Update is unchanged."""

    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_start_routes(self) -> None:
        from datetime import datetime

        from ble_ate.ble_controller import BleController
        from ble_ate.firmware import FirmwareImage
        from ble_ate.ui.main_window import MainWindow

        controller = BleController()
        calls: list = []
        controller.start_update_no_ack = lambda data: calls.append(("no_ack", data))
        controller.start_update = lambda data, **kw: calls.append(("ack", data, kw))
        try:
            main = MainWindow(controller)
            image = FirmwareImage(Path("fw.bin"), IMAGE, datetime.now(), zlib.crc32(IMAGE), "")
            main._start_update_no_ack(image)
            main._start_update(image)
            self.assertEqual(calls[0], ("no_ack", IMAGE))
            self.assertEqual(calls[1][0], "ack")
            self.assertEqual(len(calls[1][1]) % 4, 0)  # the ACK update still pads to 4
            self.assertEqual(set(calls[1][2]), {"gap_s"})
            self.assertTrue(main._update_no_ack._gap.isHidden())  # mode 0 has no gap
            self.assertFalse(main._update._gap.isHidden())
            main._shut_down = True
            main.close()
        finally:
            controller.shutdown()


if __name__ == "__main__":
    unittest.main()
