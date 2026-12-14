"""Register order check: a simulated meter whose float register order differs from the map's."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from energy_meter import paths  # noqa: E402
from energy_meter.app import EnergyMeterApp  # noqa: E402
from rootline_common.testing import temp_rootline  # noqa: E402
from energy_meter.config import loader  # noqa: E402
from energy_meter.decoders.register_decoder import Layout, encode  # noqa: E402
from energy_meter.diagnostics import register_order  # noqa: E402
from energy_meter.services.meter_service import MeterService, RecoveryPolicy  # noqa: E402
from energy_meter.simulator.simulated_meter import DEFAULT_VALUES, SimulatedMeter  # noqa: E402

KEY = "selec/EM4M-3P-C-100A"
FAST = RecoveryPolicy(delays_s=(0.05,), max_attempts=3, fail_cycles_reconnect=3)


def until(cond, timeout=4.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


def with_order(cfg: loader.MeterConfig, byte_order: str, word_order: str) -> loader.MeterConfig:
    """The same map with another register order (what the real meter does)."""
    doc = json.loads(cfg.path.read_text(encoding="utf-8"))
    for reg in doc["registers"]:
        reg["byte_order"] = byte_order
        if int(reg.get("register_count", 1)) >= 2:
            reg["word_order"] = word_order
    parsed = loader.parse(doc, cfg.key, cfg.path)
    assert not parsed.errors, parsed.errors
    return parsed


def raw_words(cfg: loader.MeterConfig, byte_order: str, word_order: str) -> dict[str, list[int]]:
    return {r.parameter: encode(DEFAULT_VALUES[r.parameter], Layout(r.layout.data_type, byte_order, word_order),
                                r.scaling_factor, r.unit_factor)
            for r in cfg.registers if r.available and r.parameter in DEFAULT_VALUES}


class Check(unittest.TestCase):
    def setUp(self) -> None:
        # Works whatever order the shipped map holds (the EM4M was set to 'big' on a real meter on 2026-11-23).
        self.cfg = next(c for c in loader.load_all() if c.key == KEY)
        self.word = self.cfg.registers[0].layout.word_order
        self.other = "little" if self.word == "big" else "big"

    def test_finds_the_other_word_order(self) -> None:
        result = register_order.check(self.cfg, raw_words(self.cfg, "big", self.other))
        self.assertIsNotNone(result.best, result.verdict)
        self.assertEqual((result.best.byte_order, result.best.word_order), ("big", self.other))
        self.assertFalse(result.best.current)
        self.assertAlmostEqual(result.best.value("frequency"), 50.0, places=3)
        self.assertIn("Use ", result.verdict)
        current = next(c for c in result.candidates if c.current)
        self.assertFalse(any(s.plausible for s in current.samples if s.parameter == "frequency"))

    def test_confirms_a_right_map(self) -> None:
        result = register_order.check(self.cfg, raw_words(self.cfg, "big", self.word))
        self.assertTrue(result.current_is_best)
        self.assertIn("order is right", result.verdict)

    def test_byte_swapped_meter(self) -> None:
        result = register_order.check(self.cfg, raw_words(self.cfg, "little", self.word))
        self.assertEqual((result.best.byte_order, result.best.word_order), ("little", self.word))

    def test_no_data_and_zeros_give_no_answer(self) -> None:
        self.assertIsNone(register_order.check(self.cfg, {}).best)
        zeros = {p: [0, 0] for p in raw_words(self.cfg, "big", self.other)}
        self.assertIsNone(register_order.check(self.cfg, zeros).best)

    def test_wrong_addresses_are_not_blamed_on_the_order(self) -> None:
        raw = raw_words(self.cfg, "big", self.other)
        raw["frequency"] = [0x1234, 0x5678]             # nonsense in every order
        result = register_order.check(self.cfg, raw)
        self.assertIsNone(result.best)
        self.assertIn("frequency", result.verdict)

    def test_apply_writes_only_the_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "EM4M-3P-C-100A.json"
            shutil.copyfile(self.cfg.path, path)
            cfg = replace(self.cfg, path=path)
            backup = register_order.apply(cfg, "big", self.other, "test evidence")
            self.assertTrue(backup.exists())
            new = loader.parse(json.loads(path.read_text(encoding="utf-8")), KEY, path)
            self.assertEqual(new.errors, ())
            self.assertEqual({r.layout.word_order for r in new.registers}, {self.other})
            self.assertFalse(new.verified)                                     # still to be compared with the display
            self.assertIn("test evidence", new.verification["notes"])
            self.assertEqual([(r.parameter, r.address, r.layout.data_type) for r in new.registers],
                             [(r.parameter, r.address, r.layout.data_type) for r in self.cfg.registers])


class AppFlow(unittest.TestCase):
    def test_check_apply_and_reconnect(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            meters = Path(tmp) / "meters"
            shutil.copytree(paths.METERS_DIR, meters)
            app = EnergyMeterApp(meters_dir=meters, settings_file=Path(tmp) / "s.json")
            stored = app.config(KEY)
            other = "little" if stored.registers[0].layout.word_order == "big" else "big"
            meter = SimulatedMeter(with_order(stored, "big", other))            # a meter in the other order
            comm = replace(stored.communication, polling_interval_ms=100, timeout=0.05)
            app.service = MeterService(stored, comm, "COM_TEST", transport_factory=meter.reopen, policy=FAST)
            app.service.start(allow_unverified=True)
            try:
                self.assertTrue(until(lambda: any(v["raw"] for v in app.service.raw_readings().values())))
                garbage = app.service.snapshot().measurements["voltage_r"]
                self.assertFalse(garbage.validity == "valid" and abs(garbage.value - 230.1) < 1)
                found = app.check_register_order()
                self.assertTrue(found["ok"])
                self.assertEqual((found["check"]["best"]["byte_order"], found["check"]["best"]["word_order"]),
                                 ("big", other))
                self.assertFalse(app.apply_register_order("little", other)[0])  # not what the meter supports
                ok, message = app.apply_register_order("big", other)
                self.assertTrue(ok, message)
                self.assertEqual(app.config(KEY).registers[0].layout.word_order, other)
                self.assertTrue(until(lambda: app.service.snapshot().measurements["voltage_r"].validity == "valid"))
                self.assertAlmostEqual(app.service.snapshot().measurements["voltage_r"].value, 230.1, places=2)
                self.assertAlmostEqual(app.service.snapshot().measurements["frequency"].value, 50.0, places=2)
                self.assertTrue(app.check_register_order()["check"]["current_is_best"])
                self.assertTrue((meters / "selec" / "EM4M-3P-C-100A.json.bak").exists())
            finally:
                app.shutdown()

    def test_simulator_port_refuses_apply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, temp_rootline(Path(tmp)):      # Connect needs a data folder
            app = EnergyMeterApp(settings_file=Path(tmp) / "s.json")
            ok, _ = app.connect(KEY, "SIM", app.comm_for(KEY), allow_unverified=True)
            self.assertTrue(ok)
            try:
                self.assertTrue(until(lambda: any(v["raw"] for v in app.service.raw_readings().values())))
                self.assertTrue(app.check_register_order()["check"]["current_is_best"])
                self.assertFalse(app.apply_register_order("big", "big")[0])
            finally:
                app.shutdown()


if __name__ == "__main__":
    unittest.main()
