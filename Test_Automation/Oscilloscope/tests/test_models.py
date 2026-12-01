"""Model invariants, especially the rules that protect verdicts (CLAUDE.md rules 5 and 6)."""
from __future__ import annotations

import math
import unittest
from datetime import datetime, timedelta, timezone

import numpy as np

from helpers import make_info, make_waveform

from oscilloscope.models import (
    Capabilities,
    ChannelSettings,
    InstrumentInfo,
    MeasurementResult,
    MeasurementSource,
    MeasurementStatus,
    OverallStatus,
    TestResult,
    TestStatus,
    TimebaseSettings,
    TriggerSettings,
    Waveform,
    new_session_id,
    overall_status,
    parse_idn,
)
from oscilloscope.models.session import ALLOWED_TRANSITIONS, SESSION_ID_RE, SessionEvent, SessionStatus, EventCategory, \
    EventLevel, iso

T0 = datetime(2026, 11, 26, 9, 0, tzinfo=timezone.utc)


def result(status: TestStatus, measured: float | None = 1000.0, waveform_id: str | None = "w1",
           message: str = "") -> TestResult:
    return TestResult(test_id="CP-003", name="CP frequency", status=status, origin="HARDWARE", started_at=T0,
                      ended_at=T0 + timedelta(seconds=1), measured=measured, waveform_id=waveform_id, message=message)


class Instrument(unittest.TestCase):
    def test_parse_idn(self) -> None:
        self.assertEqual(parse_idn("RIGOL TECHNOLOGIES,DS1104Z,DS1ZA000,00.04.04.SP3\n"),
                         ("RIGOL TECHNOLOGIES", "DS1104Z", "DS1ZA000", "00.04.04.SP3"))
        self.assertEqual(parse_idn("ACME,X"), ("ACME", "X", "", ""))
        self.assertEqual(parse_idn("A,B,C,FW,1.2"), ("A", "B", "C", "FW,1.2"))

    def test_simulated_exactly_when_sim_interface(self) -> None:
        self.assertTrue(make_info(simulated=True).simulated)
        self.assertIn("SIMULATED", make_info(simulated=True).label)
        with self.assertRaises(ValueError):
            InstrumentInfo("A", "B", "C", "D", "SIM", "SIM", 4, simulated=False)
        with self.assertRaises(ValueError):
            InstrumentInfo("A", "B", "C", "D", "LAN", "TCPIP0::1.2.3.4::INSTR", 4, simulated=True)
        with self.assertRaises(ValueError):
            InstrumentInfo("A", "B", "C", "D", "USB", "x", 0)

    def test_capabilities_reason_and_roundtrip(self) -> None:
        caps = Capabilities(live_waveform=True, supported_measurements=frozenset({"FREQ"}),
                            notes={"screenshot": "no command on this model"})
        self.assertTrue(caps.supports("live_waveform"))
        self.assertEqual(caps.reason("screenshot"), "no command on this model")
        self.assertEqual(caps.reason("autoscale"), "Not supported by this instrument")
        self.assertEqual(Capabilities.from_dict(caps.to_dict()), caps)
        with self.assertRaises(KeyError):
            caps.supports("teleport")

    def test_info_roundtrip(self) -> None:
        info = make_info()
        self.assertEqual(InstrumentInfo.from_dict(info.to_dict()), info)
        self.assertEqual(info.channel_names, ("CH1", "CH2", "CH3", "CH4"))


class Settings(unittest.TestCase):
    def test_validation(self) -> None:
        for bad in (dict(volts_per_div=0), dict(probe_atten=-1), dict(coupling="XX"), dict(offset=math.nan),
                    dict(impedance_ohm=75.0)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ChannelSettings("CH1", **bad)
        with self.assertRaises(ValueError):
            TimebaseSettings(sec_per_div=0)
        with self.assertRaises(ValueError):
            TriggerSettings(slope="UP")  # type: ignore[arg-type]


class WaveformModel(unittest.TestCase):
    def test_times_and_properties(self) -> None:
        w = make_waveform(n=10)
        self.assertEqual(w.n, 10)
        self.assertAlmostEqual(w.sample_rate, 1e6)
        np.testing.assert_allclose(w.times(), w.t0 + 1e-6 * np.arange(10))

    def test_origin_must_match_instrument(self) -> None:
        w = make_waveform()
        with self.assertRaises(ValueError):   # hardware instrument can't produce SIMULATED data
            Waveform(w.channel, w.t0, w.dt, w.samples, w.instrument, w.settings, "SIMULATED", w.acquired_at)
        sim = make_waveform(simulated=True)
        self.assertTrue(sim.simulated)
        with self.assertRaises(ValueError):
            Waveform(sim.channel, sim.t0, sim.dt, sim.samples, sim.instrument, sim.settings, "HARDWARE",
                     sim.acquired_at)

    def test_rejects_bad_data(self) -> None:
        w = make_waveform()
        for kwargs in (dict(dt=0.0), dict(dt=math.inf), dict(samples=np.array([])),
                       dict(samples=np.zeros((2, 2))), dict(acquired_at=datetime(2026, 1, 1)),
                       dict(raw=np.zeros(3))):
            values = dict(channel=w.channel, t0=w.t0, dt=w.dt, samples=w.samples, instrument=w.instrument,
                          settings=w.settings, origin=w.origin, acquired_at=w.acquired_at)
            values.update(kwargs)
            with self.subTest(kwargs=list(kwargs)), self.assertRaises(ValueError):
                Waveform(**values)


class Verdicts(unittest.TestCase):
    def test_pass_needs_finite_value_and_waveform(self) -> None:
        self.assertEqual(result(TestStatus.PASS).status, TestStatus.PASS)
        for measured, wid in ((None, "w1"), (math.nan, "w1"), (math.inf, "w1"), (1000.0, None)):
            with self.subTest(measured=measured, wid=wid), self.assertRaises(ValueError):
                result(TestStatus.PASS, measured=measured, waveform_id=wid)
            with self.subTest(fail=True), self.assertRaises(ValueError):
                result(TestStatus.FAIL, measured=measured, waveform_id=wid)

    def test_not_tested_and_error_need_a_reason(self) -> None:
        self.assertEqual(result(TestStatus.NOT_TESTED, measured=None, message="sample rate too low").status,
                         TestStatus.NOT_TESTED)
        with self.assertRaises(ValueError):
            result(TestStatus.ERROR, measured=None)

    def test_overall_status(self) -> None:
        ok, bad = result(TestStatus.PASS), result(TestStatus.FAIL)
        nt = result(TestStatus.NOT_TESTED, None, message="no PWM")
        self.assertEqual(overall_status([ok, ok]), OverallStatus.PASS)
        self.assertEqual(overall_status([ok, nt]), OverallStatus.INCOMPLETE)
        self.assertEqual(overall_status([ok, nt, bad]), OverallStatus.FAIL)
        self.assertEqual(overall_status([]), OverallStatus.INCOMPLETE)

    def test_measurement_rules(self) -> None:
        with self.assertRaises(ValueError):
            MeasurementResult("FREQ", None, "Hz", "CH1", MeasurementSource.SOFTWARE, MeasurementStatus.VALID)
        with self.assertRaises(ValueError):
            MeasurementResult("FREQ", math.nan, "Hz", "CH1", MeasurementSource.SOFTWARE, MeasurementStatus.VALID)
        bad = MeasurementResult.invalid("FREQ", "Hz", "CH1", "fewer than 2 periods")
        self.assertFalse(bad.is_valid)
        with self.assertRaises(ValueError):
            MeasurementResult("FREQ", None, "Hz", "CH1", MeasurementSource.SOFTWARE, MeasurementStatus.ERROR)


class Sessions(unittest.TestCase):
    def test_session_id(self) -> None:
        sid = new_session_id(datetime(2026, 11, 26, 14, 5, 9, tzinfo=timezone.utc))
        self.assertRegex(sid, SESSION_ID_RE)
        self.assertTrue(sid.startswith("OSC-20261126-140509-"))

    def test_transitions(self) -> None:
        self.assertIn(SessionStatus.PAUSED, ALLOWED_TRANSITIONS[SessionStatus.RUNNING])
        self.assertIn(SessionStatus.RUNNING, ALLOWED_TRANSITIONS[SessionStatus.PAUSED])
        for final in (SessionStatus.COMPLETED, SessionStatus.STOPPED, SessionStatus.ABORTED, SessionStatus.RECOVERED):
            self.assertEqual(ALLOWED_TRANSITIONS[final], frozenset())
            self.assertTrue(final.is_final)

    def test_event_timestamps_carry_timezone(self) -> None:
        self.assertTrue(iso(T0).endswith("+00:00"))
        self.assertIn(".000", iso(T0))
        with self.assertRaises(ValueError):
            SessionEvent(EventLevel.INFO, EventCategory.CAPTURE, "x", timestamp=datetime(2026, 1, 1))


if __name__ == "__main__":
    unittest.main()
