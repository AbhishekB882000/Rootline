import tempfile
import unittest
from pathlib import Path

from tests.helpers import docklight_line, frame

import dlb_monitor
from address_loader import DEFAULT_XLSX, STATIC_SOURCE, AddressLoader
from packet_decoder import (
    PacketDecoder,
    decode_packet,
    extract_from_buffer,
    gun_name,
    parse_rx_line,
    scan_buffer,
)


class DecodeTest(unittest.TestCase):
    def test_every_field(self):
        raw = bytes.fromhex(
            "AABBCC 01 1E 03 0064 00 04 00FA 0A 05 00 00 03 32 01 00 01C2 00"
        )
        cs = sum(raw)
        p = decode_packet(list(raw + bytes([cs >> 8, cs & 0xFF])))
        self.assertEqual(
            p,
            {
                "addr": 1, "chg_pwr": 30, "active_cnt": 3, "grid_max": 100, "cfg_chg": 0, "gun": 4,
                "actual_pwr": 25.0, "pwr_off": 10, "safe_off": 5, "wlc_prio": 0, "prio_chg": 0,
                "comm_cnt": 3, "prev_curr": 50, "net_id": 1, "prio_active": 0,
                "grid_current": 450, "solar": 0, "cs_ok": True,
            },
        )

    def test_checksum_wide_sum_keeps_16_bits(self):
        p = decode_packet(list(frame(grid=0xFFFF, actual=0xFFFF, grid_i=0xFFFF)))
        self.assertTrue(p["cs_ok"])

    def test_bad_checksum_still_decodes(self):
        p = decode_packet(list(frame(good=False)))
        self.assertFalse(p["cs_ok"])
        self.assertEqual(p["addr"], 1)

    def test_not_a_frame(self):
        self.assertIsNone(decode_packet([0] * 25))
        self.assertIsNone(decode_packet(list(frame())[:24]))

    def test_unknown_enum_is_shown(self):
        self.assertEqual(gun_name(9), "UNKNOWN(9)")

    def test_human_readable(self):
        readable = PacketDecoder.human_readable(decode_packet(list(frame(gun=4, wlc=2))))
        self.assertEqual((readable["gun"], readable["wlc_prio"]), ("CHARGING", "SEQUENTIAL"))


class BufferTest(unittest.TestCase):
    def test_noise_between_frames_is_skipped(self):
        data = list(b"\x00\xFF" + frame(addr=1) + b"\x11\x22\x33" + frame(addr=2))
        packets, rest = extract_from_buffer(data)
        self.assertEqual([p["addr"] for p in packets], [1, 2])
        self.assertEqual(rest, [])

    def test_partial_frame_is_carried(self):
        data = list(frame())
        packets, rest = extract_from_buffer(data[:10])
        self.assertEqual((packets, rest), ([], data[:10]))

    def test_every_chunk_size_gives_the_same_packets(self):
        stream = b"\x01" + frame(addr=1) + frame(addr=2) + b"\xAA\xBB" + frame(addr=3)
        for size in range(1, 30):
            decoder = PacketDecoder()
            seen = []
            for i in range(0, len(stream), size):
                seen += [p["addr"] for p, _, _ in decoder.feed(stream[i:i + size])]
            self.assertEqual(seen, [1, 2, 3], f"chunk size {size}")

    def test_truncated_frame_does_not_lose_the_next_one(self):
        data = list(frame(addr=1)[:15] + frame(addr=2) + frame(addr=3))
        packets, _ = extract_from_buffer(data)
        self.assertEqual([(p["addr"], p["cs_ok"]) for p in packets], [(1, False), (2, True), (3, True)])

    def test_every_byte_is_accounted_for(self):
        stream = b"\x01\x02" + frame(addr=1)[:15] + b"\x09" + frame(addr=2) + b"\x07"
        items, rest = scan_buffer(list(stream))
        self.assertEqual(bytes(sum((raw for raw, _ in items), [])) + bytes(rest), stream)

    def test_feed_returns_raw_and_definition(self):
        decoder = PacketDecoder(AddressLoader("missing.xlsx"))
        (p, raw, packet_def), = decoder.feed(frame())
        self.assertEqual(bytes(raw), frame())
        self.assertEqual(packet_def.decode_all(raw)["Actual Charging Power"], "25.0 kW")
        self.assertEqual(p["addr"], 1)


class LogLineTest(unittest.TestCase):
    def test_docklight_rx(self):
        ts, raw = parse_rx_line(docklight_line(frame()))
        self.assertEqual((ts, bytes(raw)), ("26-08-2026 12:43:26.123", frame()))

    def test_own_txt_log_rx(self):
        line = f"26-08-2026 12:45:01.123  [RX]  {frame().hex(' ').upper()}  |  DLB Status Packet  |  addr=1  gun=CHARGING\n"
        self.assertEqual(bytes(parse_rx_line(line)[1]), frame())

    def test_tx_and_other_lines_are_ignored(self):
        self.assertIsNone(parse_rx_line(docklight_line(frame(), direction="TX")))
        self.assertIsNone(parse_rx_line("# DLB Monitor Log\n"))
        self.assertIsNone(parse_rx_line("26-08-2026 12:43:26.123 [RX] - not hex\n"))


class CliAgreesWithLibraryTest(unittest.TestCase):
    """dlb_monitor.py must stay standalone, so its copy of the decoder is checked against the library."""

    def test_decoders_match(self):
        for raw in (frame(), frame(good=False), frame(gun=9, wlc=7), frame(grid=0xFFFF, grid_i=0xFFFF)):
            self.assertEqual(dlb_monitor.decode_packet(list(raw)), decode_packet(list(raw)))

    def test_buffer_scans_match(self):
        data = list(b"\x05" + frame(addr=1)[:15] + frame(addr=2) + frame(addr=3, good=False) + b"\xAA")
        self.assertEqual(dlb_monitor.extract_from_buffer(data), extract_from_buffer(data))

    def test_line_parsers_match(self):
        line = docklight_line(frame())
        self.assertEqual(dlb_monitor.parse_rx_line(line), parse_rx_line(line))

    def test_renders_a_log(self):
        state = dlb_monitor.MonitorState()
        for line in (docklight_line(frame(addr=2)), docklight_line(frame(addr=2, good=False))):
            state.feed_line(line)
        block = "\n".join(dlb_monitor.render_charger_block(state, 2) + dlb_monitor.render_summary(state))
        self.assertIn("Charger 2", block)
        self.assertIn("CHARGING", block)
        self.assertIn("errors 1", block)


class AddressLoaderTest(unittest.TestCase):
    def test_missing_file_uses_static_fallback_without_error(self):
        loader = AddressLoader("missing.xlsx")
        self.assertEqual((loader.source, loader.status), (STATIC_SOURCE, STATIC_SOURCE))
        self.assertTrue(loader.find(list(frame())))
        self.assertEqual(len(loader.find(list(frame())).fields), 19)

    def test_static_definition_matches_the_decoder(self):
        raw = list(frame(addr=7, chg=11, grid=300, actual=123, grid_i=456))
        fields = {f.name: f.extract(raw) for f in AddressLoader("missing.xlsx").defs[0].fields}
        p = decode_packet(raw)
        self.assertEqual(fields["Charger Address"], p["addr"])
        self.assertEqual(fields["Max Grid Power"], p["grid_max"])
        self.assertAlmostEqual(fields["Actual Charging Power"], p["actual_pwr"])
        self.assertEqual(fields["Dynamic Grid Current"], p["grid_current"])

    def test_excel_sheet_rules(self):
        from openpyxl import Workbook

        book = Workbook()
        sheet = book.active
        sheet.title = "Status"
        sheet.append(["Byte", "Field", "Notes"])
        sheet.append(["0–2", "Header", "fixed"])
        sheet.append([3, "Charger Address (uint8)", "network address"])
        sheet.append(["10-11", "Actual Charging Power (uint16)", "raw ÷10"])
        sheet.append(["8", "Config Changed flag", None])
        sheet.append(["17", "Final Current (A)", None])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Addressing.xlsx"
            book.save(path)
            loader = AddressLoader(path)
        self.assertEqual(loader.source, "Excel (Addressing.xlsx)")
        packet = loader.defs[0]
        self.assertEqual(packet.name, "Status")
        by_name = {f.name: f for f in packet.fields}
        self.assertEqual(by_name["Charger Address"].description, "network address")
        actual = by_name["Actual Charging Power"]
        self.assertEqual((actual.start, actual.end, actual.dtype, actual.scale, actual.unit), (10, 11, "uint16", 0.1, "kW"))
        self.assertEqual(by_name["Config Changed flag"].dtype, "bool")
        self.assertEqual(by_name["Final Current"].unit, "A")
        self.assertEqual(actual.format_value(list(frame(actual=250))), "25.0 kW")

    @unittest.skipUnless(DEFAULT_XLSX.exists(), "Addressing.xlsx not in this copy")
    def test_shipped_workbook_agrees_with_the_decoder(self):
        loader = AddressLoader()
        self.assertEqual(loader.status, "Excel (Addressing.xlsx)")
        packet = loader.defs[0]
        self.assertEqual(packet.length, 25)
        self.assertEqual(sum(f.end - f.start + 1 for f in packet.fields), 25, "every byte defined once")

        raw = list(frame(addr=7, chg=11, active=2, grid=300, gun=4, actual=123, wlc=2, curr=32))
        values = packet.decode_all(raw)
        p = decode_packet(raw)
        self.assertEqual(values["Header"], "AA BB CC")
        self.assertEqual(values["Actual_Charging_Power"], f"{p['actual_pwr']} kW")
        by_field = {
            "Charger_Address": "addr", "Charging_Power": "chg_pwr", "Active_Charger_Count": "active_cnt",
            "Max_Grid_Power_kW": "grid_max", "Max_Data_Changed_state": "cfg_chg", "Charging_Status": "gun",
            "Power_Change_Offset": "pwr_off", "Safe_Power_Offset": "safe_off", "WLC_priority": "wlc_prio",
            "WLC_Priority_Mode_Changed_state": "prio_chg", "Comm_Charger_Count": "comm_cnt",
            "Final_charging_previous_current": "prev_curr", "Network_ID": "net_id",
            "Active_Priority_Count": "prio_active", "Solar_Flag": "solar",
            "Dynamic_Grid_Current": "grid_current",
        }
        self.assertEqual(values["Dynamic_Grid_Current"], "450", "raw reading: no scaling, no unit")
        for name, key in by_field.items():
            self.assertEqual(values[name].split()[0], str(p[key]), name)

    def test_corrupt_file_falls_back_and_reports(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Addressing.xlsx"
            path.write_bytes(b"not a workbook")
            loader = AddressLoader(path)
        self.assertEqual(loader.source, STATIC_SOURCE)
        self.assertNotEqual(loader.status, STATIC_SOURCE)


if __name__ == "__main__":
    unittest.main()
