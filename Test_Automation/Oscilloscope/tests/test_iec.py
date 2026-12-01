"""IEC 61851 limits, current advertisement regions, state detection and the quality gate."""
from __future__ import annotations

import copy
import json
import unittest

import helpers  # noqa: F401

from oscilloscope import paths
from oscilloscope.drivers.simulated_driver import SimulatedOscilloscopeDriver
from oscilloscope.iec61851 import LimitsError, advertised_current, analyse, detect_state, load_limits, parse_limits

LIMITS = load_limits()


def capture(**signal) -> object:  # type: ignore[no-untyped-def]
    drv = SimulatedOscilloscopeDriver(seed=5, record_length=100_000)
    drv.connect("SIM", 1000)
    drv.identify()
    drv.configure_timebase(1e-3, 0.0)
    if signal:
        drv.set_signal("CH1", **signal)
    return drv.acquire_waveform("CH1")


class Limits(unittest.TestCase):
    def test_every_limit_has_provenance_and_none_is_verified(self) -> None:
        for key, lim in LIMITS.limits.items():
            with self.subTest(key=key):
                self.assertTrue(lim.clause)
                self.assertFalse(lim.verified, "nothing may be marked verified without checking the standard")
                if lim.type == "normative":
                    self.assertIn("TBV", lim.clause)

    def test_missing_provenance_is_rejected(self) -> None:
        raw = json.loads(paths.TEST_LIMITS_FILE.read_text(encoding="utf-8"))
        for field in ("clause", "verified", "type"):
            bad = copy.deepcopy(raw)
            del bad["limits"]["cp_pwm_frequency"][field]
            with self.subTest(field=field), self.assertRaises(LimitsError):
                parse_limits(bad)
        bad = copy.deepcopy(raw)
        bad["limits"]["cp_pwm_frequency"]["verified"] = "yes"
        with self.assertRaises(LimitsError):
            parse_limits(bad)


class CurrentAdvertisement(unittest.TestCase):
    def test_region_table(self) -> None:
        # expected values computed by hand from the spec's region table (§3)
        cases = [(2.0, None, "not_allowed"), (5.0, None, "digital"), (7.5, None, "not_allowed"), (8.0, 6.0, "fixed"),
                 (9.9, 6.0, "fixed"), (10.0, 6.0, "linear"), (16.0, 9.6, "linear"), (25.0, 15.0, "linear"),
                 (50.0, 30.0, "linear"), (85.0, 51.0, "linear"), (90.0, 65.0, "linear"), (96.0, 80.0, "linear"),
                 (96.5, 80.0, "fixed"), (98.0, None, "not_allowed")]
        for duty, current, kind in cases:
            with self.subTest(duty=duty):
                adv = advertised_current(duty, LIMITS)
                self.assertEqual(adv.kind, kind)
                if current is None:
                    self.assertIsNone(adv.current_a)
                else:
                    self.assertAlmostEqual(adv.current_a, current, places=6)
                self.assertFalse(adv.verified)

    def test_tolerance(self) -> None:
        self.assertEqual(LIMITS.tolerance_for(16.0), 0.5)
        self.assertEqual(LIMITS.tolerance_for(63.0), 1.5)


class States(unittest.TestCase):
    def test_each_state_from_the_simulator(self) -> None:
        for state in "ABCDEF":
            with self.subTest(state=state):
                wf = capture(cp_state=state, pwm=state != "A")
                result = detect_state(analyse(wf, LIMITS), LIMITS)
                self.assertEqual(result.state, state, result.reason)
                self.assertGreater(result.confidence, 0.5)

    def test_between_windows_is_indeterminate(self) -> None:
        wf = capture(v_high=7.5)
        result = detect_state(analyse(wf, LIMITS), LIMITS)
        self.assertEqual(result.state, "INDETERMINATE")
        self.assertIn(result.nearest, ("B", "C"))

    def test_bad_signal_is_unknown_never_a_state(self) -> None:
        for bad in (dict(noise_v=0.6), dict(frequency_hz=1000.0, duty_pct=25.0, noise_v=0.0)):
            with self.subTest(bad=bad):
                drv = SimulatedOscilloscopeDriver(seed=5, record_length=100_000)
                drv.connect("SIM", 1000)
                drv.identify()
                if "noise_v" in bad and bad["noise_v"] > 0.5:
                    drv.configure_timebase(1e-3, 0.0)
                else:
                    drv.configure_timebase(200e-6, 0.0)          # only 2 periods on screen
                drv.set_signal("CH1", **bad)
                a = analyse(drv.acquire_waveform("CH1"), LIMITS)
                self.assertFalse(a.quality.ok)
                self.assertEqual(detect_state(a, LIMITS).state, "UNKNOWN")

    def test_clipping_fails_the_gate(self) -> None:
        drv = SimulatedOscilloscopeDriver(seed=5, record_length=100_000)
        drv.connect("SIM", 1000)
        drv.identify()
        drv.configure_timebase(1e-3, 0.0)
        drv.configure_channel("CH1", True, 1.0, 0.0, "DC", 10.0)
        a = analyse(drv.acquire_waveform("CH1"), LIMITS)
        self.assertFalse(a.quality.ok)
        self.assertTrue(any("clipping" in r for r in a.quality.reasons))

    def test_measured_values_on_the_simulator(self) -> None:
        a = analyse(capture(duty_pct=16.0), LIMITS)
        self.assertTrue(a.quality.ok, a.quality.reasons)
        self.assertAlmostEqual(a.pwm.frequency, 1000.0, delta=0.5)
        self.assertAlmostEqual(a.pwm.duty_pct, 16.0, delta=0.1)
        self.assertAlmostEqual(a.v_high, 9.0, delta=0.21)
        self.assertAlmostEqual(a.v_low, -12.0, delta=0.21)
        self.assertTrue(a.rise.valid, a.rise.reason)
        self.assertAlmostEqual(a.rise.mean, 0.8e-6, delta=0.15e-6)

    def test_interruption_detected(self) -> None:
        import numpy as np
        wf = capture(noise_v=0.0)
        v = wf.samples.copy()
        t = wf.times()
        v[(t > 0.0) & (t < 0.004)] = -12.0                            # 4 ms with no PWM
        wf.samples = v
        a = analyse(wf, LIMITS)
        self.assertEqual(len(a.interruptions), 1)
        self.assertGreater(a.interruptions[0].duration, 0.003)
        self.assertTrue(np.isfinite(a.interruptions[0].start))


if __name__ == "__main__":
    unittest.main()
