"""Relay card, voltage map and controller, against the fake card."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path

from helpers import FakeCard, card_with, sample_map

from ev_simulator import voltage_map as vm
from ev_simulator.controller import EvSimulator
from ev_simulator.relay_card import CardSettings, NotConnected, RelayCardError, bits_text, normalise_port


class Card(unittest.TestCase):
    def test_main_py_defaults_and_ports(self) -> None:
        s = CardSettings("COM5")
        self.assertEqual((s.slave_id, s.baudrate, s.timeout_s), (0x70, 9600, 1.0))
        self.assertEqual(normalise_port(" 5 "), "COM5")
        self.assertEqual(normalise_port("COM12"), "COM12")
        with self.assertRaises(ValueError):
            CardSettings("COM5", slave_id=0)
        with self.assertRaises(ValueError):
            CardSettings(" ")

    def test_reads_and_writes(self) -> None:
        fake = FakeCard(relays=0x0005, status=0xBEEF)
        card = card_with(fake)
        with self.assertRaises(NotConnected):
            card.read_relays()
        card.open()
        self.assertEqual(card.read_relays(), 0x0005)
        self.assertEqual(card.read_status(), 0xBEEF)
        self.assertEqual(card.read_coils(), 0x0005)
        card.write_relays(0x0102)
        card.write_coil(3, True)
        self.assertEqual(fake.relays, 0x010A)
        self.assertEqual(fake.writes, [("register", 0, 0x0102), ("coil", 3, True)])
        with self.assertRaises(ValueError):
            card.write_relays(0x10000)
        card.close()
        self.assertFalse(fake.opened)

    def test_failures_are_errors_with_the_reason(self) -> None:
        fake = FakeCard()
        card = card_with(fake)
        card.open()
        fake.silent = True
        with self.assertRaisesRegex(RelayCardError, "no valid answer"):
            card.read_relays()
        fake.silent, fake.error = False, True
        with self.assertRaisesRegex(RelayCardError, "answered with an error.*0x70"):
            card.write_relays(1)
        fake = FakeCard()
        fake.open_ok = False
        with self.assertRaisesRegex(RelayCardError, "Could not open COM9"):
            card_with(fake).open()

    def test_bits_text(self) -> None:
        self.assertEqual(bits_text(0), "0x0000 (all off)")
        self.assertEqual(bits_text(1), "0x0001 (relay 0 on)")
        self.assertEqual(bits_text(0x8005), "0x8005 (relays 0, 2, 15 on)")


class Map(unittest.TestCase):
    def test_empty_until_set_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            m = vm.load(Path(tmp) / "missing.json")
        self.assertFalse(m.any_set)
        self.assertIsNone(m.voltage_of(0))
        with self.assertRaises(vm.VoltageMapError):
            m.target("9V", 0)

    def test_shipped_map_is_the_bench_wiring(self) -> None:
        """Relay 0 = simulator ON, relay 1 = 12 V to 9 V, relay 2 = 9 V to 6 V (bench, 2026-12-07)."""
        from ev_simulator import paths

        m = vm.load(paths.VOLTAGE_MAP_FILE)
        self.assertEqual(m.states, {"12V": frozenset({0}), "9V": frozenset({0, 1}), "6V": frozenset({0, 1, 2})})
        self.assertEqual([m.voltage_of(r) for r in (0x0, 0x1, 0x3, 0x7)], [None, "12V", "9V", "6V"])
        self.assertEqual(m.target("12V", 0x0007), 0x0001)           # 6 V -> 12 V: relays 1 and 2 off, 0 stays on

    def test_target_keeps_the_other_relays(self) -> None:
        m = sample_map()
        self.assertEqual(m.used_mask, 0b11)
        self.assertEqual(m.target("6V", 0xF000), 0xF003)
        self.assertEqual(m.target("9V", 0xF003), 0xF001)
        self.assertEqual(m.target("12V", 0xF003), 0xF000)
        self.assertEqual(m.voltage_of(0xF001), "9V")
        self.assertEqual(m.voltage_of(0x0002), None)         # relay 1 alone is none of the three

    def test_invalid_maps(self) -> None:
        with self.assertRaisesRegex(vm.VoltageMapError, "same relays"):
            vm.VoltageMap({"12V": frozenset(), "9V": frozenset(), "6V": None})
        with self.assertRaisesRegex(vm.VoltageMapError, "0 to 15"):
            vm.VoltageMap({"12V": None, "9V": frozenset({16}), "6V": None})
        with self.assertRaisesRegex(vm.VoltageMapError, "no relays set"):
            vm.VoltageMap({"12V": None, "9V": frozenset({0}), "6V": None}, on_failure="12V")
        with self.assertRaises(vm.VoltageMapError):
            vm.VoltageMap.from_json({"states": {"9V": "0"}})

    def test_save_and_load(self) -> None:
        m = sample_map(verified=True, verified_note="scope", on_failure="12V")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "voltage_map.json"
            vm.save(m, path)
            self.assertEqual(json.loads(path.read_text())["states"], {"12V": [], "9V": [0], "6V": [0, 1]})
            back = vm.load(path)
        self.assertEqual((back.states, back.verified, back.verified_note, back.on_failure),
                         (m.states, True, "scope", "12V"))


class Controller(unittest.TestCase):
    def setUp(self) -> None:
        self.fake = FakeCard(relays=0x0100)          # relay 8 belongs to something else and must stay
        self.sim = EvSimulator(card_with(self.fake), sample_map())
        self.assertTrue(self.sim.connect().ok)

    def test_connect_switches_nothing(self) -> None:
        self.assertEqual(self.fake.writes, [])
        self.assertEqual(self.sim.last_relays, 0x0100)

    def test_each_voltage_and_the_transitions(self) -> None:
        for v, relays in (("12V", 0x0100), ("9V", 0x0101), ("6V", 0x0103), ("12V", 0x0100), ("6V", 0x0103),
                          ("9V", 0x0101)):
            r = self.sim.set_voltage(v)
            self.assertTrue(r.ok, r.error)
            self.assertEqual((self.fake.relays, r.relays_after, self.sim.voltage_of(r.relays_after)), (relays, relays, v))
        self.assertIn("Measure the CP", r.message)

    def test_unset_voltage_writes_nothing(self) -> None:
        self.sim.vmap = vm.VoltageMap({"12V": frozenset(), "9V": frozenset({0}), "6V": None})
        r = self.sim.set_voltage("6V")
        self.assertFalse(r.ok)
        self.assertIn("No relays are set up for 6V", r.error)
        self.assertEqual(self.fake.writes, [])

    def test_no_success_without_the_card(self) -> None:
        self.fake.silent = True
        r = self.sim.set_voltage("9V")
        self.assertFalse(r.ok)
        self.assertIn("no valid answer", r.error)
        self.assertEqual(self.fake.relays, 0x0100)

    def test_write_acknowledged_but_relays_unchanged(self) -> None:
        self.fake.ignore_writes = True
        r = self.sim.set_voltage("6V")
        self.assertFalse(r.ok)
        self.assertIn("NOT set", r.message)
        self.assertIn("read back as 0x0100", r.error)
        self.assertEqual(r.relays_after, 0x0100)

    def test_on_failure_returns_to_the_chosen_voltage(self) -> None:
        self.sim.vmap = sample_map(on_failure="12V")
        self.sim.set_voltage("9V")

        def write_fails_once(address, value, *, device_id, _orig=self.fake.write_register):
            self.fake.write_register = _orig
            raise ConnectionError("line noise")
        self.fake.write_register = write_fails_once            # type: ignore[method-assign]
        r = self.sim.set_voltage("6V")
        self.assertFalse(r.ok)
        self.assertIn("Returned to 12V", r.message)
        self.assertEqual(self.fake.relays, 0x0100)
        self.assertEqual(self.sim.voltage_of(r.relays_after), "12V")

    def test_one_operation_at_a_time(self) -> None:
        entered, release = threading.Event(), threading.Event()
        original = self.fake.read_holding_registers

        def slow(*a, **kw):
            entered.set()
            release.wait(5)
            return original(*a, **kw)
        self.fake.read_holding_registers = slow                 # type: ignore[method-assign]
        results = []
        t = threading.Thread(target=lambda: results.append(self.sim.set_voltage("9V")))
        t.start()
        self.assertTrue(entered.wait(5))
        refused = self.sim.set_voltage("6V")
        release.set()
        t.join(5)
        self.assertTrue(refused.busy)
        self.assertFalse(refused.ok)
        self.assertTrue(results[0].ok)
        self.assertEqual(self.fake.relays, 0x0101)
        self.assertEqual(len(self.fake.writes), 1)

    def test_single_relays_both_ways(self) -> None:
        r = self.sim.set_relay(4, True)
        self.assertTrue(r.ok, r.error)
        self.assertEqual(self.fake.relays, 0x0110)
        r = self.sim.set_relay(4, False, method="coil")
        self.assertTrue(r.ok, r.error)
        self.assertEqual(self.fake.relays, 0x0100)
        self.assertEqual(self.fake.writes, [("register", 0, 0x0110), ("coil", 4, False)])
        self.fake.ignore_writes = True
        self.assertFalse(self.sim.set_relay(5, True, method="coil").ok)
        self.assertFalse(self.sim.set_relay(9, True).ok)

    def test_disconnected(self) -> None:
        self.assertTrue(self.sim.disconnect().ok)
        r = self.sim.set_voltage("9V")
        self.assertFalse(r.ok)
        self.assertIn("Not connected", r.error)
        self.assertEqual(self.fake.writes, [])

    def test_card_silent_at_connect(self) -> None:
        fake = FakeCard()
        fake.silent = True
        r = EvSimulator(card_with(fake), sample_map()).connect()
        self.assertFalse(r.ok)
        self.assertIn("did not answer", r.message)
        self.assertEqual(fake.writes, [])


if __name__ == "__main__":
    unittest.main()
