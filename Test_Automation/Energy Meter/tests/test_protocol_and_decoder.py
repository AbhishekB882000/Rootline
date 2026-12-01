"""Modbus RTU framing / CRC, the register decoder, and the block planner (pure, no I/O)."""
from __future__ import annotations

import struct
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from energy_meter.communication import modbus_rtu as rtu  # noqa: E402
from energy_meter.communication import planner  # noqa: E402
from energy_meter.config import loader  # noqa: E402
from energy_meter.decoders.register_decoder import DecodeError, Layout, decode, encode, raw_value  # noqa: E402


class Crc(unittest.TestCase):
    def test_known_frame(self) -> None:
        # the classic Modbus example: read 10 holding registers from slave 1 = 01 03 00 00 00 0A C5 CD
        self.assertEqual(rtu.read_request(1, 3, 0, 10), bytes.fromhex("01 03 00 00 00 0A C5 CD"))

    def test_crc_check(self) -> None:
        frame = rtu.with_crc(bytes.fromhex("01 04 04 00 00 43 66"))
        self.assertTrue(rtu.crc_ok(frame))
        self.assertFalse(rtu.crc_ok(frame[:-1] + bytes((frame[-1] ^ 1,))))

    def test_request_limits(self) -> None:
        for bad in ((0, 3, 0, 1), (248, 3, 0, 1), (1, 6, 0, 1), (1, 3, 0, 126), (1, 3, 0xFFFF, 2)):
            with self.assertRaises(ValueError, msg=bad):
                rtu.read_request(*bad)


class FakePort:
    def __init__(self, reply: bytes) -> None:
        self.reply, self.sent = reply, b""

    def write(self, data: bytes) -> None:
        self.sent = data

    def read(self, size: int, deadline: float) -> bytes:
        chunk, self.reply = self.reply[:size], self.reply[size:]
        return chunk

    def reset_input(self) -> None:
        pass

    def close(self) -> None:
        pass


class Transact(unittest.TestCase):
    def run_with(self, reply: bytes, count: int = 2):
        return rtu.transact(FakePort(reply), 1, 4, 0, count, timeout=0.05)

    def test_ok(self) -> None:
        ex = self.run_with(rtu.with_crc(bytes.fromhex("01 04 04 08 FD 00 00")))
        self.assertEqual((ex.result, ex.crc, ex.registers), ("ok", "ok", [0x08FD, 0x0000]))

    def test_timeout_and_incomplete(self) -> None:
        self.assertEqual(self.run_with(b"").result, "timeout")
        ex = self.run_with(rtu.with_crc(bytes.fromhex("01 04 04 08 FD 00 00"))[:5])
        self.assertEqual(ex.result, "timeout")
        self.assertIn("Incomplete", ex.message)

    def test_crc_error(self) -> None:
        frame = rtu.with_crc(bytes.fromhex("01 04 04 08 FD 00 00"))
        ex = self.run_with(frame[:-1] + bytes((frame[-1] ^ 0x55,)))
        self.assertEqual((ex.result, ex.crc), ("crc", "bad"))

    def test_exception(self) -> None:
        ex = self.run_with(rtu.with_crc(bytes.fromhex("01 84 02")))
        self.assertEqual(ex.result, "exception")
        self.assertIn("illegal data address", ex.message)

    def test_wrong_slave_and_byte_count(self) -> None:
        self.assertEqual(self.run_with(rtu.with_crc(bytes.fromhex("02 04 04 08 FD 00 00"))).result, "invalid")
        ex = self.run_with(rtu.with_crc(bytes.fromhex("01 04 02 08 FD")), count=2)
        self.assertIn(ex.result, ("invalid", "timeout"))


class Decoder(unittest.TestCase):
    def test_integers(self) -> None:
        self.assertEqual(raw_value([0xFFFF], Layout("uint16")), 65535)
        self.assertEqual(raw_value([0xFFFF], Layout("int16")), -1)
        self.assertEqual(raw_value([0x0001, 0x0002], Layout("uint32")), 0x00010002)
        self.assertEqual(raw_value([0x0001, 0x0002], Layout("uint32", word_order="little")), 0x00020001)
        self.assertEqual(raw_value([0xFFFE, 0xFFFF], Layout("int32", word_order="little")), -2)

    def test_float32_orders(self) -> None:
        hi, lo = struct.unpack(">HH", struct.pack(">f", 230.0))      # 43 66 00 00
        self.assertEqual(decode([hi, lo], Layout("float32")), 230.0)
        self.assertEqual(decode([lo, hi], Layout("float32", word_order="little")), 230.0)
        swapped = [((w & 0xFF) << 8) | (w >> 8) for w in (hi, lo)]
        self.assertEqual(decode(swapped, Layout("float32", byte_order="little")), 230.0)

    def test_float64(self) -> None:
        words = list(struct.unpack(">HHHH", struct.pack(">d", 1234.5678)))
        self.assertAlmostEqual(decode(words, Layout("float64")), 1234.5678)
        self.assertAlmostEqual(decode(list(reversed(words)), Layout("float64", word_order="little")), 1234.5678)

    def test_scaling_and_units(self) -> None:
        # Gavazzi INT32, LSW first, Volt*10: 2301 -> 230.1 V; Watt*10 in W -> kW
        self.assertAlmostEqual(decode([2301, 0], Layout("int32", word_order="little"), 0.1), 230.1)
        self.assertAlmostEqual(decode([102710 & 0xFFFF, 102710 >> 16], Layout("int32", word_order="little"), 0.1, 1e-3),
                               10.271)

    def test_rejects_bad_input(self) -> None:
        with self.assertRaises(DecodeError):
            decode([1], Layout("float32"))
        with self.assertRaises(DecodeError):
            decode([0x7FC0, 0x0000], Layout("float32"))                     # NaN
        with self.assertRaises(DecodeError):
            decode([0x0000, 0x7FFF], Layout("int32", word_order="little"), overflow_msw=0x7FFF)
        with self.assertRaises(DecodeError):
            decode([0xFFFF, 0x7FFF], Layout("int32", word_order="little"), overflow_value=0x7FFFFFFF)

    def test_round_trip(self) -> None:
        for layout, value in ((Layout("float32", "big", "little"), 49.97), (Layout("int32", "big", "little"), -1234.5),
                              (Layout("int16"), -0.981), (Layout("uint32"), 4000000.0)):
            scale = 0.001 if layout.data_type == "int16" else 0.1 if "int" in layout.data_type else 1.0
            self.assertAlmostEqual(decode(encode(value, layout, scale), layout, scale), value, places=3)


def reg(param, address, count=2, fc=4, group="g", prio=1):
    return loader.Register(param, param, fc, address, count, Layout("int32" if count == 2 else "int16"), 1.0, "V", 1.0,
                           True, True, group, prio)


class Planner(unittest.TestCase):
    def test_contiguous_merge_and_limit(self) -> None:
        regs = [reg(f"p{i}", 2 * i) for i in range(15)]                   # 30 registers
        blocks = planner.plan(regs, max_per_read=20)
        self.assertEqual([(b.address, b.count) for b in blocks], [(0, 20), (20, 10)])

    def test_gaps_groups_and_priority(self) -> None:
        regs = [reg("a", 0), reg("b", 4), reg("c", 0x40, group="energy", prio=2), reg("d", 0x10, fc=3)]
        self.assertEqual(len(planner.plan(regs, 20, max_gap=0)), 4)
        merged = planner.plan(regs, 20, max_gap=2)
        self.assertEqual([(b.function_code, b.address, b.count) for b in merged][:2], [(3, 0x10, 2), (4, 0, 6)])
        self.assertEqual(merged[-1].address, 0x40)                       # priority 2 last

    def test_split(self) -> None:
        block = planner.plan([reg("a", 0), reg("b", 2)], 20)[0]
        self.assertEqual([(b.address, b.count) for b in planner.split(block)], [(0, 2), (2, 2)])

    def test_disabled_and_unavailable_not_read(self) -> None:
        r = reg("a", 0)
        off = loader.Register(**{**r.__dict__, "parameter": "b", "address": 2, "enabled": False})
        na = loader.Register(**{**r.__dict__, "parameter": "c", "address": 4, "available": False})
        self.assertEqual(planner.plan([r, off, na], 20)[0].count, 2)


if __name__ == "__main__":
    unittest.main()
