"""The simulated oscilloscope: signals, ADC, trigger, fault injection, SIMULATED labelling."""
from __future__ import annotations

import unittest

import numpy as np

import helpers  # noqa: F401  (puts the tool folder on sys.path)

from oscilloscope.acquisition import AcquisitionWorker, FrameQueue
from oscilloscope.communication import ConnectionManager, ConnectionState, ReconnectPolicy
from oscilloscope.drivers.errors import AcquisitionError, CommunicationError, InstrumentTimeout, UnsupportedFeature
from oscilloscope.drivers.simulated_driver import CP_LEVELS, SimSignal, SimulatedOscilloscopeDriver, nice_125


def sim(**kwargs) -> SimulatedOscilloscopeDriver:  # type: ignore[no-untyped-def]
    drv = SimulatedOscilloscopeDriver(seed=1, **kwargs)
    drv.connect("SIM", 1000)
    drv.identify()
    return drv


def plateau(v: np.ndarray, upper: bool) -> float:
    half = v[v > (v.max() + v.min()) / 2] if upper else v[v < (v.max() + v.min()) / 2]
    return float(np.median(half))


class Basics(unittest.TestCase):
    def test_identity_and_labels(self) -> None:
        drv = sim()
        info = drv.identify()
        self.assertTrue(info.simulated)
        self.assertEqual(info.interface, "SIM")
        caps = drv.detect_capabilities()
        self.assertTrue(all(caps.supports(f) for f in caps.FEATURES))
        self.assertIn("SIMULATED", caps.notes["_simulated"])
        w = drv.acquire_waveform("CH1")
        self.assertEqual(w.origin, "SIMULATED")
        self.assertTrue(w.simulated)
        self.assertTrue(w.preamble["simulated"])
        self.assertEqual(w.raw.dtype, np.uint8)

    def test_only_answers_on_sim(self) -> None:
        with self.assertRaises(CommunicationError):
            SimulatedOscilloscopeDriver().connect("USB0::0x1::0x2::X::INSTR", 1000)

    def test_nice_125(self) -> None:
        self.assertEqual([nice_125(x) for x in (0.7, 1.0, 1.3, 3.0, 7e-4)], [1.0, 1.0, 2.0, 5.0, 1e-3])


class Signals(unittest.TestCase):
    def test_cp_state_b_levels_and_duty(self) -> None:
        drv = sim()
        w = drv.acquire_waveform("CH1")             # 5 V/div → 0.2 V per code
        self.assertAlmostEqual(plateau(w.samples, True), 9.0, delta=0.21)
        self.assertAlmostEqual(plateau(w.samples, False), -12.0, delta=0.21)
        duty = np.mean(w.samples > -1.5) * 100      # mid level of 9/-12
        self.assertAlmostEqual(duty, 25.0, delta=1.0)
        self.assertEqual(w.n, 10_000)
        self.assertAlmostEqual(w.dt, 10 * 1e-3 / 10_000)          # default 1 ms/div, 10 divisions

    def test_every_cp_state(self) -> None:
        for state, level in CP_LEVELS.items():
            with self.subTest(state=state):
                drv = sim()
                drv.set_signal("CH1", cp_state=state, noise_v=0.0)
                drv.configure_trigger("CH1", -1.5, "RISE", "AUTO")
                v = drv.acquire_waveform("CH1").samples
                self.assertAlmostEqual(float(v.max()), level, delta=0.2)
                if state in ("E", "F"):
                    self.assertLess(float(np.ptp(v)), 0.21, "no PWM in E/F")

    def test_trigger_aligns_the_edge_at_t0(self) -> None:
        drv = sim()
        drv.set_signal("CH1", noise_v=0.0)
        drv.configure_trigger("CH1", -1.5, "RISE", "NORMAL")
        self.assertTrue(drv.single(1.0))
        w = drv.acquire_waveform("CH1")
        i0 = int(round(-w.t0 / w.dt))
        self.assertLess(w.samples[i0 - 2], -1.5)
        self.assertGreater(w.samples[i0 + 2], -1.5)
        self.assertTrue(w.preamble["triggered"])

    def test_normal_mode_without_edges_does_not_trigger(self) -> None:
        drv = sim()
        drv.set_signal("CH1", cp_state="F")
        drv.configure_trigger("CH1", 0.0, "RISE", "NORMAL")
        self.assertFalse(drv.single(0.5))
        drv.configure_trigger("CH1", 0.0, "RISE", "AUTO")
        self.assertTrue(drv.single(0.5))
        self.assertFalse(drv.acquire_waveform("CH1").preamble["triggered"])

    def test_adc_clips_like_a_real_scope(self) -> None:
        drv = sim()
        drv.configure_channel("CH1", True, 1.0, 0.0, "DC", 10.0)     # ±5 div of 1 V can't show ±12 V
        w = drv.acquire_waveform("CH1")
        self.assertEqual(int(w.raw.max()), 255)
        self.assertEqual(int(w.raw.min()), 0)
        self.assertLess(w.samples.max(), 5.2)

    def test_disabled_channel(self) -> None:
        with self.assertRaises(AcquisitionError):
            sim().acquire_waveform("CH3")
        with self.assertRaises(UnsupportedFeature):
            sim().acquire_waveform("CH5")

    def test_signal_validation(self) -> None:
        for bad in (dict(cp_state="X"), dict(duty_pct=0), dict(kind="laser"), dict(frequency_hz=0)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                SimSignal(**bad)  # type: ignore[arg-type]

    def test_instrument_measurements_are_labelled(self) -> None:
        drv = sim()
        freq = drv.read_measurement("CH1", "FREQ")
        self.assertEqual((freq.value, freq.source.value, freq.message), (1000.0, "INSTRUMENT", "SIMULATED"))
        drv.set_signal("CH1", cp_state="F")
        self.assertFalse(drv.read_measurement("CH1", "FREQ").is_valid)

    def test_autoscale_and_settings(self) -> None:
        drv = sim()
        drv.configure_channel("CH1", True, 0.5, 0.0, "DC", 10.0)
        drv.autoscale()
        self.assertGreaterEqual(drv.channels["CH1"].volts_per_div * 10, 21.0)    # ±12 V fits on screen
        self.assertEqual(drv.get_settings()["simulated"], True)

    def test_screenshot_png(self) -> None:
        png = sim().screenshot()
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertIn(b"SIMULATED", png)


class Faults(unittest.TestCase):
    def test_injected_error_once(self) -> None:
        drv = sim()
        drv.inject_error("acquire_waveform", InstrumentTimeout("VI_ERROR_TMO (injected)"))
        with self.assertRaises(InstrumentTimeout):
            drv.acquire_waveform("CH1")
        drv.acquire_waveform("CH1")

    def test_unplug_and_error_queue(self) -> None:
        drv = sim()
        drv.queue_instrument_error('-221,"Settings conflict"')
        self.assertEqual(drv.read_errors(), ['-221,"Settings conflict"'])
        drv.unplug()
        with self.assertRaises(CommunicationError):
            drv.ping()
        drv.replug()
        drv.ping()

    def test_connection_manager_recovers_after_replug(self) -> None:
        drv = SimulatedOscilloscopeDriver(seed=2)
        events: list[str] = []

        def sleep(_s: float) -> None:
            if len(events) > 4:
                drv.replug()          # the cable goes back in during the second retry

        manager = ConnectionManager(lambda: drv, ReconnectPolicy(backoff_s=(0.0, 0.0, 0.0)),
                                    on_event=lambda l, c, m, d: events.append(m), sleep=sleep)
        info = manager.connect("SIM")
        self.assertTrue(info.simulated and info.capabilities.live_waveform)
        drv.unplug()
        self.assertTrue(manager.heartbeat())
        self.assertEqual(manager.state, ConnectionState.CONNECTED)

    def test_worker_streams_simulated_frames(self) -> None:
        drv = sim()
        frames, errors = FrameQueue(), []
        from oscilloscope.communication import CommunicationManager
        worker = AcquisitionWorker(CommunicationManager(drv), ["CH1", "CH2"], frames, on_error=errors.append,
                                   trigger_timeout_s=0.2)
        worker.start()
        try:
            frame = frames.get(timeout=5)
        finally:
            worker.stop()
        self.assertIsNotNone(frame)
        assert frame is not None
        self.assertTrue(frame.simulated)
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
