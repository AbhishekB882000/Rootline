"""End-to-end: the full CP test catalogue on the simulator → session → PDF/CSV reports; failure paths;
session recovery after a killed process."""
from __future__ import annotations

import csv
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

import helpers  # noqa: F401

from oscilloscope.communication import CommunicationManager
from oscilloscope.drivers.errors import CommunicationError
from oscilloscope.drivers.simulated_driver import SimulatedOscilloscopeDriver
from oscilloscope.iec61851 import load_limits
from oscilloscope.models.session import SessionStatus
from oscilloscope.models.test_result import TestStatus
from oscilloscope.reports import compare_sessions, generate_reports
from oscilloscope.session_logger.session_manager import SessionManager
from oscilloscope.session_logger.store import SessionStore
from oscilloscope.test_cases import TestContext, create, library
from oscilloscope.test_cases.runner import TestRunner, default_cp_setup

ALL = list(library())
LIMITS = load_limits()


class Sequence(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = SessionStore(self.root)
        self.sim = SimulatedOscilloscopeDriver(seed=11, record_length=100_000)
        self.sim.connect("SIM", 1000)
        info = self.sim.identify()
        from dataclasses import replace
        self.info = replace(info, capabilities=self.sim.detect_capabilities())
        self.comms = CommunicationManager(self.sim)
        self.sessions = SessionManager(self.store, operator="Tester")

    def run_sequence(self, ids: list[str], ctx: TestContext | None = None, setup=None, **kwargs):  # type: ignore[no-untyped-def]
        self.sessions.start(self.info)
        ctx = ctx or TestContext(LIMITS, expected_state="B", duty_setpoint_pct=25.0, expected_current_a=15.0)
        runner = TestRunner(self.comms, self.sessions, create(ids), ctx,
                            setup if setup is not None else default_cp_setup(), sleep=lambda s: None, **kwargs)
        runner.start()
        runner.join(120)
        self.assertFalse(runner.is_alive(), "runner hung")
        return {r.test_id: r for r in runner.results}

    def test_catalogue_has_22_tests_with_tbv_clauses(self) -> None:
        self.assertEqual(ALL, [f"CP-{i:03d}" for i in range(1, 23)])
        for test_id, cls in library().items():
            with self.subTest(test_id=test_id):
                self.assertTrue(cls.definition.clause)
                self.assertTrue("TBV" in cls.definition.clause or "engineering" in cls.definition.clause)

    def test_full_sequence_on_the_simulator(self) -> None:
        results = self.run_sequence(ALL)
        self.assertEqual(len(results), 22)
        expected_pass = {"CP-001", "CP-002", "CP-003", "CP-004", "CP-005", "CP-007", "CP-013", "CP-014", "CP-015",
                         "CP-016", "CP-017", "CP-018", "CP-022"}
        expected_fail = {"CP-006", "CP-008", "CP-009", "CP-010", "CP-011"}     # simulator is in state B
        expected_not_tested = {"CP-012", "CP-019", "CP-020", "CP-021"}         # setup not configured
        for tid, r in results.items():
            with self.subTest(test=tid):
                wanted = (TestStatus.PASS if tid in expected_pass else TestStatus.FAIL if tid in expected_fail
                          else TestStatus.NOT_TESTED)
                self.assertEqual(r.status, wanted, r.message)
                self.assertEqual(r.origin, "SIMULATED")
                self.assertFalse(r.limit_verified)                            # nothing verified yet
                if r.status in (TestStatus.PASS, TestStatus.FAIL):
                    self.assertIsNotNone(r.waveform_id)
        self.assertEqual(expected_pass | expected_fail | expected_not_tested, set(ALL))
        cp14 = results["CP-014"]
        self.assertAlmostEqual(cp14.measured, 15.0, delta=0.1)
        sid = self.sessions.session.session_id  # type: ignore[union-attr]
        reports = self.sessions.finish(SessionStatus.COMPLETED)
        pdf = reports["pdf"].read_bytes()
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertIn(b"SIMULATED", pdf)
        with reports["results_csv"].open(encoding="utf-8") as f:
            rows = list(csv.reader(f))
        self.assertIn("SIMULATED", rows[0][0])
        self.assertEqual(len(rows), 2 + 22)
        self.assertTrue(all(r[8].startswith("NO") for r in rows[2:]))        # UNVERIFIED LIMIT flagged
        with self.store.open_readonly(sid) as reader:
            self.assertEqual(reader.session()["status"], "COMPLETED")
            self.assertGreaterEqual(len(reader.waveforms()), 22)
            categories = {e["category"] for e in reader.events()}
        self.assertTrue({"TEST_START", "TEST_END", "TEST_FAIL", "CAPTURE", "CONFIG_CHANGE"} <= categories)
        # regenerating from history doesn't change stored results
        generate_reports(self.store, sid)

    def test_communication_failure_marks_running_and_remaining_tests_error(self) -> None:
        self.sim.inject_error("acquire_waveform", CommunicationError("SIM: USB unplugged (injected)"))
        results = self.run_sequence(["CP-003", "CP-004", "CP-005"])
        self.assertEqual([r.status for r in results.values()], [TestStatus.ERROR] * 3)
        self.assertIn("communication", results["CP-005"].message)
        self.sessions.finish(SessionStatus.STOPPED)

    def test_stop_leaves_the_rest_not_tested(self) -> None:
        holder: dict[str, TestRunner] = {}

        def on_result(_r) -> None:  # type: ignore[no-untyped-def]
            holder["runner"].stop_sequence()

        self.sessions.start(self.info)
        runner = TestRunner(self.comms, self.sessions, create(["CP-003", "CP-004", "CP-005"]),
                            TestContext(LIMITS, duty_setpoint_pct=25.0), default_cp_setup(), on_result=on_result,
                            sleep=lambda s: None)
        holder["runner"] = runner
        runner.start()
        runner.join(60)
        statuses = [r.status for r in runner.results]
        self.assertEqual(statuses[0], TestStatus.PASS)
        self.assertEqual(statuses[1:], [TestStatus.NOT_TESTED] * 2)
        self.assertEqual(self.comms.owner, None)                    # instrument released
        self.sessions.finish(SessionStatus.STOPPED)

    def test_no_trigger_is_not_tested(self) -> None:
        self.sim.force_no_trigger = True
        setup = default_cp_setup()
        from dataclasses import replace
        setup = replace(setup, trigger=replace(setup.trigger, mode="NORMAL"))
        results = self.run_sequence(["CP-003"], setup=setup)
        self.assertEqual(results["CP-003"].status, TestStatus.NOT_TESTED)
        self.assertIn("No trigger", results["CP-003"].message)
        self.sessions.finish(SessionStatus.STOPPED)

    def test_clipping_is_never_a_pass(self) -> None:
        from dataclasses import replace
        setup = default_cp_setup()
        setup = replace(setup, channels=(replace(setup.channels[0], volts_per_div=1.0),))
        results = self.run_sequence(["CP-002", "CP-003"], setup=setup)
        for r in results.values():
            self.assertEqual(r.status, TestStatus.NOT_TESTED, r.message)
            self.assertIn("clipping", r.message)
        self.sessions.finish(SessionStatus.STOPPED)

    def test_compare_two_sessions(self) -> None:
        self.run_sequence(["CP-004"])
        first = self.sessions.session.session_id  # type: ignore[union-attr]
        self.sessions.finish()
        self.sim.set_signal("CH1", duty_pct=27.0)
        self.run_sequence(["CP-004"])
        second = self.sessions.session.session_id  # type: ignore[union-attr]
        self.sessions.finish()
        row = compare_sessions(self.store, first, second)[0]
        self.assertEqual((row.a_status, row.b_status), ("PASS", "FAIL"))
        self.assertAlmostEqual(row.delta, 2.0, delta=0.1)
        self.assertTrue(row.changed)


class Recovery(unittest.TestCase):
    def test_killed_process_leaves_a_recoverable_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            script = textwrap.dedent(f"""
                import os, sys
                sys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r})
                from pathlib import Path
                from oscilloscope.models.session import EventCategory, EventLevel, SessionOrigin, SessionStatus
                from oscilloscope.session_logger.store import SessionStore
                s = SessionStore(Path({tmp!r})).create(operator="T", app_version="a", module_version="m",
                                                      origin=SessionOrigin.SIMULATED)
                s.set_status(SessionStatus.RUNNING)
                s.record_event(EventLevel.INFO, EventCategory.TEST_START, "CP-003 started")
                os._exit(9)                   # killed mid-session: no close, no cleanup
            """)
            proc = subprocess.run([sys.executable, "-B", "-c", script], capture_output=True, text=True, timeout=60)
            self.assertEqual(proc.returncode, 9, proc.stderr)
            store = SessionStore(Path(tmp))
            [sid] = store.incomplete()
            store.recover(sid)
            reports = generate_reports(store, sid)
            self.assertTrue(reports["pdf"].read_bytes().startswith(b"%PDF"))
            with store.open_readonly(sid) as r:
                self.assertEqual(r.session()["status"], "RECOVERED")
                self.assertEqual([e["category"] for e in r.events()], ["TEST_START", "RECOVERY"])


if __name__ == "__main__":
    unittest.main()
