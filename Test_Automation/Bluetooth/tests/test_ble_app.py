"""BLE_APP: Engineer catalogue, decoders, encoders, jobs on a fake clock and the window offscreen."""
from __future__ import annotations

import os
import struct
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ble_ate.ble_app import catalog, decode, encode, jobs  # noqa: E402
from ble_ate.command_function.service import Outcome, Result  # noqa: E402
from test_command_function_service import SETTINGS, Charger, Clock  # noqa: E402

CAT = catalog.load()
APP_DIR = Path(__file__).resolve().parent.parent


def field(code: int, sub: int | None = 0, category: str | None = None) -> catalog.Field:
    """A row, or a reading inside a group row (live voltages, alarm banks...)."""
    every = [x for f in CAT.fields for x in (f.parts or (f,))]
    return next(f for f in every if f.code == code and f.sub == sub and (category is None or f.category == category))


def make(respond):
    clock = Clock()
    charger = Charger(clock, respond)
    outcomes: list[Outcome] = []
    svc = jobs.EngineerService(jobs.EMPTY_REGISTRY, charger.write, clock, SETTINGS, on_finished=outcomes.append)
    charger.service = svc
    svc.on_link(True)
    return clock, charger, svc, outcomes


class Catalogue(unittest.TestCase):
    def test_bundled_csv_is_the_app_implementation_copy(self) -> None:
        source = APP_DIR / "App_Implementation" / "engineer_ble_commands.csv"
        if source.exists():
            self.assertEqual(source.read_bytes(), catalog.CATALOG_FILE.read_bytes())

    def test_every_row_and_screen(self) -> None:
        self.assertEqual(CAT.rows, 160)
        self.assertEqual(len(CAT.screens), 19)
        # '0A-0C' row -> three fields; the 4 bank rows of each serial / part number -> one field
        # one command = one row: only a command read over several sub-indices is merged
        self.assertEqual(len(CAT.fields), 162 - 6 * 3 - 2 * 3 - 1 - 1)  # banks, 39/00+10, 50/00+10
        for f in CAT.fields:
            self.assertLessEqual(len({p.code for p in f.parts}), 1, f.name)
        self.assertEqual([f.code for f in CAT.screen("advanced_parameters").fields], [0x0A, 0x0B, 0x0C])
        self.assertEqual(len(CAT.screen("live_parameters").fields), 31)
        self.assertEqual(len(CAT.screen("ocpp_server").fields), 4)
        parts = [x for f in CAT.fields for x in (f.parts or (f,))]
        self.assertEqual(sum(p.writable for p in parts), 113 - 24)   # every SET still there

    def test_get_frames(self) -> None:
        self.assertEqual(field(0x39, 0x10).get_frame, bytes.fromhex("10AC391000000000"))
        serial = field(0x4B, 0, "identity")
        self.assertEqual(serial.get_frames, tuple(bytes.fromhex(f"10AC4B{s}00000000") for s in ("00", "10", "20", "30")))
        self.assertEqual(serial.code_text, "4B/00,10,20,30")
        self.assertEqual(field(0x70, 0x10).get_frame, bytes.fromhex("10AC701000000000"))
        self.assertIsNone(field(0x3B, 0x01).get_frame)

    def test_set_plans(self) -> None:
        self.assertEqual(field(0x56, 0, "live_parameters").set_plan.kind, "choice")
        self.assertEqual(field(0xC3).set_plan.choices[1][1], bytes.fromhex("10ACC30100000001"))
        self.assertEqual(field(0x5D, 0, "system_settings").set_plan.kind, "fixed")
        self.assertEqual(field(0x4B, 0, "system_settings").set_plan.kind, "bank_string")
        self.assertEqual([f.name for f in CAT.screen("system_settings").fields[:6]],
                         ["Card Serial Number", "Card Part Number", "System Serial Number", "System Part Number",
                          "Power Card Serial Number", "Power Card Part Number"])
        self.assertEqual(field(0x95, 0x02).set_plan.sub, 0x03)
        self.assertEqual(field(0x95, 0x02).set_plan.kind, "float")
        self.assertEqual(field(0x5E).set_plan.kind, "uint32")      # OCPP port is a number on the wire
        self.assertEqual(field(0x04, 0, "other_settings").set_plan.kind, "int32")
        self.assertEqual(field(0x94, 0x00).set_plan.kind, "uint32")
        self.assertEqual(field(0x63).set_plan.kind, "seq_ascii")
        self.assertEqual(field(0x4E).set_plan.kind, "none")         # appointment SETs are custom
        self.assertEqual(field(0x32).set_plan.kind, "password")


class Decoders(unittest.TestCase):
    def test_floats_are_big_endian(self) -> None:
        # 230.0 V = 43 66 00 00 (D4 = MSB), as the command sheet and the EVAC bench read it
        self.assertEqual(decode.decode(field(0x0A, 0, "live_parameters").decoder,
                                       bytes.fromhex("10AC0A0043660000")).text, "230 V")
        self.assertEqual(decode.decode(field(0x96).decoder, b"\x10\xAC\x96\x00" + struct.pack(">f", 41.25)).text,
                         "41.25 °C")
        self.assertEqual(decode.decode(field(0x86, 0, "live_parameters").decoder,
                                       bytes.fromhex("10AC860041800000")).text, "16 A")

    def test_sheet_formats(self) -> None:
        def d(code: int, hexframe: str, category: str | None = None) -> str:
            return decode.decode(field(code, 0, category).decoder, bytes.fromhex(hexframe)).text
        self.assertEqual(d(0x35, "10AC3500000004D2"), "12.34 kWh")             # uint32 x 10 Wh
        self.assertEqual(d(0x65, "10AC650000002710"), "100.00 kWh")
        self.assertEqual(d(0x47, "10AC47000000001F"), "31 °C")                 # D7 integer
        self.assertEqual(d(0x3E, "10AC3E00000001F9"), "50.5 %")                # 505 = 50.5 %
        self.assertEqual(d(0x5E, "10AC5E0000001F90"), "8080")
        self.assertEqual(d(0x73, "10AC730000000002"), "Connected over GSM / Ethernet (D7 = 2)")
        self.assertEqual(d(0x5D, "10AC5D0000000001", "live_parameters"), "Private (D7 = 1)")
        self.assertEqual(d(0x04, "10AC0400FFFFFFFE", "other_settings"), "-2")  # calibration gain, int32
        self.assertEqual(d(0x59, "10AC590000000E10"), "1:00:00  (3600 s)")
        self.assertIn("other readings", decode.decode("float:V", bytes.fromhex("10AC0A0043660000")).details[-1])

    def test_state_alarms_ip_version(self) -> None:
        self.assertTrue(decode.decode("charger_state", bytes.fromhex("10AC670000000004")).text.startswith("CHARGING"))
        self.assertEqual(decode.decode("alarms", bytes.fromhex("10AC390000000021")).text, "MAINS_FAIL, EARTH_LEAKAGE")
        self.assertEqual(decode.decode("alarms", bytes.fromhex("10AC391000000001"), 0x10).text, "MAINS_RPH_FAIL")
        self.assertEqual(decode.decode("ipv4", bytes.fromhex("10ACC400C0A80132")).text, "192.168.1.50")
        self.assertEqual(decode.decode("version", bytes.fromhex("10AC520023220303")).text, "35.34.3.3")
        self.assertEqual(decode.decode("ip_mode", bytes.fromhex("10ACC30000000001")).text, "Static")

    def test_multi_packet_string(self) -> None:
        rx = bytes.fromhex("10AC640077733A2F") + bytes.fromhex("10AC64012F616263") + bytes.fromhex("10AC640200000000")
        self.assertEqual(decode.join_ascii(rx), "ws://abc")

    def test_wifi_scan(self) -> None:
        self.assertEqual(decode.scan_state(bytes.fromhex("10ACE2FF02030000")), (2, 3))
        record = bytes.fromhex("10ACE20100000000") + b"-60\0" + b"Bench_AP".ljust(32, b"\0")
        self.assertEqual(decode.ssid_of(record[:8] + record[12:]), "Bench_AP")

    def test_undefined_decoder_keeps_raw(self) -> None:
        d = decode.decode("auto", bytes.fromhex("10AC540000000E10"))
        self.assertFalse(d.confirmed)
        self.assertEqual(d.text, "00 00 0E 10")


class Encoders(unittest.TestCase):
    def test_seq_string(self) -> None:
        frames = encode.frames_for(field(0x64), "ws://abc.example")
        self.assertEqual(frames[0], bytes.fromhex("10AC640077733A2F"))
        self.assertEqual([f[3] for f in frames], [0, 1, 2, 3])
        with self.assertRaises(encode.EncodeError):
            encode.frames_for(field(0x64), "x" * 69)

    def test_numbers_ip_choice(self) -> None:
        self.assertEqual(encode.frames_for(field(0x4F, 0, "system_settings"), "16"),
                         [bytes.fromhex("10AC4F0141800000")])                  # big-endian float
        self.assertEqual(encode.frames_for(field(0x5E), "8080"), [bytes.fromhex("10AC5E0100001F90")])
        self.assertEqual(encode.frames_for(field(0x3E, 0, "other_settings"), "50.5"), [bytes.fromhex("10AC3E01000001F9")])
        self.assertEqual(encode.frames_for(field(0x04, 0, "other_settings"), "-2"), [bytes.fromhex("10AC0401FFFFFFFE")])
        self.assertEqual(encode.frames_for(field(0xE3), "70"), [b"\x10\xAC\xE3\x01" + struct.pack(">f", 70.0)])
        self.assertEqual(encode.frames_for(field(0xC4), "10.0.0.7"), [bytes.fromhex("10ACC4010A000007")])
        self.assertEqual(encode.frames_for(field(0x56, 0, "live_parameters"), "", 1), [bytes.fromhex("10AC560100000001")])
        with self.assertRaises(encode.EncodeError):
            encode.frames_for(field(0xC4), "10.0.0.300")

    def test_password_and_banks(self) -> None:
        f = field(0x3C, 0x01)
        self.assertEqual(encode.frames_for(f, "1234567", 0), [bytes.fromhex("10AC3C010012D687")])
        self.assertEqual(encode.frames_for(f, "0x01", 1), [bytes.fromhex("10AC3C1000000001")])
        frames = encode.frames_for(field(0x4B, 0, "system_settings"), "ABCDEFGHIJ")
        self.assertEqual([f[3] for f in frames], [0x01, 0x11, 0x21, 0x31])
        self.assertEqual(frames[2][4:], b"IJ\0\0")

    def test_raw_payload_and_rms(self) -> None:
        self.assertEqual(encode.raw_payload(field(0x10), "1234"), [bytes.fromhex("10AC100100001234")])
        frames = encode.frames_for(field(0xDD), "mqtt.x")
        self.assertEqual(frames[-1], bytes.fromhex("10ACDD01FF000000"))   # sheet: index FF commits


class Jobs(unittest.TestCase):
    def test_read_live_values(self) -> None:
        clock, charger, svc, outcomes = make(lambda f: f[:4] + struct.pack(">f", 230.0) if f[2] == 0x0A
                                             else f[:4] + b"\0\0\0\x04")
        fields = [field(0x0A, 0, "live_parameters"), field(0x67)]
        self.assertEqual(svc.run("t", jobs.job_read(svc, fields)), "")
        clock.run()
        values = outcomes[-1].data
        self.assertEqual(values[fields[0].key].text, "230 V")
        self.assertTrue(values[fields[1].key].text.startswith("CHARGING"))
        self.assertEqual(outcomes[-1].result, Result.OK)

    def test_alarm_banks_read_as_one_value(self) -> None:
        clock, charger, svc, outcomes = make(lambda f: f[:4] + (b"\0\0\0\x21" if f[3] == 0 else b"\0\0\0\x01"))
        alarms = next(f for f in CAT.screen("live_parameters").fields if f.code == 0x39)
        svc.run("t", jobs.job_read(svc, [alarms]))
        clock.run()
        self.assertEqual([s[1].hex().upper() for s in charger.sent], ["10AC390000000000", "10AC391000000000"])
        self.assertEqual(outcomes[-1].data[alarms.key].text, "MAINS_FAIL, EARTH_LEAKAGE, MAINS_RPH_FAIL")

    def test_bank_string_reads_as_one_value(self) -> None:
        # the bench replies from the screenshot (4A card serial, 4D system part with empty banks)
        replies = {0x00: "10AC4A0044443236", 0x10: "10AC4A1031303538", 0x20: "10AC4A2037333030",
                   0x30: "10AC4A3030373600"}
        clock, charger, svc, outcomes = make(lambda f: bytes.fromhex(replies[f[3]]))
        f = field(0x4A, 0, "system_settings")
        svc.run("t", jobs.job_read(svc, [f]))
        clock.run()
        self.assertEqual(len(charger.sent), 4)
        self.assertEqual(outcomes[-1].data[f.key].text, "'DD2610587300076'")
        self.assertEqual(outcomes[-1].result, Result.OK)

    def test_bank_string_write_and_read_back(self) -> None:
        store: dict[int, bytes] = {}

        def respond(f: bytes) -> bytes:
            if f[3] & 0x01:
                store[f[3] & 0xF0] = f[4:]
                return f
            return f[:4] + store.get(f[3], b"\0" * 4)
        clock, charger, svc, outcomes = make(respond)
        f = field(0x4D, 0, "system_settings")
        svc.run("t", jobs.job_write(svc, f, encode.frames_for(f, "HE531123")))
        clock.run()
        self.assertEqual([s[1][3] for s in charger.sent], [0x01, 0x11, 0x21, 0x31, 0x00, 0x10, 0x20, 0x30])
        self.assertEqual(outcomes[-1].text, "written; read back 'HE531123'")

    def test_rejected_and_timeout(self) -> None:
        clock, _c, svc, outcomes = make(lambda f: f[:4] + b"\xFF" * 4 if f[2] == 0x14 else None)
        svc.run("t", jobs.job_read(svc, [field(0x14), field(0x16)]))
        clock.run()
        values = outcomes[-1].data
        self.assertEqual(values[field(0x14).key].result, Result.REJECTED)
        self.assertEqual(values[field(0x16).key].result, Result.TIMEOUT)

    def test_write_then_read_back(self) -> None:
        stored = {"v": b"\0\0\0\0"}

        def respond(f: bytes) -> bytes:
            if f[3] == 0x01:
                stored["v"] = f[4:]
                return f
            return f[:4] + stored["v"]
        clock, charger, svc, outcomes = make(respond)
        f = field(0x4F, 0, "system_settings")
        svc.run("t", jobs.job_write(svc, f, encode.frames_for(f, "32")))
        clock.run()
        self.assertEqual([s[1][3] for s in charger.sent], [0x01, 0x00])
        self.assertIn("read back 32 A", outcomes[-1].text)

    def test_wifi_scan_protocol(self) -> None:
        polls = {"n": 0}

        def respond(f: bytes) -> bytes | None:
            if f[2] != 0xE2:
                return None
            if f[3] == 0x00:
                return f
            if f[3] == 0xFF:
                polls["n"] += 1
                return f[:4] + (b"\x01\x00\0\0" if polls["n"] < 2 else b"\x02\x02\0\0")
            return f[:8] + f"AP{f[3]}".encode().ljust(32, b"\0")
        clock, charger, svc, outcomes = make(respond)
        svc.run("Wi-Fi scan", jobs.job_wifi_scan(svc, 0.5))
        clock.run()
        self.assertEqual(outcomes[-1].result, Result.OK, outcomes[-1].text)
        self.assertEqual([ap.ssid for ap in outcomes[-1].data], ["AP1", "AP2"])
        self.assertEqual([s[1].hex().upper() for s in charger.sent],
                         ["10ACE20000000000", "10ACE2FF00000000", "10ACE2FF00000000",
                          "10ACE20100000000", "10ACE20200000000"])

    def test_reset_waits_for_reboot(self) -> None:
        clock, charger, svc, outcomes = make(lambda f: None)
        f = field(0x3B, 0x01)
        svc.run("reset", jobs.job_write(svc, f, encode.frames_for(f, ""), verify=False))
        clock.run(until=3)
        self.assertEqual(svc.state, "waiting_reconnect")
        svc.on_link(False)
        svc.on_link(True)
        clock.run()
        self.assertEqual(outcomes[-1].text, "Charger rebooted and reconnected.")

    def test_read_all_skips_actions_and_streams(self) -> None:
        self.assertFalse(jobs.in_read_all(field(0xE2, 0x00)))
        self.assertFalse(jobs.in_read_all(field(0x70, 0x00)))
        self.assertTrue(jobs.in_read_all(field(0x6F)))


class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from test_command_function_window import FakeController
        from ble_ate.ble_app.ui.window import BleAppWindow
        from ble_ate.models import ConnectionState
        self.controller = FakeController()
        self.window = BleAppWindow(self.controller, lambda: "")
        self.window.show()
        self.controller.connection_state_changed.emit(ConnectionState.CONNECTED, "AA:BB:CC:DD:EE:FF")
        self.app.processEvents()

    def tearDown(self) -> None:
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def test_screens_and_nothing_sent_on_open(self) -> None:
        self.assertEqual(self.window._nav.count(), 19)
        self.assertEqual(sum(len(p.fields) for p in self.window.panels.values()), len(CAT.fields))
        self.assertEqual(self.controller.sent, [])

    def test_read_all_screens(self) -> None:
        self.assertTrue(self.window._read_everything.isEnabled())
        self.window._read_everything.click()
        self.app.processEvents()
        self.assertEqual(self.window.service.title, "Read all screens")
        self.assertEqual(self.controller.sent[0], bytes.fromhex("10AC540000000000"))   # first live row
        self.controller.rx_received.emit(bytes.fromhex("10AC540000000007"), "RX")
        self.app.processEvents()
        self.window.service.cancel()                       # values read so far are kept
        self.app.processEvents()
        self.assertEqual(self.window.panels["live_parameters"].table.item(0, 4).text(), "10 AC 54 00 00 00 00 07")
        # the plan: every readable row of every screen, but no Wi-Fi scan and no log stream
        planned = [f for sc in CAT.screens for f in sc.fields if jobs.in_read_all(f)]
        self.assertFalse({f.code for f in planned} & {0xE2, 0x70, 0x68})
        self.assertEqual({f.category for f in planned} - {"wifi_scan", "home_control", "session_logs", "fota_ota"},
                         {sc.id for sc in CAT.screens} - {"wifi_scan", "home_control", "session_logs", "fota_ota"})

    def test_read_all_sends_the_screen_gets(self) -> None:
        panel = self.window.panels["lan_config"]
        self.assertTrue(panel.read_all_btn.isEnabled())
        panel.read_all()
        self.app.processEvents()
        self.assertEqual(self.controller.sent[0], bytes.fromhex("10ACC30000000000"))
        self.controller.rx_received.emit(bytes.fromhex("10ACC30000000001"), "RX")
        self.app.processEvents()
        self.assertEqual(self.window.service.state, "busy")       # now on C4
        self.window.service.cancel()
        self.app.processEvents()
        self.assertEqual(panel.table.item(0, 3).text(), "Static")


if __name__ == "__main__":
    unittest.main()
