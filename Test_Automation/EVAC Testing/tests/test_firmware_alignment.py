"""The firmware team's answers (docs/validation.md): BLE encodings, log records and UART lines."""
from __future__ import annotations

import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evac import ble_items  # noqa: E402
from evac.uart_parser import UartParser  # noqa: E402
from tests_custom.prot import track_allowed  # noqa: E402


class Encodings(unittest.TestCase):
    def test_scalars(self) -> None:
        self.assertEqual(ble_items.decode_data("u32_10wh", (1234).to_bytes(4, "big")), 12.34)       # D-54
        self.assertEqual(ble_items.decode_data("f32", struct.pack(">f", 231.5)), 231.5)
        self.assertEqual(ble_items.decode_data("i32", (-5).to_bytes(4, "big", signed=True)), -5)  # D-45
        self.assertEqual(ble_items.decode_data("version", bytes((35, 32, 9, 55))), "35.32.9.55")
        self.assertEqual(ble_items.decode_data("gun_state", bytes((0, 0, 0, 1))), "AVAILABLE")    # not IDLE
        self.assertEqual(ble_items.decode_data("ip4", bytes((192, 168, 1, 20))), "192.168.1.20")
        self.assertEqual(ble_items.encode_data("ip4", "10.0.0.7"), bytes((10, 0, 0, 7)))
        self.assertEqual(ble_items.encode_data("f32", 16), struct.pack(">f", 16.0))

    def test_start_stop_frames(self) -> None:                               # D-61 / 0x3C
        self.assertEqual(ble_items.start_stop_frame(True, 1234567).hex().upper(), "10AC3C010112D687")
        self.assertEqual(ble_items.start_stop_frame(False, 1234567).hex().upper(), "10AC3C011012D687")

    def test_chunked_string(self) -> None:                                  # D-64: 0x64 in 4-byte chunks
        frames = ble_items.chunk_frames(0x64, "ws://192.168.6.26", 32)
        self.assertEqual(len(frames), 32)
        self.assertEqual(frames[0].hex().upper(), "10AC6401" + b"ws:/".hex().upper())
        self.assertEqual(frames[31][4:], b"\0\0\0\0")
        self.assertEqual(ble_items.chunk_text(bytes((0x10, 0xAC, 0x64, 0)) + b"ws://host".ljust(128, b"\0")), "ws://host")

    def test_serial_mac(self) -> None:                                      # D-50: 0xE1
        reply = bytes((0x10, 0xAC, 0xE1, 0)) + b"xxx600000000015|ec:b5:0a:26:45:15\0"
        self.assertEqual(ble_items.serial_mac(reply), ("xxx600000000015", "EC:B5:0A:26:45:15"))

    def test_alarm_names(self) -> None:
        word = (1 << 5) | (1 << 18) | (1 << 52)                              # status bit 18 left out
        self.assertEqual(ble_items.alarm_names(word), ["EARTH_LEAKGE", "WELD_DETECTION_FAULT"])
        self.assertEqual(ble_items.canonical_alarm("EARTH_LEAKAGE"), "EARTH_LEAKGE")


class LogRecords(unittest.TestCase):
    def test_session_record(self) -> None:                                  # D-68: 26 bytes
        rec = bytes([0x7C, 10, 5, 0, 0, 0x23, 26, 10, 29, 0, 0x23, 11, 15, 30, 0, 0x23, 26, 10, 29, 0, 0x23]) \
            + (123).to_bytes(4, "big") + bytes([0x25])
        out = ble_items.decode_session_records(rec)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["start"], "2026-11-29 10:05:00")
        self.assertEqual(out[0]["energy_kwh"], 1.23)
        self.assertTrue(out[0]["closed"])

    def test_alarm_record(self) -> None:                                    # D-69: 20 bytes, sub 10
        rec = bytes([0x7C, 9, 0, 1, 1, 0x23, 26, 10, 30, 0, 0x23]) + (1 << 52).to_bytes(8, "big") + bytes([0x25])
        out = ble_items.decode_alarm_records(rec, 20)
        self.assertEqual(out, [{"time": "2026-11-30 09:00:01", "event": "set", "bit": 52, "alarm": "WELD_DETECTION_FAULT"}])


class UartLines(unittest.TestCase):
    def feed(self, *lines: str) -> UartParser:
        p = UartParser()
        for ln in lines:
            p.feed_line(ln, 0.0)
        return p

    def test_alarm_lines(self) -> None:                                     # D-70 / D-71
        p = self.feed("Alarm SET Name :  EARTH_LEAKGE", "Alarm CLEAR Name :  EARTH_LEAKGE")
        self.assertEqual(p.alarms[-1][1], "EARTH_LEAKGE")
        self.assertIsNotNone(p.search(p.patterns["alarm_clear"]))

    def test_states_and_boot(self) -> None:
        p = self.feed("--- Starting Bootloader Ver: 35.42.2.1 ---", "BOOT: reset cause RSR=0x0C000000 POWERON PIN BROWNOUT",
                      "SOFTWARE DETAILS:  :  CURRENT SOFTWARE VERSION: 35.32.9.55",
                      "Gun 1 Parameter :  Gun State -> AVAILABLE")
        self.assertEqual(p.state["bl_version"], "35.42.2.1")
        self.assertEqual(p.state["gun_state"], "AVAILABLE")
        self.assertEqual(p.state["reset_words"], "POWERON PIN BROWNOUT")

    def test_network_lines(self) -> None:                                   # D-74..D-78
        p = self.feed("#exicom:[WorldNetworkCommTask Receive:  :  +QSTASTAT:GOT_IP", "ETH IP confirmed: 192.168.10.77",
                      "NetworkArbiter: active bearer eth0 -> wifi0", "#exicom:[WebSocket: Connected to server,OK :o)")
        for name in ("wifi_connected", "eth_ip", "net_bearer", "ocpp_connected"):
            self.assertIsNotNone(p.search(p.patterns[name]), name)
        self.assertEqual(p.state["eth_ip"], "192.168.10.77")

    def test_derate_lines(self) -> None:                                    # D-81
        p = self.feed("TRACK_DERATE :  DERATE 32->24 A ntc=60.00 I_RPH=31.80 Rated=32.0 track=88.80 pred=96.10 "
                      "band=90..95 I_allowed=24")
        self.assertEqual(p.state["track_temp"]["I_allowed"], 24.0)
        self.assertEqual(p.state["track_temp"]["ntc"], 60.0)
        p = self.feed("TEMP_DERATE :  High temperature sustained: derated to 16A")
        self.assertEqual(p.state["i_allowed_cap"], 16)


class TrackModel(unittest.TestCase):
    def test_table(self) -> None:                                           # D-04 table, T_limit 95 / 102
        for ntc, a95, a102 in ((45, 30, 32), (50, 28, 30), (60, 24, 27), (70, 19, 23), (75, 16, 21)):
            self.assertEqual(track_allowed(ntc, 95, 32), a95, ntc)
            self.assertEqual(track_allowed(ntc, 102, 32), a102, ntc)


if __name__ == "__main__":
    unittest.main()
