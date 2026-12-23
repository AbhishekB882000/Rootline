"""The charger's BLE configuration items against the phone app (nRF Connect log, 2026-12-10).

The log holds the charger's notifications; a SET frame is echoed unchanged, so the echoes are what the
app wrote. Every SET frame EVAC builds must equal the app's, and every GET reply must decode to the
value the app showed. Values from the engineer's notes with the log:
GET: SSID Testing, password PW_REDACT (placeholder: the real one is not kept in git), OCPP URL ws:c/192.168.137.1, path EVEX, port 80,
     CPID D626NAIRLCDEV02, RMS broker charger-iot.spinrms.com, RMS port 8883, RMS enabled.
SET: SSID Testing_EVAC, OCPP URL ip:192.168.2.100, path blank, port 9000, CPID Testing_EVAC_01,
     RMS broker charger-iot.spinrms.com, RMS port 8883, RMS enable."""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))

import helpers  # noqa: E402,F401
from evac import ble_items  # noqa: E402
from evac.drivers.real_ble import ASCII_CHUNKS  # noqa: E402

LOG = Path(__file__).parent / "fixtures" / "ble_app_config_2026-12-10.txt"
_RX = re.compile(r"Notification received from \S+, value: \(0x\) ([0-9A-F-]+)")


def frames() -> list[bytes]:
    out = []
    for line in LOG.read_text(encoding="utf-8", errors="replace").splitlines():
        m = _RX.search(line)
        if m:
            out.append(bytes.fromhex(m.group(1).replace("-", "")))
    return out


def get_reply(code: int) -> bytes:
    """The last GET (sub 00) reply for this code."""
    return [f for f in frames() if f[2] == code and f[3] == 0x00][-1]


def set_frames(code: int) -> list[bytes]:
    """The app's last SET burst for this code (8-byte frames), one frame per chunk; a burst restarts at
    chunk 01. 0xDD is indexed (10 AC DD 01 <II> ...): its chunk number is byte 4, not the sub."""
    pos = 4 if code == 0xDD else 3
    by_n: dict[int, bytes] = {}
    for f in frames():
        if f[2] == code and f[3] != 0x00 and len(f) == 8:
            if f[pos] == 0x01:
                by_n = {}
            by_n[f[pos]] = f
    return [by_n[k] for k in sorted(by_n)]


def item_enc(name: str) -> str:
    return ble_items.item(name).enc


class SetFramesMatchTheApp(unittest.TestCase):
    def chunked(self, name: str, code: int, value: str) -> None:
        enc = item_enc(name)
        ours = ble_items.chunk_frames(code, value, ASCII_CHUNKS[enc])
        self.assertEqual([f.hex(" ") for f in ours], [f.hex(" ") for f in set_frames(code)], name)

    def test_wifi_ssid(self) -> None:
        self.chunked("wifi_ssid", 0x63, "Testing_EVAC")

    def test_ocpp_url(self) -> None:
        self.chunked("ocpp_server", 0x64, "ip:192.168.2.100")

    def test_ocpp_path_blank(self) -> None:
        self.chunked("ocpp_path", 0x60, "")

    def test_ocpp_cpid(self) -> None:
        self.chunked("ocpp_cpid", 0x62, "Testing_EVAC_01")

    def test_rms_broker(self) -> None:
        ours = ble_items.indexed_frames(0xDD, "charger-iot.spinrms.com")
        theirs = set_frames(0xDD)
        self.assertEqual([f.hex(" ") for f in ours], [f.hex(" ") for f in theirs])

    def test_scalars(self) -> None:
        from evac.drivers.real_ble import _frame
        self.assertIn(_frame(0x5E, 0x01, ble_items.encode_data("u32", 9000)), set_frames(0x5E))
        self.assertIn(_frame(0xDE, 0x01, ble_items.encode_data("u32", 8883)), set_frames(0xDE))
        self.assertIn(bytes.fromhex("10ACE00100000001"), set_frames(0xE0))


class GetRepliesDecode(unittest.TestCase):
    def test_ascii(self) -> None:
        for code, want in ((0x63, "Testing"), (0x61, "PW_REDACT"), (0x64, "ws:c/192.168.137.1"), (0x60, "EVEX"),
                           (0x62, "D626NAIRLCDEV02"), (0xDD, "charger-iot.spinrms.com")):
            self.assertEqual(ble_items.chunk_text(get_reply(code)), want, hex(code))

    def test_numbers(self) -> None:
        self.assertEqual(ble_items.decode_data("u32", get_reply(0x5E)[4:8]), 80)
        self.assertEqual(ble_items.decode_data("u32", get_reply(0xDE)[4:8]), 8883)
        self.assertEqual(ble_items.decode_data("u32", get_reply(0xE0)[4:8]), 1)
        self.assertEqual(ble_items.decode_data("u32", get_reply(0xDF)[4:8]), 1)

    def test_client_id(self) -> None:
        self.assertEqual(ble_items.serial_mac(get_reply(0xE1)), ("D62610591760030", "3C1ACC25FE0A"))


class ItemsUseTheAppEncoding(unittest.TestCase):
    def test_encodings(self) -> None:
        for name, enc in (("wifi_ssid", "ascii_chunk32"), ("wifi_password", "ascii_chunk32"),
                          ("ocpp_cpid", "ascii_chunk32"), ("ocpp_server", "ascii_chunk64"),
                          ("ocpp_path", "ascii_chunk64"), ("rms_url", "ascii_idx3")):
            self.assertEqual(item_enc(name), enc, name)
            self.assertTrue(ble_items.item(name).verified, name)


class SendDelay(unittest.TestCase):
    """Every command frame waits 100 ms after the previous send or reply."""

    def test_pace_waits_out_the_gap(self) -> None:
        from unittest import mock
        from evac.drivers.real_ble import BleakBle
        drv = BleakBle.__new__(BleakBle)
        drv.send_delay_s = 0.1
        with mock.patch("evac.drivers.real_ble.time.monotonic", return_value=100.03), \
                mock.patch("evac.drivers.real_ble.time.sleep") as sleep:
            drv._last_io = 100.0
            drv._pace()
            self.assertAlmostEqual(sleep.call_args[0][0], 0.07, places=6)
            sleep.reset_mock()
            drv._last_io = 99.5                          # already 530 ms since the last frame
            drv._pace()
            sleep.assert_not_called()


class StartStopWhenBusy(unittest.TestCase):
    """Bench 2026-12-10: the start command got no reply. It must not be sent twice when it took effect,
    and TC_02 must not be restarted from the top (link_retries 0)."""

    def driver(self, pwm_after: bool):
        from evac.core.errors import LinkError
        from evac.drivers.real_ble import BleakBle
        drv = BleakBle.__new__(BleakBle)
        drv.busy_wait_s = 60.0
        drv.run = type("R", (), {"cfg": {}, "profile": {}})()
        drv.publish = lambda *a, **k: None
        drv.sent = []

        def exchange(frame: bytes, long_reply: bool = False) -> bytes:
            drv.sent.append(frame)
            if frame[2] == 0x3C and sum(1 for f in drv.sent if f[2] == 0x3C) == 1:
                raise LinkError("BLE: no reply")
            if frame[2] == 0x1C:
                on = pwm_after or sum(1 for f in drv.sent if f[2] == 0x3C) > 1
                return frame[:6] + bytes([1 if on else 0, 0])
            return frame
        drv.exchange = exchange
        return drv

    def run_start(self, drv) -> None:
        from unittest import mock
        clock = iter(range(0, 100000))
        with mock.patch("evac.drivers.real_ble.time.sleep"), \
                mock.patch("evac.drivers.real_ble.time.monotonic", side_effect=lambda: float(next(clock))):
            drv.action("start")

    def test_no_reply_but_started_is_not_resent(self) -> None:
        drv = self.driver(pwm_after=True)
        self.run_start(drv)
        self.assertEqual(sum(1 for f in drv.sent if f[2] == 0x3C), 1)

    def test_no_reply_and_not_started_is_sent_once_more(self) -> None:
        drv = self.driver(pwm_after=False)
        self.run_start(drv)
        self.assertEqual(sum(1 for f in drv.sent if f[2] == 0x3C), 2)

    def test_tc02_is_never_restarted_from_the_top(self) -> None:
        self.assertEqual(catalogue_live().by_id("TC_02_Start_Stop_Session_Online_RMS_OCPP").link_retries, 0)


def catalogue_live():
    from evac import catalogue
    return catalogue.load(helpers.LIVE_CATALOGUE)


class BusyChargerIsRetried(unittest.TestCase):
    """The charger stalls BLE for seconds after an OCPP / Wi-Fi setting changes (bench 2026-12-10):
    an unanswered configuration frame is resent, never skipped."""

    def driver(self, fail_times: int, busy_wait_s: float = 60.0):
        from evac.core.errors import LinkError
        from evac.drivers.real_ble import BleakBle
        drv = BleakBle.__new__(BleakBle)
        drv.busy_wait_s = busy_wait_s
        drv.sent = []
        drv.publish = lambda *a, **k: None

        def exchange(frame: bytes, long_reply: bool = False) -> bytes:
            drv.sent.append(frame)
            if len(drv.sent) <= fail_times:
                raise LinkError("BLE: no reply")
            return frame
        drv.exchange = exchange
        return drv

    def test_resends_the_same_frame(self) -> None:
        from unittest import mock
        drv = self.driver(fail_times=3)
        f = bytes.fromhex("10AC630154657374")
        with mock.patch("evac.drivers.real_ble.time.sleep"):
            self.assertEqual(drv.exchange_retry(f), f)
        self.assertEqual(drv.sent, [f] * 4)

    def test_gives_up_after_busy_wait(self) -> None:
        from unittest import mock
        from evac.core.errors import LinkError
        drv = self.driver(fail_times=10**6, busy_wait_s=0.0)
        with mock.patch("evac.drivers.real_ble.time.sleep"), self.assertRaises(LinkError) as cm:
            drv.exchange_retry(bytes.fromhex("10AC600900000000"))
        self.assertIn("charger stayed busy", str(cm.exception))

    def test_every_chunk_is_sent_once_answered(self) -> None:
        """A stall in the middle of the SSID does not skip the rest of its chunks."""
        from unittest import mock
        drv = self.driver(fail_times=0)
        calls = {"n": 0}
        real = drv.exchange

        def flaky(frame: bytes, long_reply: bool = False) -> bytes:
            calls["n"] += 1
            if calls["n"] in (2, 3):                     # chunk 02 unanswered twice
                drv.sent.append(frame)
                from evac.core.errors import LinkError
                raise LinkError("BLE: no reply")
            return real(frame, long_reply)
        drv.exchange = flaky
        drv._item = lambda name: ble_items.item(name)
        with mock.patch("evac.drivers.real_ble.time.sleep"):
            drv.write("wifi_ssid", "Testing_EVAC")
        chunks = sorted({f[3] for f in drv.sent})
        self.assertEqual(chunks, list(range(1, 9)))
        self.assertEqual(drv.sent[-1], bytes.fromhex("10AC630800000000"))


if __name__ == "__main__":
    unittest.main()
