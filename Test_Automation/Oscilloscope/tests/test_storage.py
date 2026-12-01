"""Waveform files and the SQLite session store, including crash recovery."""
from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from helpers import make_info, make_waveform

from oscilloscope.models import (
    ChannelSettings,
    MeasurementResult,
    MeasurementSource,
    MeasurementStatus,
    TestResult,
    TestStatus,
    TimebaseSettings,
    TriggerSettings,
)
from oscilloscope.models.session import EventCategory, EventLevel, SessionOrigin, SessionStatus
from oscilloscope.session_logger import SessionError, SessionStore
from oscilloscope.session_logger.store import LOCK_NAME
from oscilloscope.waveform import WaveformIntegrityError, load_waveform, save_waveform

T0 = datetime(2026, 11, 26, 9, 0, tzinfo=timezone.utc)


class TempDir(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)


class WaveformFiles(TempDir):
    def test_roundtrip_keeps_samples_raw_preamble_and_origin(self) -> None:
        for simulated in (False, True):
            with self.subTest(simulated=simulated):
                w = make_waveform(simulated=simulated)
                stored = save_waveform(w, self.root)
                back = load_waveform(stored.path, stored.sha256)
                np.testing.assert_array_equal(back.samples, w.samples)
                np.testing.assert_array_equal(back.raw, w.raw)
                self.assertEqual(back.preamble, w.preamble)
                self.assertEqual(back.origin, w.origin)
                self.assertEqual(back.instrument, w.instrument)
                self.assertEqual(back.settings, w.settings)
                self.assertEqual((back.t0, back.dt, back.waveform_id), (w.t0, w.dt, w.waveform_id))
                self.assertEqual(back.acquired_at, w.acquired_at)

    def test_without_raw(self) -> None:
        stored = save_waveform(make_waveform(with_raw=False), self.root)
        self.assertIsNone(load_waveform(stored.path).raw)

    def test_tampering_is_detected(self) -> None:
        stored = save_waveform(make_waveform(), self.root)
        data = bytearray(stored.path.read_bytes())
        data[-20] ^= 0xFF
        stored.path.write_bytes(bytes(data))
        with self.assertRaises(WaveformIntegrityError):
            load_waveform(stored.path, stored.sha256)
        with self.assertRaises(WaveformIntegrityError):
            load_waveform(self.root / "missing.npz")


def verdict(status: TestStatus, origin: str = "HARDWARE", waveform_id: str | None = "w1") -> TestResult:
    measured = 1000.0 if status in (TestStatus.PASS, TestStatus.FAIL) else None
    return TestResult(test_id="CP-003", name="CP frequency", status=status, origin=origin,  # type: ignore[arg-type]
                      started_at=T0, ended_at=T0 + timedelta(seconds=1), measured=measured, expected="980 … 1020",
                      unit="Hz", waveform_id=waveform_id, message="" if measured is not None else "no PWM")


class Store(TempDir):
    def setUp(self) -> None:
        super().setUp()
        self.opened: list = []
        # Runs before the temp folder is removed: Windows can't delete a database that is still open,
        # and the crash tests leave sessions open on purpose (like a killed process would).
        self.addCleanup(self._release_connections)

    def _release_connections(self) -> None:
        for s in self.opened:
            if s.is_open:
                s._conn.close()
                s._conn = None

    def new(self, origin: SessionOrigin = SessionOrigin.HARDWARE):  # type: ignore[no-untyped-def]
        s = SessionStore(self.root).create(operator="Tester", app_version="rootline", module_version="0.1.0",
                                           origin=origin)
        self.opened.append(s)
        return s

    def test_create_layout_and_lock(self) -> None:
        s = self.new()
        for name in ("session.db", LOCK_NAME, "waveforms", "screenshots", "reports"):
            self.assertTrue((s.folder / name).exists(), name)
        self.assertEqual(s.status, SessionStatus.NEW)
        with self.assertRaises(ValueError):
            SessionStore(self.root).create(operator=" ", app_version="", module_version="",
                                           origin=SessionOrigin.HARDWARE)

    def test_everything_is_committed_immediately(self) -> None:
        s = self.new()
        s.record_instrument(make_info())
        s.record_configuration(channel=ChannelSettings("CH1", volts_per_div=5.0), timebase=TimebaseSettings(2e-4),
                               trigger=TriggerSettings())
        s.record_event(EventLevel.INFO, EventCategory.CAPTURE, "captured", {"n": 1})
        w = make_waveform()
        s.record_waveform(save_waveform(w, s.waveforms_dir), w)
        s.record_result(verdict(TestStatus.PASS, waveform_id=w.waveform_id))
        s.record_measurement(MeasurementResult("FREQ", 1000.0, "Hz", "CH1", MeasurementSource.SOFTWARE,
                                               MeasurementStatus.VALID), test_id="CP-003")
        # a second connection (another process after a crash) sees all of it while the session is open
        with SessionStore(self.root).open_readonly(s.session_id) as r:
            self.assertEqual(len(r.instruments()), 1)
            self.assertEqual(r.configurations()[0]["v_div"], 5.0)
            self.assertEqual(json.loads(r.events()[0]["data_json"]), {"n": 1})
            self.assertEqual(r.results()[0]["status"], "PASS")
            self.assertEqual(r.measurements()[0]["source"], "SOFTWARE")
            path, sha = r.waveform_path(w.waveform_id)
            self.assertEqual(load_waveform(path, sha).waveform_id, w.waveform_id)

    def test_database_refuses_a_verdict_without_data(self) -> None:
        s = self.new()
        conn = sqlite3.connect(s.folder / "session.db")
        self.addCleanup(conn.close)
        with self.assertRaises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO test_result (session_id, test_id, name, clause, start, \"end\", expected, "
                         "measured, unit, tolerance, status, limit_verified, origin, waveform_id, message) "
                         "VALUES (?, 'CP-003', 'f', 'TBV', 'a', 'b', '', NULL, 'Hz', '', 'PASS', 0, 'HARDWARE', "
                         "NULL, '')", (s.session_id,))

    def test_status_lifecycle_and_close(self) -> None:
        s = self.new()
        s.set_status(SessionStatus.RUNNING)
        s.set_status(SessionStatus.PAUSED)
        s.set_status(SessionStatus.RUNNING)
        with self.assertRaises(SessionError):
            s.set_status(SessionStatus.NEW)
        s.close(SessionStatus.COMPLETED)
        self.assertFalse((s.folder / LOCK_NAME).exists())
        with self.assertRaises(SessionError):
            s.record_event(EventLevel.INFO, EventCategory.USER_ACTION, "late")
        with SessionStore(self.root).open_readonly(s.session_id) as r:
            row = r.session()
            self.assertEqual(row["status"], "COMPLETED")
            self.assertIsNotNone(row["end"])
            with self.assertRaises(sqlite3.OperationalError):       # history is read-only
                r._conn.execute("DELETE FROM event")

    def test_crash_recovery(self) -> None:
        s = self.new()
        s.set_status(SessionStatus.RUNNING)
        s.record_event(EventLevel.INFO, EventCategory.TEST_START, "CP-003 started")
        # the process "crashes": the session is never closed. A new app start sees it as incomplete.
        later = SessionStore(self.root)
        self.assertEqual(later.incomplete(), [s.session_id])
        self.assertEqual(SessionStore(self.root).incomplete(), [s.session_id])
        later.recover(s.session_id)
        self.assertEqual(later.incomplete(), [])
        with later.open_readonly(s.session_id) as r:
            self.assertEqual(r.session()["status"], "RECOVERED")
            categories = [e["category"] for e in r.events()]
            self.assertEqual(categories, ["TEST_START", "RECOVERY"])     # data before the crash kept

    def test_open_session_in_this_process_is_not_incomplete(self) -> None:
        store = SessionStore(self.root)
        s = store.create(operator="T", app_version="a", module_version="m", origin=SessionOrigin.HARDWARE)
        self.assertEqual(store.incomplete(), [])
        with self.assertRaises(SessionError):
            store.recover(s.session_id)
        s.close(SessionStatus.STOPPED)

    def test_close_as_aborted(self) -> None:
        sid = self.new().session_id
        store = SessionStore(self.root)
        store.close_as_aborted(sid)
        with store.open_readonly(sid) as r:
            self.assertEqual(r.session()["status"], "ABORTED")

    def test_origin_becomes_mixed(self) -> None:
        s = self.new(SessionOrigin.SIMULATED)
        s.record_instrument(make_info(simulated=True))
        self.assertEqual(s.origin, SessionOrigin.SIMULATED)
        s.record_result(verdict(TestStatus.NOT_TESTED, origin="HARDWARE", waveform_id=None))
        self.assertEqual(s.origin, SessionOrigin.MIXED)
        with SessionStore(self.root).open_readonly(s.session_id) as r:
            self.assertEqual(r.session()["origin"], "MIXED")

    def test_waveform_outside_session_rejected(self) -> None:
        s = self.new()
        w = make_waveform()
        stored = save_waveform(w, self.root / "elsewhere")
        with self.assertRaises(SessionError):
            s.record_waveform(stored, w)

    def test_concurrent_event_writers(self) -> None:
        s = self.new()

        def write(n: int) -> None:
            for i in range(25):
                s.record_event(EventLevel.DEBUG, EventCategory.CAPTURE, f"t{n}-{i}")

        threads = [threading.Thread(target=write, args=(n,)) for n in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        with SessionStore(self.root).open_readonly(s.session_id) as r:
            self.assertEqual(len(r.events()), 100)

    def test_history_summaries_newest_first(self) -> None:
        store = SessionStore(self.root)
        first = store.create(operator="T", app_version="a", module_version="m", origin=SessionOrigin.HARDWARE,
                             moment=T0)
        first.record_instrument(make_info())
        first.record_result(verdict(TestStatus.PASS))
        first.record_result(verdict(TestStatus.FAIL))
        first.set_status(SessionStatus.RUNNING)
        first.close()
        second = store.create(operator="T", app_version="a", module_version="m", origin=SessionOrigin.HARDWARE,
                              moment=T0 + timedelta(hours=1))
        rows = store.summaries()
        self.assertEqual([r.session_id for r in rows], [second.session_id, first.session_id])
        self.assertEqual((rows[1].tests, rows[1].passed, rows[1].failed), (2, 1, 1))
        self.assertEqual(rows[1].instrument, "ACME TEST-4CH")
        second.close(SessionStatus.STOPPED)

    def test_unknown_session(self) -> None:
        with self.assertRaises(SessionError):
            SessionStore(self.root).open_readonly("OSC-20260101-000000-ABCD")
        with self.assertRaises(SessionError):
            SessionStore(self.root).open_readonly("../etc")


if __name__ == "__main__":
    unittest.main()
