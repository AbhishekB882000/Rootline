"""Software No Ack (ota/no_ack.py) against the reference script's simulated charger (SimLink in
New_No_Ack/Python logic no ack sw update.txt, charger side ported as is), plus the window routing."""
from __future__ import annotations

import asyncio
import os
import sys
import unittest
import zlib
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ble_ate.ota import no_ack as n0  # noqa: E402
from ble_ate.ota import trace  # noqa: E402


class SimCharger:
    """The script's SimLink, charger side: Command_Parser.c / BLE_Module.c logic (2026-12-14)."""

    def __init__(self, charging_for_s: float = 0.0) -> None:
        self.notify = lambda d: None
        self.mode = 0
        self.charging_until = 0.0
        self._charging_for = charging_for_s
        self.installed: bytes | None = None
        self.drop: set[int] = set()        # packet numbers lost on the way (first time only)
        self.writes = 0
        self._task: asyncio.Task | None = None
        self._reset()

    def _now(self) -> float:
        return asyncio.get_running_loop().time() * 1000.0

    def _reset(self) -> None:
        self.dl, self.size, self.crc, self.received = 0, 0, 0, 0
        self.expected, self.nack_sent, self.nack_tick, self.last = 0, False, 0.0, 0.0
        self.file = bytearray()

    def start(self) -> None:
        self.charging_until = asyncio.get_running_loop().time() + self._charging_for
        self._task = asyncio.ensure_future(self._service_loop())

    def stop(self) -> None:
        if self._task:
            self._task.cancel()

    async def write(self, d: bytes) -> None:
        self.writes += 1
        await asyncio.sleep(0)
        if len(d) >= 5 and d[2] == 0x24 and self.dl >= 2:
            n = d[3] | (d[4] << 8)
            if n in self.drop:
                self.drop.discard(n)
                return
        self._rx(bytes(d))

    def _fail(self, code: int) -> None:
        self._reset()
        self.notify(bytes([0xEE, code]))

    def _nack(self, force: bool = False) -> None:
        now = self._now()
        if not force and self.nack_sent and now - self.nack_tick < 1000:
            return
        self.notify(bytes([0x00, 0xEE, self.expected & 0xFF, self.expected >> 8]))
        self.nack_sent, self.nack_tick = True, now

    def _rx(self, d: bytes) -> None:
        if len(d) >= 3 and d[0] == 0x10 and d[1] == 0xAC:
            r = bytearray(d[:8].ljust(8, b"\x00"))
            if d[2] == 0xE7:
                if d[3] == 1 and self.dl == 0:
                    self.mode = 1 if d[7] == 1 else 0
                r[4:8] = bytes([0, 0, 0, self.mode])
            elif d[2] == 0x41:
                if asyncio.get_running_loop().time() < self.charging_until:
                    r[4:8] = b"\xFF" * 4
                elif d[3] == 1:
                    self.dl, self.last = 1, self._now()
            self.notify(bytes(r))
            return
        if self.dl == 0:
            return
        fl = (d[0] | (d[1] << 8)) if self.dl >= 2 and len(d) >= 3 and d[2] == 0x24 else 0
        fl = fl if 8 <= fl <= n0.MAX_FRAME else 0
        if fl and len(d) >= fl:
            self._data(d[:fl])
        elif d[:3] == b"\x03\x20\x20":
            self.size = self.crc = self.received = self.expected = 0
            self.file = bytearray()
            self.notify(n0.REPLY_ACK)
        elif d[:3] == b"\x03\x23\x23":
            self.notify(b"\x00\xCC\x03\x40\x40")
        elif d[:3] == b"\x03\x25\x25":
            if self.mode == 0 and self.dl == 2:
                self._nack(force=True)
            elif n0.file_crc32(bytes(self.file)) == self.crc:
                self.installed = bytes(self.file)
                self.notify(n0.REPLY_PASS)
                self._reset()
            else:
                self._fail(0xEE)
        elif d[0] == 0xCC:
            self.dl, self.last, self.nack_sent = 2, self._now(), False
        elif d[0] == 0x0B and len(d) >= 16 and d[2] == 0x21:
            self.size = int.from_bytes(d[7:11], "big")
            self.crc = int.from_bytes(d[12:16], "big")
            self.notify(n0.REPLY_ACK)

    def _data(self, f: bytes) -> None:
        n = f[3] | (f[4] << 8)
        if n0.crc16(f[:-2]) != (f[-2] | (f[-1] << 8)):
            if self.dl == 2:
                self._nack()
            return
        if n < self.expected:
            return
        if self.dl != 2:
            self._fail(0xEE)
            return
        if n > self.expected:
            self._nack()
            return
        p = f[n0.HEADER:-n0.CRC_LEN]
        if self.received + len(p) > self.size:
            self._fail(0xEE)
            return
        self.file += p
        self.received += len(p)
        self.expected += 1
        self.nack_sent, self.last = False, self._now()
        if self.received == self.size:
            self.dl = 3

    async def _service_loop(self) -> None:
        while True:
            await asyncio.sleep(0.05)
            if self.dl == 2:
                idle = self._now() - self.last
                if idle > 10000:
                    self._fail(0xAA)
                elif self.mode == 0 and idle >= 1000:
                    self._nack()


IMAGE = os.urandom(20_000 + 3)   # not a multiple of 4: sent as it is, CRC over FF padding


def run(sim: SimCharger, image: bytes = IMAGE, payload: int = 502, gap_s: float = 0.0,
        crc_override: int | None = None):
    events: list = []
    logs: list[str] = []

    async def main():
        session = n0.NoAckUpdateSession(image, sim.write, payload=payload, gap_s=gap_s,
                                        on_log=lambda lvl, m: logs.append(m), on_packet=events.append)
        if crc_override is not None:
            orig = n0.size_frame
            n0.size_frame = lambda size, crc: orig(size, crc_override)  # type: ignore[assignment]
        sim.notify = session.feed
        sim.start()
        try:
            return session, await session.run(), None
        except n0.NoAckUpdateError as exc:
            return session, None, exc
        finally:
            sim.stop()
            if crc_override is not None:
                n0.size_frame = orig  # type: ignore[assignment]

    session, result, error = asyncio.run(main())
    return session, result, error, events, logs


class FrameTest(unittest.TestCase):
    def test_frames_match_the_script(self) -> None:
        self.assertEqual(n0.crc16(b"123456789"), 0x29B1)
        self.assertEqual(n0.size_frame(743064, 0x167542E1).hex(" ").upper(),
                         "0B 00 21 00 00 00 00 00 0B 56 98 00 16 75 42 E1")  # New_No_Ack/log file.txt
        self.assertEqual(n0.cmd(0xE7, 1, 0).hex(" ").upper(), "10 AC E7 01 00 00 00 00")
        frame = n0.packet(0x3D, b"\x10\xF0")
        self.assertEqual(frame[:5], bytes([9, 0, 0x24, 0x3D, 0]))
        self.assertEqual(n0.payload_for_mtu(527), 502)
        self.assertEqual(n0.payload_for_mtu(185), 175)


class SessionTest(unittest.TestCase):
    def test_normal_update_passes_with_the_file_as_it_is(self) -> None:
        sim = SimCharger()
        session, ok, err, events, _ = run(sim)
        self.assertIsNone(err)
        self.assertTrue(ok)
        self.assertEqual(sim.installed, IMAGE)
        self.assertEqual(session.stats.outcome, "PASS")
        self.assertEqual(session.stats.rewinds, 0)
        data = [e for e in events if e.kind == trace.TX and e.step == "DATA"]
        self.assertEqual(len(data), session.stats.total)
        self.assertEqual(data[0].packet, 0)

    def test_lost_packet_is_nacked_and_resent_from_there(self) -> None:
        sim = SimCharger()
        sim.drop = {7}
        session, ok, err, events, _ = run(sim)
        self.assertIsNone(err)
        self.assertTrue(ok)
        self.assertEqual(sim.installed, IMAGE)
        self.assertGreaterEqual(session.stats.rewinds, 1)
        self.assertTrue(any(e.kind == trace.RETRY and "NACK 7" in e.note for e in events))

    def test_last_packet_lost_is_asked_for_at_03_25_25(self) -> None:
        sim = SimCharger()
        total = -(-len(IMAGE) // 502)
        sim.drop = {total - 1}
        session, ok, err, _, _ = run(sim)
        self.assertIsNone(err)
        self.assertTrue(ok)
        self.assertEqual(sim.installed, IMAGE)

    def test_wrong_crc_ends_in_ee_ee(self) -> None:
        sim = SimCharger()
        session, ok, err, _, _ = run(sim, crc_override=n0.file_crc32(IMAGE) ^ 0x5A5A5A5A)
        self.assertIsNotNone(err)
        self.assertEqual(session.stats.outcome, "FAIL_EE")
        self.assertIn("EE EE", str(err))
        self.assertIsNone(sim.installed)

    def test_arm_refused_is_retried(self) -> None:
        sim = SimCharger(charging_for_s=0.1)
        with unittest.mock.patch.object(n0, "ARM_RETRY_S", 0.05):
            session, ok, err, events, _ = run(sim)
        self.assertIsNone(err)
        self.assertTrue(ok)
        self.assertTrue(any(e.kind == trace.RETRY and "arm refused" in e.note for e in events))

    def test_small_payload(self) -> None:
        sim = SimCharger()
        session, ok, err, _, _ = run(sim, payload=175)
        self.assertTrue(ok)
        self.assertEqual(sim.installed, IMAGE)
        self.assertEqual(session.stats.total, -(-len(IMAGE) // 175))


import unittest.mock  # noqa: E402


class MainWindowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_start_routes_the_file_as_it_is_with_the_gap(self) -> None:
        from ble_ate.ble_controller import BleController
        from ble_ate.firmware import FirmwareImage
        from ble_ate.ui.main_window import MainWindow

        controller = BleController()
        calls: list = []
        controller.start_update_no_ack = lambda data, gap_s=0.0: calls.append((data, gap_s))
        try:
            main = MainWindow(controller)
            self.assertEqual(main._update_no_ack._gap.value(), 0)
            image = FirmwareImage(Path("fw.bin"), IMAGE, datetime(2026, 1, 1), zlib.crc32(IMAGE), "")
            main._start_update_no_ack(image)
            main._update_no_ack._gap.setValue(20)
            main._start_update_no_ack(image)
            self.assertEqual(calls, [(IMAGE, 0.0), (IMAGE, 0.02)])
            main._shut_down = True
            main.close()
        finally:
            controller.shutdown()


if __name__ == "__main__":
    unittest.main()
