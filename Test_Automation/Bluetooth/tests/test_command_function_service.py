"""BLE Command Function service against a simulated charger, on a fake clock (no BLE, no Qt)."""
from __future__ import annotations

import heapq
import itertools
import sys
import unittest
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ble_ate.command_function import codec, operations, registry, sequences  # noqa: E402
from ble_ate.command_function.service import CommandService, Outcome, Result  # noqa: E402
from ble_ate.command_function.settings import Settings  # noqa: E402

REG = registry.load()
SETTINGS = Settings(response_timeout_ms=2000, frame_gap_ms=100, retries=0, reboot_drop_grace_s=15)


class Clock:
    def __init__(self) -> None:
        self.t = 0.0
        self._queue: list[tuple[float, int, list]] = []
        self._seq = itertools.count()

    def now(self) -> float:
        return self.t

    def call_later(self, seconds: float, fn: Callable[[], None]):
        cell = [fn]
        heapq.heappush(self._queue, (self.t + seconds, next(self._seq), cell))

        class Handle:
            def cancel(self_inner) -> None:
                cell[0] = None
        return Handle()

    def run(self, until: float = 1e9) -> None:
        while self._queue and self._queue[0][0] <= until:
            due, _seq, cell = heapq.heappop(self._queue)
            self.t = max(self.t, due)
            if cell[0] is not None:
                cell[0]()
        self.t = max(self.t, min(until, self.t if not self._queue else until))


class Charger:
    """Answers each frame through ``respond`` (frame -> reply bytes, or None for silence)."""

    def __init__(self, clock: Clock, respond: Callable[[bytes], bytes | list[bytes] | None]) -> None:
        self.clock, self.respond = clock, respond
        self.sent: list[tuple[float, bytes]] = []
        self.service: CommandService | None = None

    def write(self, frame: bytes) -> None:
        self.sent.append((self.clock.t, frame))
        reply = self.respond(frame)
        if reply is None:
            return
        parts = reply if isinstance(reply, list) else [reply]
        for i, part in enumerate(parts):
            self.clock.call_later(0.02 * (i + 1), lambda p=part: self.service.on_rx(p))


def echo(frame: bytes) -> bytes:
    return frame


def make(respond: Callable[[bytes], bytes | list[bytes] | None], settings: Settings = SETTINGS):
    clock = Clock()
    charger = Charger(clock, respond)
    outcomes: list[Outcome] = []
    service = CommandService(REG, charger.write, clock, settings, on_finished=outcomes.append)
    charger.service = service
    service.on_link(True)
    return clock, charger, service, outcomes


class Basics(unittest.TestCase):
    def test_get_float(self) -> None:
        clock, charger, service, outcomes = make(lambda f: f[:4] + codec.encode_float32(230.5))
        self.assertEqual(service.get(REG.by_id("0x0A"), 0x00), "")
        clock.run()
        self.assertEqual(charger.sent[0][1], bytes.fromhex("10AC0A0000000000"))
        self.assertEqual(outcomes[-1].result, Result.OK)
        self.assertEqual(outcomes[-1].text, "230.5")

    def test_reply_as_hex_text(self) -> None:
        clock, _c, service, outcomes = make(lambda f: (f[:4] + codec.encode_float32(100.0)).hex().upper().encode())
        service.get(REG.by_id("0x0A"), 0x00)
        clock.run()
        self.assertEqual(outcomes[-1].text, "100")

    def test_rejected(self) -> None:
        clock, _c, service, outcomes = make(lambda f: f[:4] + b"\xFF" * 4)
        service.send(REG.by_id("0x32"), "SET", [codec.build_frame(0x32, 0x01, codec.encode_uint32(1))])
        clock.run()
        self.assertEqual(outcomes[-1].result, Result.REJECTED)

    def test_timeout(self) -> None:
        clock, _c, service, outcomes = make(lambda f: None)
        service.get(REG.by_id("0x0A"), 0x00)
        clock.run()
        self.assertEqual(outcomes[-1].result, Result.TIMEOUT)
        self.assertAlmostEqual(clock.t, 2.0, places=2)

    def test_retry_then_reply(self) -> None:
        calls = []

        def respond(frame: bytes) -> bytes | None:
            calls.append(frame)
            return None if len(calls) == 1 else frame[:4] + codec.encode_float32(1.0)
        clock, charger, service, outcomes = make(respond, Settings(retries=1))
        service.get(REG.by_id("0x0A"), 0x00)
        clock.run()
        self.assertEqual(len(charger.sent), 2)
        self.assertEqual(outcomes[-1].result, Result.OK)

    def test_mismatched_reply_ignored_until_the_right_one(self) -> None:
        clock, _c, service, outcomes = make(
            lambda f: [bytes.fromhex("10AC52002327 0404".replace(" ", "")), f[:4] + codec.encode_float32(2.0)])
        service.get(REG.by_id("0x0A"), 0x00)
        clock.run()
        self.assertEqual((outcomes[-1].result, outcomes[-1].text), (Result.OK, "2"))

    def test_reply_split_over_notifications(self) -> None:
        clock, _c, service, outcomes = make(lambda f: [f[:3], f[3:4] + b"\x42", b"\xC8\x00\x00"])
        service.get(REG.by_id("0x0A"), 0x00)
        clock.run()
        self.assertEqual(outcomes[-1].text, "100")

    def test_long_reply_collected(self) -> None:
        clock, _c, service, outcomes = make(lambda f: [f[:4] + b"ABCD", b"EFGHIJ"])
        service.get(REG.by_id("0xE1"), REG.by_id("0xE1").get_options[0].value)
        clock.run()
        entry = outcomes[-1].entries[-1]
        self.assertEqual(entry.rx[4:], b"ABCDEFGHIJ")

    def test_echo_only(self) -> None:
        clock, _c, service, outcomes = make(echo)
        service.get(REG.by_id("0x02"), 0x00)
        clock.run()
        self.assertEqual(outcomes[-1].result, Result.ECHO)
        clock, _c, service, outcomes = make(lambda f: f[:4] + b"\x00\x00\x00\x01")
        service.get(REG.by_id("0x02"), 0x00)
        clock.run()
        self.assertEqual(outcomes[-1].result, Result.ERROR)

    def test_frame_gap(self) -> None:
        clock, charger, service, _o = make(echo)
        service.send(REG.by_id("0x4A"), "SET", list(operations.ascii_plan(REG.by_id("0x4A"), "ABCDEFGH").frames))
        clock.run()
        times = [t for t, _f in charger.sent]
        self.assertEqual(len(times), 4)
        self.assertTrue(all(b - a >= 0.1 - 1e-9 for a, b in zip(times, times[1:])), times)

    def test_one_request_at_a_time_and_blockers(self) -> None:
        clock, _c, service, _o = make(echo)
        service.get(REG.by_id("0x0A"), 0)
        self.assertIn("Busy", service.get(REG.by_id("0x0B"), 0))
        clock.run()
        service._blocker = lambda: "A terminal command is waiting for its response."
        self.assertIn("terminal", service.get(REG.by_id("0x0B"), 0))
        service.on_link(False)
        self.assertEqual(service.get(REG.by_id("0x0B"), 0), "Not connected to a charger.")


class Verify(unittest.TestCase):
    def charger(self, stored: dict[int, bytes], clamp: Callable[[bytes], bytes] = lambda d: d):
        def respond(frame: bytes) -> bytes:
            if frame[3] & 1:                         # SET sub-index (0x01, 0x03 ...): store, echo
                stored[frame[3] - 1] = clamp(frame[4:8])
                return frame
            return frame[:4] + stored.get(frame[3], bytes(4))
        return respond

    def test_set_verify_pass(self) -> None:
        stored: dict[int, bytes] = {}
        clock, _c, service, outcomes = make(self.charger(stored))
        service.send(REG.by_id("0x10"), "SET", [codec.build_frame(0x10, 0x01, codec.encode_float32(265.0))], verify=True)
        clock.run()
        self.assertEqual(outcomes[-1].result, Result.VERIFY_PASS)
        self.assertEqual([e.op for e in outcomes[-1].entries], ["SET", "GET"])

    def test_set_verify_fail(self) -> None:
        clock, _c, service, outcomes = make(self.charger({}, clamp=lambda d: codec.encode_float32(100.0)))
        service.send(REG.by_id("0x10"), "SET", [codec.build_frame(0x10, 0x01, codec.encode_float32(265.0))], verify=True)
        clock.run()
        self.assertEqual(outcomes[-1].result, Result.VERIFY_FAIL)

    def test_clamped_command_reads_back_after_plain_set(self) -> None:
        clock, _c, service, outcomes = make(self.charger({}, clamp=lambda d: codec.encode_float32(100.0)))
        service.send(REG.by_id("0xE3"), "SET", [codec.build_frame(0xE3, 0x01, codec.encode_float32(150.0))])
        clock.run()
        self.assertEqual(outcomes[-1].result, Result.OK)
        self.assertIn("applied value 100", outcomes[-1].text)
        self.assertIn("differs", outcomes[-1].text)

    def test_high_low_read_back_sub(self) -> None:
        stored: dict[int, bytes] = {}

        def respond(frame: bytes) -> bytes:
            if frame[3] in (0x01, 0x02):
                stored[{0x01: 0x00, 0x02: 0x10}[frame[3]]] = frame[4:8]
                return frame
            return frame[:4] + stored.get(frame[3], bytes(4))
        clock, charger, service, outcomes = make(respond)
        service.send(REG.by_id("0x04"), "SET", [codec.build_frame(0x04, 0x02, codec.encode_float32(1.5))], verify=True)
        clock.run()
        self.assertEqual(charger.sent[-1][1][3], 0x10)            # Set_Low 0x02 is read back with Get_Low 0x10
        self.assertEqual(outcomes[-1].result, Result.VERIFY_PASS)

    def test_echo_only_verify_is_the_echo(self) -> None:
        clock, charger, service, outcomes = make(echo)
        service.send(REG.by_id("0x44"), "SET", [codec.build_frame(0x44, 0x01, codec.encode_float32(1.0))], verify=True)
        clock.run()
        self.assertEqual(outcomes[-1].result, Result.VERIFY_PASS)
        self.assertEqual(len(charger.sent), 1)

    def test_ascii_verify(self) -> None:
        stored: dict[int, bytes] = {}

        def respond(frame: bytes) -> bytes:
            if frame[3] & 1:
                stored[frame[3] - 1] = frame[4:8]
                return frame
            return frame[:4] + stored.get(frame[3], bytes(4))
        clock, _c, service, outcomes = make(respond)
        plan = operations.ascii_plan(REG.by_id("0x4A"), "CARD1234")
        service.send(REG.by_id("0x4A"), "SET", list(plan.frames), verify=True)
        clock.run()
        self.assertEqual(outcomes[-1].result, Result.VERIFY_PASS, outcomes[-1].text)


class Reboot(unittest.TestCase):
    def test_waits_for_drop_and_reconnect(self) -> None:
        clock, charger, service, outcomes = make(lambda f: None)       # reboots without replying
        service.send(REG.by_id("0x3B"), "ACTION", [codec.build_frame(0x3B, 0x01)])
        clock.run(until=1.0)
        service.on_link(False)                                         # the charger goes away
        clock.run(until=3.0)
        self.assertEqual(service.state, "waiting_reconnect")
        self.assertIn("Waiting", service.get(REG.by_id("0x0A"), 0))     # nothing else is sent meanwhile
        clock.run(until=40.0)
        self.assertEqual(service.state, "waiting_reconnect")
        service.on_link(True)
        clock.run()
        self.assertEqual(service.state, "idle")
        self.assertIn("reconnected", outcomes[-1].text)
        self.assertEqual(len(charger.sent), 1)

    def test_no_drop_within_grace(self) -> None:
        clock, _c, service, outcomes = make(echo)
        service.send(REG.by_id("0x53"), "ACTION", [sequences.RESTORE_DEFAULTS])
        clock.run()
        self.assertEqual(service.state, "idle")
        self.assertIn("did not drop", outcomes[-1].text)
        self.assertGreaterEqual(clock.t, SETTINGS.reboot_drop_grace_s)

    def test_rejected_reboot_command_does_not_wait(self) -> None:
        clock, _c, service, outcomes = make(lambda f: f[:4] + b"\xFF" * 4)
        service.send(REG.by_id("0x53"), "ACTION", [sequences.RESTORE_DEFAULTS])
        clock.run(until=1.0)
        self.assertEqual(outcomes[-1].result, Result.REJECTED)
        self.assertEqual(service.state, "idle")

    def test_ble_name_waits_only_after_sub_31(self) -> None:
        clock, charger, service, outcomes = make(echo)
        plan = operations.ascii_plan(REG.by_id("0x5B"), "BLENAMESET01")
        service.send(REG.by_id("0x5B"), "SET", list(plan.frames))
        clock.run(until=0.5)
        self.assertEqual(service.state, "waiting_reconnect")
        self.assertEqual(len(charger.sent), 4)
        service.on_link(False)
        service.on_link(True)
        clock.run()
        self.assertEqual(service.state, "idle")

    def test_cancel_stops_waiting(self) -> None:
        clock, _c, service, outcomes = make(lambda f: None)
        service.send(REG.by_id("0x3B"), "ACTION", [codec.build_frame(0x3B, 0x01)])
        clock.run(until=3.0)
        service.on_link(False)
        clock.run(until=4.0)
        service.cancel()
        self.assertEqual(service.state, "idle")
        self.assertEqual(outcomes[-1].result, Result.ERROR)


class Sequences(unittest.TestCase):
    def test_session_frames(self) -> None:
        self.assertEqual(sequences.session_frame(True, sequences.password_byte("87", SETTINGS)),
                         bytes.fromhex("10AC3C0101870000"))
        self.assertEqual(sequences.session_frame(False, 0x87), bytes.fromhex("10AC3C0110870000"))
        with self.assertRaises(codec.CodecError):
            sequences.password_byte("1234567", SETTINGS)

    def test_wifi_scan(self) -> None:
        ssid = b"Lab-AP".ljust(32, b"\0")

        def respond(frame: bytes) -> bytes:
            if frame[3] == 0x00:
                return frame[:4] + b"\x01\x00\x00\x00"           # running
            if frame[3] == 0xFF:
                return frame[:4] + b"\x03\x02\x00\x00"           # state 3, 2 results
            return frame[:4] + bytes((frame[3], 0xC4, 0x03, 0x06)) + ssid
        clock, charger, service, outcomes = make(respond)
        service.run("Wi-Fi scan", sequences.wifi_scan_job(service, REG, SETTINGS))
        clock.run()
        networks = outcomes[-1].data
        self.assertEqual([n.ssid for n in networks], ["Lab-AP", "Lab-AP"])
        self.assertEqual(networks[0].rssi, -60)
        poll_at = next(t for t, f in charger.sent if f[3] == 0xFF)
        self.assertGreaterEqual(poll_at, SETTINGS.wifi_scan_wait_ms / 1000)

    def test_appointment(self) -> None:
        stored: dict[int, bytes] = {}

        def respond(frame: bytes) -> bytes:
            if frame[3] == 0x01:
                stored[frame[2]] = frame[4:8]
                return frame
            return frame[:4] + stored.get(frame[2], bytes(4))
        clock, charger, service, outcomes = make(respond)
        time_data, date_data = bytes((0, 0, 30, 22)), bytes((0, 16, 10, 126))
        service.run("Appointment", sequences.appointment_job(service, REG, time_data, date_data, None))
        clock.run()
        self.assertEqual(outcomes[-1].result, Result.VERIFY_PASS, outcomes[-1].text)
        self.assertEqual([codec.to_hex(f[:4]) for _t, f in charger.sent],
                         ["10 AC 6C 01", "10 AC 6D 01", "10 AC 6C 00", "10 AC 6D 00", "10 AC 6E 01"])

    def test_read_all(self) -> None:
        clock, _c, service, outcomes = make(lambda f: f[:4] + codec.encode_float32(1.0))
        commands = [c for c in REG.categories[2].commands if c.get and c.ui_state == "active"]
        service.run("Read all G03", service.job_read_all(commands))
        clock.run()
        self.assertEqual(outcomes[-1].result, Result.OK)
        self.assertEqual(len(outcomes[-1].data), len(commands))


if __name__ == "__main__":
    unittest.main()
