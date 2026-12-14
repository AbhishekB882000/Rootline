"""Measurement algorithms against independently generated vectors (MEASUREMENT_ALGORITHMS.md §8).

Expected values are the generator parameters themselves (frequency, duty, levels, ramp length) or
closed-form results (e.g. the 10–90 % time of a linear ramp of length T is 0.8·T); they are never
taken from the code under test. The generator here is separate from the simulator's.
"""
from __future__ import annotations

import math
import unittest

import numpy as np

import helpers  # noqa: F401

from oscilloscope.measurements import MeasurementConfig, levels, pwm, software_measurements, transition_times
from oscilloscope.measurements.core import fft_frequency
from oscilloscope.models.waveform import Waveform


def trapezoid_pwm(freq: float, duty_pct: float, hi: float, lo: float, ramp: float, *, periods: float = 10.3,
                  dt: float = 1e-7, phase: float = 0.123, noise: float = 0.0, seed: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """Reference PWM: linear ramps of length ``ramp`` (both edges), high time measured at mid level =
    duty·T. Written independently of the simulator."""
    T = 1.0 / freq
    t = np.arange(int(periods * T / dt)) * dt
    t_on = duty_pct / 100 * T
    # time within the period, in [-ramp/2, T - ramp/2): rising edge centred on 0, falling edge on t_on
    x = np.mod(t + phase * T + ramp / 2, T) - ramp / 2
    frac = np.clip((x + ramp / 2) / ramp, 0, 1) - np.clip((x - t_on + ramp / 2) / ramp, 0, 1)
    v = lo + (hi - lo) * frac
    if noise:
        v = v + np.random.default_rng(seed).normal(0, noise, v.size)
    return t, v


class Levels(unittest.TestCase):
    def test_histogram_levels_ignore_overshoot(self) -> None:
        t, v = trapezoid_pwm(1000, 25, 9.0, -12.0, 1e-6)
        v = v.copy()
        v[::997] += 3.0                     # sparse overshoot spikes
        lv = levels(v)
        self.assertTrue(lv.bimodal)
        self.assertAlmostEqual(lv.top, 9.0, delta=0.05)
        self.assertAlmostEqual(lv.base, -12.0, delta=0.05)

    def test_flat_line_is_not_bimodal(self) -> None:
        lv = levels(np.full(1000, -12.0))
        self.assertFalse(lv.bimodal)


class Pwm(unittest.TestCase):
    def test_frequency_and_duty_grid(self) -> None:
        for freq in (980.0, 1000.0, 1020.0):
            for duty in (5.0, 10.0, 16.0, 25.0, 50.0, 85.0, 90.0, 96.0):
                with self.subTest(freq=freq, duty=duty):
                    t, v = trapezoid_pwm(freq, duty, 6.0, -12.0, 1e-6)
                    p = pwm(t, v)
                    self.assertTrue(p.valid, p.reason)
                    self.assertAlmostEqual(p.frequency, freq, delta=freq * 1e-4)
                    self.assertAlmostEqual(p.duty_pct, duty, delta=0.02)
                    self.assertAlmostEqual(p.pos_width, duty / 100 / freq, delta=2e-7)

    def test_levels_for_every_cp_state(self) -> None:
        for hi in (12.0, 9.0, 6.0, 3.0):
            with self.subTest(hi=hi):
                t, v = trapezoid_pwm(1000, 25, hi, -12.0, 1e-6)
                lv = levels(v)
                self.assertAlmostEqual(lv.top, hi, delta=0.05)

    def test_noise_tolerance_bands(self) -> None:
        # band per noise level: duty ±0.1 % at σ=0.05 V, ±0.3 % at 0.2 V, ±0.8 % at 0.5 V (hysteresis keeps edges)
        for sigma, tol in ((0.05, 0.1), (0.2, 0.3), (0.5, 0.8)):
            with self.subTest(sigma=sigma):
                t, v = trapezoid_pwm(1000, 25, 9.0, -12.0, 1e-6, noise=sigma, seed=3)
                p = pwm(t, v)
                self.assertTrue(p.valid, p.reason)
                self.assertAlmostEqual(p.duty_pct, 25.0, delta=tol)
                self.assertAlmostEqual(p.frequency, 1000.0, delta=1.0)

    def test_fft_cross_check(self) -> None:
        t, v = trapezoid_pwm(1000, 50, 12.0, -12.0, 1e-6)
        self.assertAlmostEqual(fft_frequency(t, v), 1000.0, delta=5.0)

    def test_invalid_inputs(self) -> None:
        t = np.arange(10000) * 1e-7
        cases = {"flat": np.full_like(t, -12.0), "dc state F": np.full_like(t, -12.0) + 0.01}
        for name, v in cases.items():
            with self.subTest(name=name):
                self.assertFalse(pwm(t, v).valid)
        t2, v2 = trapezoid_pwm(1000, 25, 9, -12, 1e-6, periods=1.5)
        p = pwm(t2, v2)
        self.assertFalse(p.valid)
        self.assertIn("complete period", p.reason)


class EdgeTimes(unittest.TestCase):
    def test_rise_time_of_linear_ramps(self) -> None:
        for ramp in (1e-6, 2e-6, 5e-6):
            with self.subTest(ramp=ramp):
                t, v = trapezoid_pwm(1000, 25, 9.0, -12.0, ramp, dt=2e-8)
                for rising in (True, False):
                    e = transition_times(t, v, rising)
                    self.assertTrue(e.valid, e.reason)
                    self.assertAlmostEqual(e.mean, 0.8 * ramp, delta=0.8 * ramp * 0.02)

    def test_too_few_samples_on_the_edge_is_invalid(self) -> None:
        t, v = trapezoid_pwm(1000, 25, 9.0, -12.0, 1e-6, dt=5e-7)     # 2 samples on a 1 µs edge
        e = transition_times(t, v, True)
        self.assertFalse(e.valid)
        self.assertIn("sample rate too low", e.reason)


class Panel(unittest.TestCase):
    def test_software_measurements_and_invalid_reasons(self) -> None:
        from helpers import make_waveform
        wf = make_waveform(n=20_000)
        results = {m.name: m for m in software_measurements(wf)}
        self.assertAlmostEqual(results["VPP"].value, 24.0)
        self.assertTrue(results["FREQ"].is_valid)
        self.assertAlmostEqual(results["FREQ"].value, 1000.0, delta=1.0)
        self.assertAlmostEqual(results["DUTY"].value, 50.0, delta=0.5)
        self.assertFalse(results["RISE"].is_valid)          # ideal square: 1 sample per edge
        self.assertIn("sample rate", results["RISE"].message)

    def test_nan_record(self) -> None:
        from helpers import make_waveform
        wf = make_waveform()
        wf.samples[5] = math.nan
        self.assertTrue(all(not m.is_valid for m in software_measurements(wf)))

    def test_config_validation(self) -> None:
        with self.assertRaises(ValueError):
            MeasurementConfig(low_pct=60, mid_pct=50)


class FlatLine(unittest.TestCase):
    """CH1 of the real DSOX1204A, 2026-12-03: 5.8 V DC, the last digit flickering between ADC codes 219 and 222."""

    def record(self, codes: np.ndarray) -> "Waveform":
        import dataclasses

        from helpers import make_waveform

        step = 0.201005
        return dataclasses.replace(make_waveform(n=codes.size), raw=codes, samples=(codes - 128.0) * step - 12.85, dt=3.2e-8)

    def test_flicker_is_not_a_frequency(self) -> None:
        from oscilloscope.measurements.panel import software_measurements

        wf = self.record(np.random.default_rng(1).choice([219, 220, 221, 222], size=20_000, p=[0.02, 0.48, 0.48, 0.02]).astype(np.uint8))
        self.assertAlmostEqual(wf.resolution, 0.201005, places=6)
        got = {m.name: m for m in software_measurements(wf)}
        for name in ("FREQ", "PERIOD", "DUTY", "PWIDTH", "NWIDTH", "RISE", "FALL", "AMPL"):
            self.assertEqual(got[name].status.name, "INVALID", name)
        self.assertEqual(got["VAVG"].status.name, "VALID")
        self.assertAlmostEqual(got["VAVG"].value, 5.75, delta=0.05)

    def test_a_small_real_square_wave_is_still_measured(self) -> None:
        from oscilloscope.measurements.panel import software_measurements

        t = np.arange(20_000) * 3.2e-8
        wf = self.record(np.where((t * 10_000) % 1 < 0.25, 215, 200).astype(np.uint8))       # 15 steps
        got = {m.name: m for m in software_measurements(wf)}
        self.assertAlmostEqual(got["FREQ"].value, 10_000, delta=20)
        self.assertAlmostEqual(got["DUTY"].value, 25, delta=0.2)


if __name__ == "__main__":
    unittest.main()
