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

    @staticmethod
    def slow_edges(noise: float = 0.0, hum: float = 0.0):  # type: ignore[no-untyped-def]
        """The shape of a real charger's CP on a DSOX1204A (2026-12-03): 11 / 18 us edges, then a creep of
        about 0.8 V with a 60 us time constant. 8.7 V, -12.3 V, 1006 Hz, 26.7 %, 0.2 V per ADC step."""
        import numpy as np
        wf = capture(noise_v=0.0, v_high=8.7, v_low=-12.3, frequency_hz=1006.0, duty_pct=26.7)
        t = wf.times()
        x = np.mod(t, 1 / 1006.0)
        high = 0.267 / 1006.0
        settle = lambda s: 1 - 0.96 * np.exp(-s / 5e-6) - 0.04 * np.exp(-s / 60e-6)   # noqa: E731
        v = np.where(x < high, -12.3 + 21.0 * settle(x), 8.7 - 21.0 * settle(np.maximum(x - high, 0)))
        v = v + np.random.default_rng(1).normal(0, noise, v.size) + hum * np.sin(2 * np.pi * 150 * t)
        wf.samples = np.round(v / 0.2) * 0.2
        return analyse(wf, LIMITS)

    def test_slow_edges_are_not_noise(self) -> None:
        a = self.slow_edges(noise=0.05)
        self.assertTrue(a.quality.ok, a.quality.reasons)
        self.assertEqual(detect_state(a, LIMITS).state, "B")
        self.assertGreater(a.rise.mean, LIMITS.limits["cp_rise_time"].max)       # still judged by the edge tests

    def test_real_noise_and_hum_on_slow_edges_still_fail(self) -> None:
        for bad in (dict(noise=0.3), dict(hum=0.5)):
            with self.subTest(bad=bad):
                a = self.slow_edges(**bad)
                self.assertTrue(any("noise" in r for r in a.quality.reasons), a.noise_v)
                self.assertEqual(detect_state(a, LIMITS).state, "UNKNOWN")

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
