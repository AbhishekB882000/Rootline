"""Calibration engine against the simulated charger (fake clock, real CommandService and codec)."""
from __future__ import annotations

import unittest
from dataclasses import replace

from helpers import CMAP, FAST, REG, Rig  # noqa: F401

from ble_ate.command_function.service import Result
from calibration import mapping
from calibration.engine import CalError, Settings, Status, error_pct, next_gain
from calibration.engine import from_default_pct


class Formula(unittest.TestCase):
    def test_error_percent(self) -> None:
        self.assertAlmostEqual(error_pct(232.3, 230.0), 1.0, places=6)
        self.assertAlmostEqual(error_pct(227.7, 230.0), 1.0, places=6)
        self.assertIsNone(error_pct(1.0, 0.0))

    def test_gain_rule_matches_calibration_txt(self) -> None:
        # Calibration.txt: int(int(hex, 16) * DMM / debug)
        old, dmm, debug = 0x00400000, 230.0, 237.36
        new, _ = next_gain(old, dmm, debug, max_step_pct=50, max_total_pct=50)
        self.assertLessEqual(abs(new - int(old * dmm / debug)), 1)

    def test_limits(self) -> None:
        new, step = next_gain(1000000, 300.0, 230.0, max_step_pct=10, max_total_pct=25)
        self.assertEqual((new, round(step, 6)), (1100000, 1.1))           # clamped to 10 % per write
        with self.assertRaises(CalError):
            next_gain(1240000, 300.0, 230.0, original=1000000, max_step_pct=10, max_total_pct=25)
        with self.assertRaises(CalError):
            next_gain(1000000, 230.0, 0.0)
        with self.assertRaises(CalError):
            next_gain(1000000, 2300.0, -2300.0)                               # reversed CT
        new, _ = next_gain(1000000, 231.0, 230.0, damping=0.5)
        self.assertEqual(new, round(1000000 * (1 + (231 / 230 - 1) * 0.5)))
        # never further than max_default_pct from the factory default
        with self.assertRaises(CalError) as ctx:
            next_gain(1250000, 250.0, 230.0, default=1000000, max_default_pct=30, max_total_pct=50)
        self.assertIn("factory default", str(ctx.exception))
        new, _ = next_gain(1250000, 236.0, 230.0, default=1000000, max_default_pct=30, max_total_pct=50)
        self.assertLessEqual(new, 1300000)
        self.assertAlmostEqual(from_default_pct(1100000, 1000000), 10.0)

    def test_settings_validation(self) -> None:
        self.assertEqual(Settings().problems(), [])
        self.assertTrue(Settings(accuracy_pct=0).problems())
        self.assertTrue(Settings(kinds=()).problems())
        self.assertTrue(Settings(max_step_pct=30, max_total_pct=20).problems())


class Map(unittest.TestCase):
    def test_every_command_is_in_the_registry(self) -> None:
        self.assertEqual(len(CMAP.parameters), 9)
        self.assertEqual({p.gain_code for p in CMAP.parameters}, {0x04, 0x06, 0x08, 0x12, 0x9F, 0xA1, 0xB6, 0xB8, 0xBA})
        self.assertEqual({p.reading_code for p in CMAP.parameters},
                         {0x0A, 0x0B, 0x0C, 0x14, 0xA7, 0xA9, 0xB0, 0xB2, 0xB4})
        self.assertEqual((CMAP.gain_get_sub, CMAP.gain_set_sub), (0x00, 0x01))     # High only

    def test_bad_map_is_refused(self) -> None:
        import json
        raw = json.loads(mapping.CHARGER_MAP_FILE.read_text(encoding="utf-8"))
        raw["parameters"][0]["gain"]["command"] = "0xFE"
        with self.assertRaises(mapping.MapError):
            mapping.parse(raw, REG)
        raw = json.loads(mapping.CHARGER_MAP_FILE.read_text(encoding="utf-8"))
        raw["gain"]["format"] = "float32"
        with self.assertRaises(mapping.MapError):
            mapping.parse(raw, REG)

    def test_factory_defaults(self) -> None:
        # as given by the validation engineer on 2026-11-23
        self.assertEqual({p.gain_code: p.default_gain for p in CMAP.parameters},
                         {0x04: 0x250B41B3, 0x06: 0x2518CB47, 0x08: 0x2514C9B2, 0x12: 0x0B7951EC, 0x9F: 0x0B8FF54F,
                          0xA1: 0x0B8BCE2F, 0xB6: 0x1B720086, 0xB8: 0x1B87A3D3, 0xBA: 0x1B7EEDF9})
        self.assertEqual({o.code: o.default_gain for o in CMAP.other_gains}, {0xA5: 0x249CA204, 0xA3: 0x00053000})
        self.assertEqual(set(CMAP.defaults(single_phase=True)), {"voltage_r", "current_r", "power_r"})
        self.assertEqual(len(CMAP.defaults(single_phase=False)), 9)

    def test_formats(self) -> None:
        self.assertEqual(CMAP.encode_gain(0x00400000), bytes((0x00, 0x40, 0x00, 0x00)))
        self.assertEqual(CMAP.decode_gain(bytes.fromhex("00400000")), 0x00400000)
        self.assertAlmostEqual(CMAP.decode_reading(bytes.fromhex("43666666")), 230.4, places=3)


class Calibrating(unittest.TestCase):
    def check_pass(self, rig: Rig, outcome) -> None:
        st = rig.engine.state
        self.assertEqual(st.result, "PASS", st.message)
        self.assertEqual(outcome.result, Result.OK)
        for ps in st.active():
            self.assertEqual(ps.status, Status.PASS, ps.param.id)
            self.assertLessEqual(ps.final.error_pct, st.settings.accuracy_pct, ps.param.id)
            self.assertEqual(rig.charger.gains[ps.param.id], ps.gain)          # what the charger holds
            self.assertEqual(ps.original_gain, ps.param.default_gain)          # the sim starts at the defaults

    def test_three_phase_all_nine(self) -> None:
        rig = Rig()
        outcome = rig.run()
        self.check_pass(rig, outcome)
        st = rig.engine.state
        self.assertEqual(len(st.active()), 9)
        self.assertFalse(st.single_phase)
        # voltages corrected before currents, currents before power
        order = [pid for pid, _g in rig.charger.writes]
        kinds = [CMAP.by_id(pid).kind for pid in order]
        self.assertEqual(kinds, sorted(kinds, key=lambda k: ("voltage", "current", "power").index(k)))

    def test_single_phase_only_r(self) -> None:
        rig = Rig(single_phase=True)
        outcome = rig.run()
        self.check_pass(rig, outcome)
        st = rig.engine.state
        self.assertEqual(sorted(ps.param.id for ps in st.active()), ["current_r", "power_r", "voltage_r"])
        for pid in ("voltage_y", "voltage_b", "current_y", "current_b", "power_y", "power_b"):
            self.assertEqual(st.params[pid].status, Status.NOT_APPLICABLE)
        self.assertEqual(st.params["power_r"].meter_param, "active_power_r")
        self.assertTrue(all(pid.endswith("_r") for pid, _g in rig.charger.writes))

    def test_single_phase_meter_total_power(self) -> None:
        values = {"voltage_r", "current_r", "active_power", "frequency"}          # e.g. a 1-phase meter
        rig = Rig(single_phase=True, supported=values)
        rig.run()
        self.assertEqual(rig.engine.state.params["power_r"].meter_param, "active_power")
        self.assertEqual(rig.engine.state.result, "PASS")

    def test_every_accuracy(self) -> None:
        for accuracy in (0.5, 1.0, 1.5, 2.0, 0.2):
            rig = Rig(settings=replace(FAST, accuracy_pct=accuracy))
            rig.run()
            st = rig.engine.state
            self.assertEqual(st.result, "PASS", (accuracy, st.message))
            self.assertTrue(all(ps.final.error_pct <= accuracy for ps in st.active()))

    def test_parameters_already_within_are_not_touched(self) -> None:
        errors = {"voltage_r": 0.002, "voltage_y": 0.03, "voltage_b": -0.001, "current_r": 0.0, "current_y": 0.0,
                  "current_b": 0.0, "power_r": 0.0, "power_y": 0.0, "power_b": 0.0}
        rig = Rig(errors=errors)
        rig.run()
        self.assertEqual({pid for pid, _g in rig.charger.writes}, {"voltage_y"})

    def test_voltage_only(self) -> None:
        rig = Rig(settings=replace(FAST, kinds=("voltage",)))
        rig.run()
        st = rig.engine.state
        self.assertEqual(st.result, "PASS")
        self.assertEqual(st.params["current_r"].status, Status.SKIPPED)
        self.assertTrue(all(CMAP.by_id(pid).kind == "voltage" for pid, _g in rig.charger.writes))

    def test_noisy_readings_still_converge(self) -> None:
        rig = Rig(settings=replace(FAST, samples=4, stability_pct=1.0), noise_pct=0.15)
        rig.run()
        self.assertEqual(rig.engine.state.result, "PASS", rig.engine.state.message)

    def test_verify_only_writes_nothing(self) -> None:
        rig = Rig()
        outcome = rig.run(verify_only=True)
        self.assertEqual(rig.charger.writes, [])
        self.assertEqual(rig.engine.state.result, "FAIL")
        self.assertIn("No gain was changed", rig.engine.state.message)
        self.assertEqual(outcome.result, Result.VERIFY_FAIL)

    def test_phase_override(self) -> None:
        rig = Rig(single_phase=False, settings=replace(FAST, phases="single"))
        rig.run()
        self.assertTrue(rig.engine.state.single_phase)
        self.assertTrue(any("as selected" in t for _d, _l, t in rig.engine.state.log))


class Failures(unittest.TestCase):
    def test_no_load_current_is_not_valid(self) -> None:
        rig = Rig(fault="no_load")
        rig.run()
        st = rig.engine.state
        self.assertEqual(st.result, "FAIL")
        self.assertEqual(st.params["current_r"].status, Status.NOT_VALID)
        self.assertIn("apply a load", st.params["current_r"].note)
        self.assertTrue(all(CMAP.by_id(pid).kind == "voltage" for pid, _g in rig.charger.writes))
        self.assertEqual(st.params["voltage_r"].status, Status.PASS)

    def test_unstable(self) -> None:
        rig = Rig(fault="unstable", settings=replace(FAST, stability_pct=0.5))
        rig.run()
        st = rig.engine.state
        self.assertEqual(st.result, "ERROR")
        self.assertIn("unstable", st.message)
        self.assertEqual(rig.charger.writes, [])

    def test_rejected_write_stops_everything(self) -> None:
        rig = Rig(fault="reject_write")
        rig.run()
        st = rig.engine.state
        self.assertEqual(st.result, "ERROR")
        self.assertIn("SET", st.message)
        self.assertEqual(sum(len(ps.history) for ps in st.params.values()), 0)

    def test_readback_mismatch(self) -> None:
        rig = Rig(fault="readback_mismatch")
        rig.run()
        st = rig.engine.state
        self.assertEqual(st.result, "ERROR")
        self.assertIn("read back", st.message)
        self.assertEqual(len(rig.charger.writes), 1)                 # stopped at the first bad read-back

    def test_link_drop(self) -> None:
        rig = Rig(fault="disconnect", disconnect_after=60)
        rig.run()
        st = rig.engine.state
        self.assertEqual(st.result, "ERROR")
        self.assertIn("failed", st.message)

    def test_meter_lost(self) -> None:
        calls = {"n": 0}
        rig = Rig()

        def reference():
            calls["n"] += 1
            return {} if calls["n"] > 6 else dict(rig.values)
        rig.engine.reference = reference
        rig.run()
        self.assertEqual(rig.engine.state.result, "ERROR")
        self.assertIn("energy meter gave no valid", rig.engine.state.message)

    def test_no_effect_does_not_loop_forever(self) -> None:
        rig = Rig(fault="no_effect", settings=replace(FAST, max_param_iterations=3, max_rounds=10))
        rig.run()
        st = rig.engine.state
        self.assertEqual(st.result, "FAIL")
        self.assertLessEqual(st.round, 10)
        self.assertTrue(all(ps.iterations <= 3 for ps in st.params.values()))
        self.assertTrue(any(ps.gave_up for ps in st.active()))

    def test_total_limit(self) -> None:
        rig = Rig(errors={**{p.id: 0.0 for p in CMAP.parameters}, "voltage_r": 0.40},
                  settings=replace(FAST, max_total_pct=20))
        rig.run()
        ps = rig.engine.state.params["voltage_r"]
        self.assertEqual(ps.status, Status.FAIL)
        self.assertIn("original", ps.note)
        self.assertEqual(rig.engine.state.result, "FAIL")

    def test_meter_without_a_needed_value(self) -> None:
        rig = Rig(supported={"voltage_r", "current_r", "active_power"})       # 1-phase meter on a 3-phase charger
        rig.run()
        st = rig.engine.state
        self.assertEqual(st.result, "ERROR")
        self.assertIn("doesn't provide a reference", st.message)
        self.assertEqual(rig.charger.writes, [])

    def test_stop(self) -> None:
        rig = Rig()
        rig.service.run("Calibration", rig.engine.job())
        rig.clock.run(until=5)
        self.assertEqual(rig.engine.state.status, "running")
        rig.service.cancel()
        rig.clock.run()
        st = rig.engine.state
        self.assertEqual(st.result, "STOPPED")
        self.assertEqual(rig.service.state, "idle")

    def test_pause_sends_nothing(self) -> None:
        rig = Rig()
        rig.service.run("Calibration", rig.engine.job())
        rig.clock.run(until=3)
        rig.engine.paused = True
        rig.clock.run(until=8)
        sent = rig.charger.frames
        rig.clock.run(until=60)
        self.assertLessEqual(rig.charger.frames - sent, 1)           # at most the frame in flight
        self.assertEqual(rig.engine.state.status, "paused")
        rig.engine.paused = False
        rig.clock.run()
        self.assertEqual(rig.engine.state.result, "PASS")

    def test_factory_defaults_job(self) -> None:
        for single in (False, True):
            rig = Rig(single_phase=single)
            for pid in rig.charger.gains:
                rig.charger.gains[pid] = round(rig.charger.gains[pid] * 1.05)          # a calibrated charger
            changed = dict(rig.charger.gains)
            rig.service.run("Defaults", rig.engine.defaults_job())
            rig.clock.run()
            st = rig.engine.state
            self.assertEqual(st.result, "RESTORED", st.message)
            written = {pid for pid, _g in rig.charger.writes}
            expected = {"voltage_r", "current_r", "power_r"} if single else {p.id for p in CMAP.parameters}
            self.assertEqual(written, expected)
            for pid in expected:
                self.assertEqual(rig.charger.gains[pid], CMAP.by_id(pid).default_gain)
                self.assertEqual(st.params[pid].original_gain, changed[pid])          # saved for Restore

    def test_other_gains_are_read_not_written(self) -> None:
        rig = Rig()
        rig.charger.other[0xA3] = 0x00053100
        rig.run()
        st = rig.engine.state
        self.assertEqual(st.other_gains["ne_voltage"]["read"], 0x249CA204)
        self.assertEqual(st.other_gains["ext_ct"]["read"], 0x00053100)
        self.assertTrue(any("Ext CT" in t and "from the factory default" in t for _d, lvl, t in st.log if lvl == "WARNING"))
        self.assertFalse(any(pid in ("ne_voltage", "ext_ct") for pid, _g in rig.charger.writes))

    def test_original_far_from_default_is_flagged(self) -> None:
        rig = Rig(settings=replace(FAST, max_default_pct=5))
        rig.charger.gains["voltage_r"] = round(rig.charger.gains["voltage_r"] * 1.2)
        rig.run()
        log = [t for _d, lvl, t in rig.engine.state.log if lvl == "WARNING"]
        self.assertTrue(any("Voltage R" in t and "factory default" in t for t in log))

    def test_restore_original_gains(self) -> None:
        rig = Rig()
        rig.run()
        originals = {ps.param.id: ps.original_gain for ps in rig.engine.state.active()}
        restorer = Rig()
        restorer.charger.gains = dict(rig.charger.gains)
        restorer.service.run("Restore", restorer.engine.restore_job(originals))
        restorer.clock.run()
        self.assertEqual(restorer.engine.state.result, "RESTORED")
        self.assertTrue(all(restorer.charger.gains[pid] == g for pid, g in originals.items()))


if __name__ == "__main__":
    unittest.main()
