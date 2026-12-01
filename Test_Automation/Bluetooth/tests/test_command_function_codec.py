"""BLE Command Function frame codec (spec Section 10, item 4, plus the Section 6.4 decoders)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ble_ate.command_function import codec, operations, registry  # noqa: E402

REG = registry.load()


def h(text: str) -> bytes:
    return bytes.fromhex(text)


class SectionTenValues(unittest.TestCase):
    """The exact values listed in the spec's acceptance check 4."""

    def test_float_100(self) -> None:
        self.assertEqual(codec.encode_float32(100.0), h("42 C8 00 00"))

    def test_float_5_8(self) -> None:
        self.assertEqual(codec.encode_float32(5.8), h("40 B9 99 9A"))

    def test_uint32_60000(self) -> None:
        self.assertEqual(codec.encode_uint32(60000), h("00 00 EA 60"))

    def test_float_0_0442(self) -> None:
        self.assertEqual(codec.encode_float32(0.0442), h("3D 35 0B 0F"))

    def test_float_minus_0_1525(self) -> None:
        self.assertEqual(codec.encode_float32(-0.1525), h("BE 1C 28 F6"))

    def test_uint32_120000(self) -> None:
        self.assertEqual(codec.encode_uint32(120000), h("00 01 D4 C0"))

    def test_get_frame_0x0a(self) -> None:
        self.assertEqual(codec.get_frame(0x0A, 0x00), h("10 AC 0A 00 00 00 00 00"))
        self.assertEqual(REG.by_id("0x0A").raw["get_frame"], "10 AC 0A 00 00 00 00 00")

    def test_ff_is_rejected(self) -> None:
        self.assertTrue(codec.is_rejected(h("10 AC 32 01 FF FF FF FF")))
        self.assertTrue(codec.is_rejected(h("FF FF FF FF")))
        self.assertFalse(codec.is_rejected(h("10 AC 32 01 00 12 D6 87")))
        self.assertFalse(codec.is_rejected(h("10 AC 32 01 FF FF FF")))


class Frames(unittest.TestCase):
    def test_sheet_set_examples(self) -> None:
        # Word guide 5.8: 0xE3 upper limit 100, 0x94 sub 0x01 = 120000 ms, 0x95 sub 0x01 = 5.8, 0xDE port 8883
        self.assertEqual(codec.build_frame(0xE3, 0x01, codec.encode_float32(100.0)), h("10 AC E3 01 42 C8 00 00"))
        self.assertEqual(codec.build_frame(0x94, 0x01, codec.encode_uint32(120000)), h("10 AC 94 01 00 01 D4 C0"))
        self.assertEqual(codec.build_frame(0x95, 0x01, codec.encode_float32(5.8)), h("10 AC 95 01 40 B9 99 9A"))
        self.assertEqual(codec.build_frame(0xDE, 0x01, codec.encode_byte_fields({"D6": 0x22, "D7": 0xB3})),
                         h("10 AC DE 01 00 00 22 B3"))

    def test_frame_is_always_eight_bytes(self) -> None:
        with self.assertRaises(codec.CodecError):
            codec.build_frame(0x10, 0x01, b"\x00\x00\x00")
        with self.assertRaises(codec.CodecError):
            codec.build_frame(0x100, 0x00)

    def test_uint8_and_ranges(self) -> None:
        self.assertEqual(codec.encode_uint8_d7(5), h("00 00 00 05"))
        for bad in (lambda: codec.encode_uint8_d7(256), lambda: codec.encode_uint32(-1),
                    lambda: codec.encode_float32(float("nan"))):
            with self.assertRaises(codec.CodecError):
                bad()

    def test_parse_byte(self) -> None:
        self.assertEqual(codec.parse_byte("30"), 30)
        self.assertEqual(codec.parse_byte("0x1E"), 30)
        with self.assertRaises(codec.CodecError):
            codec.parse_byte("256")

    def test_field_literals(self) -> None:
        self.assertEqual(codec.default_data(REG.by_id("0x6B")), h("00 00 00 01"))   # sheet: data 00 00 00 01
        self.assertEqual(codec.default_data(REG.by_id("0x53")), h("00 00 00 00"))


class Ascii(unittest.TestCase):
    def test_ble_name_sheet_example(self) -> None:
        plan = operations.ascii_plan(REG.by_id("0x5B"), "BLENAMESET01")
        self.assertEqual([codec.to_hex(f) for f in plan.frames], [
            "10 AC 5B 01 42 4C 45 4E", "10 AC 5B 11 41 4D 45 53", "10 AC 5B 21 45 54 30 31", "10 AC 5B 31 00 00 00 00"])
        self.assertTrue(plan.reboot)
        with self.assertRaises(codec.CodecError):
            operations.ascii_plan(REG.by_id("0x5B"), "THIRTEENCHARS")

    def test_serial_number_sequence_ends_with_5b31(self) -> None:
        plan = operations.ascii_plan(REG.by_id("0x4B"), "ABCDEFGHIJKLMNOP")
        self.assertEqual([f[3] for f in plan.frames[:4]], [0x01, 0x11, 0x21, 0x31])
        self.assertEqual(plan.frames[0][4:], b"ABCD")
        self.assertEqual(plan.frames[-1], h("10 AC 5B 31 00 00 00 00"))
        self.assertTrue(operations.reboots(REG.by_id("0x5B"), plan.frames[-1]))

    def test_rms_url_chunks_and_commit(self) -> None:
        plan = operations.ascii_plan(REG.by_id("0xDD"), "mqtts://a")
        self.assertEqual([codec.to_hex(f) for f in plan.frames], [
            "10 AC DD 01 01 6D 71 74", "10 AC DD 01 02 74 73 3A", "10 AC DD 01 03 2F 2F 61", "10 AC DD 01 FF 00 00 00"])
        with self.assertRaises(codec.CodecError):
            operations.ascii_plan(REG.by_id("0xDD"), "x" * 129)

    def test_ftp_url_ends_with_nul(self) -> None:
        frames = operations.ascii_plan(REG.by_id("0xDA"), "ftp://abc").frames   # 9 chars + NUL -> 3 words
        self.assertEqual([f[3] for f in frames], [0x01, 0x02, 0x03])
        self.assertEqual(frames[-1][4:], b"c\0\0\0")
        frames = operations.ascii_plan(REG.by_id("0xDA"), "abcd").frames        # 4 chars: a 2nd word for the NUL
        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[1][4:], bytes(4))

    def test_authorization_key_words(self) -> None:
        frames = operations.ascii_plan(REG.by_id("0xD6"), "00" * 64, as_hex=True).frames
        self.assertEqual([f[3] for f in frames], list(range(0x01, 0x11)))

    def test_join_ascii(self) -> None:
        self.assertEqual(codec.join_ascii([h("10 AC 4B 00 41 42 43 44"), h("10 AC 4B 10 45 46 00 00")]), "ABCDEF")


class Decoders(unittest.TestCase):
    def decode(self, cid: str, reply: str, sub: int = 0) -> codec.Decoded:
        return codec.decode_value(REG.by_id(cid), sub, h(reply))

    def test_float_reply(self) -> None:
        self.assertEqual(self.decode("0x0A", "10 AC 0A 00 42 C8 00 00").text, "100")

    def test_alarms_low_word(self) -> None:
        d = self.decode("0x39", "10 AC 39 00 00 04 00 01")
        self.assertIn("MAINS_FAIL", d.text)
        self.assertIn("status: TRACK_TEMP_DERATE", d.text)
        self.assertEqual(len(d.details), 32 + 4)            # 32 bit lines + the 4 sheet field lines

    def test_alarms_high_word(self) -> None:
        d = self.decode("0x39", "10 AC 39 10 01 00 00 01", sub=0x10)
        self.assertIn("MAINS_RPH_FAIL", d.text)              # bit 32
        self.assertIn("GSM_COMM_FAULT", d.text)              # bit 56 = D4 0x01

    def test_gun_states(self) -> None:
        self.assertEqual(self.decode("0x67", "10 AC 67 00 00 05 02 04").text,
                         "GUN1 CHARGING (0x04) · GUN2 GUN CONNECTED (0x02) · GUN3 FAULT (0x05)")

    def test_versions_time_date_duty_kwh(self) -> None:
        self.assertEqual(self.decode("0x52", "10 AC 52 00 23 27 04 04").text, "35.39.4.4")
        self.assertTrue(self.decode("0x3F", "10 AC 3F 00 00 1E 2D 0C").text.startswith("12:45:30"))
        self.assertTrue(self.decode("0x40", "10 AC 40 00 00 10 0A 7E").text.startswith("2026-11-16"))
        self.assertTrue(self.decode("0x3E", "10 AC 3E 00 00 00 01 F9").text.startswith("50.5 %"))
        self.assertTrue(self.decode("0x4E", "10 AC 4E 00 00 00 00 64").text.startswith("1000 Wh"))

    def test_control_pilot(self) -> None:
        self.assertTrue(self.decode("0x1C", "10 AC 1C 00 0C 0C 01 15").text.startswith("state B1 (D7 = 21)"))

    def test_unspecified_encoding_is_raw_with_hint(self) -> None:
        d = self.decode("0x01", "10 AC 01 00 00 00 30 39")
        self.assertFalse(d.confirmed)
        self.assertIn("12345", d.text)
        self.assertIn(codec.UNCONFIRMED, d.text)

    def test_long_reply_is_raw_and_ascii(self) -> None:
        d = self.decode("0xE1", "10 AC E1 00 41 42 43 44 45 46")
        self.assertFalse(d.confirmed)
        self.assertIn("ABCDEF", d.text)


class Validation(unittest.TestCase):
    def test_limits_from_the_sheet(self) -> None:
        self.assertEqual(codec.limits(REG.by_id("0x95 (D3 0x00)")), (-20.0, 40.0))
        self.assertEqual(codec.limits(REG.by_id("0xE3")), (60.0, 130.0))
        self.assertEqual(codec.limits(REG.by_id("0x94 (D3 0x00)")), (60000.0, 300000.0))
        self.assertTrue(codec.range_warning(REG.by_id("0xE3"), 150))
        self.assertEqual(codec.range_warning(REG.by_id("0xE3"), 100), "")
        self.assertIsNone(codec.limits(REG.by_id("0x10")))   # not restricted by the sheet


if __name__ == "__main__":
    unittest.main()
