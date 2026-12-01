"""Session records and reports, the reference meter adapter, and the window end to end (simulation)."""
from __future__ import annotations

import csv
import json
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from helpers import Rig  # noqa: E402

from calibration import session  # noqa: E402
from calibration.reference import SIMULATOR_PORT, ReferenceMeter  # noqa: E402
from calibration.simulation import meter_values  # noqa: E402


class Sessions(unittest.TestCase):
    def test_record_csv_pdf_history(self) -> None:
        rig = Rig()
        rig.run()
        with tempfile.TemporaryDirectory() as tmp:
            store = session.SessionStore(Path(tmp) / "sessions")
            sid = store.new_id("simulation")
            path = store.save(rig.engine.state, sid)
            doc = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(doc["result"], "PASS")
            self.assertEqual(doc["mode"], "simulation")
            self.assertEqual(len(doc["original_gains"]), 9)
            self.assertEqual(doc["summary"]["applicable"], 9)
            self.assertEqual(doc["summary"]["passed"], 9)
            self.assertTrue(all(p["history"] or p["iterations"] == 0 for p in doc["parameters"]))
            csv_path, pdf_path = session.report_paths(doc, Path(tmp) / "reports")
            session.export_csv(doc, csv_path)
            session.export_pdf(doc, pdf_path)
            with csv_path.open(encoding="utf-8-sig") as f:
                rows = list(csv.reader(f))
            self.assertIn("SIMULATED", rows[0][1])
            self.assertIn(list(session.CSV_COLUMNS), rows)
            self.assertTrue(pdf_path.read_bytes().startswith(b"%PDF"))
            self.assertEqual(store.history()[0]["id"], sid)

    def test_originals_saved_before_any_write(self) -> None:
        saved: list[dict] = []
        rig = Rig()
        rig.engine.on_change = lambda st: saved.append(session.document(st, "x"))
        rig.run()
        first_write = next(i for i, d in enumerate(saved) if any(p["history"] for p in d["parameters"]))
        self.assertTrue(any(len(d["original_gains"]) == 9 for d in saved[:first_write]))


class Reference(unittest.TestCase):
    def test_simulated_meter_values(self) -> None:
        meter = ReferenceMeter()
        key = "carlo_gavazzi/EM540"
        cfg = meter.config(key)
        comm = {"baudrate": 9600, "slave_id": 1, "databits": 8, "parity": "N", "stopbits": 1, "timeout": 0.2,
                "polling_interval_ms": 200}
        self.assertIn("Simulation", meter.connect(key, SIMULATOR_PORT, comm))          # SIM needs simulation mode
        self.assertEqual(meter.connect(key, SIMULATOR_PORT, comm, sim_values=meter_values(False)), "")
        try:
            end = time.monotonic() + 5
            while time.monotonic() < end and "voltage_r" not in meter.values():
                time.sleep(0.05)
            values = meter.values()
            self.assertAlmostEqual(values["voltage_r"], 230.4, places=1)
            self.assertAlmostEqual(values["active_power_r"], 230.4 * 16.02 * 0.985 / 1000, places=3)
            self.assertTrue(meter.status()["simulated"])
            self.assertIn("active_power_b", meter.supported())
            self.assertIsNotNone(cfg)
        finally:
            meter.disconnect()


class Window(unittest.TestCase):
    def test_simulated_calibration_end_to_end(self) -> None:
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QMessageBox

        from calibration import paths
        from calibration.ui import window as window_module

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            originals = (window_module.SETTINGS_FILE, session.SESSIONS_DIR, window_module.REPORTS_DIR)
            window_module.SETTINGS_FILE = tmp / "prefs.json"
            session.SessionStore.__init__.__defaults__ = (tmp / "sessions",)
            original_paths = session.report_paths.__defaults__
            session.report_paths.__defaults__ = (tmp / "reports",)
            exec_original = QMessageBox.exec
            QMessageBox.exec = lambda box: QMessageBox.StandardButton.Yes
            w = window_module.CalibrationWindow()
            try:
                # the whole window, log and history included, fits a 1536 x 864 desktop (1080p at 125 %)
                hint = w.minimumSizeHint()
                self.assertLessEqual(hint.height(), 800, hint)
                w.resize(1536, 800)
                w.show()
                app.processEvents()
                tabs = w._log.parentWidget().parentWidget().parentWidget()
                self.assertGreaterEqual(w._log.height(), 80)
                self.assertLessEqual(tabs.mapTo(w, tabs.rect().bottomLeft()).y(), w.height())
                w._sim.setChecked(True)
                self.assertEqual(w._mode_chip.text(), "SIMULATION")
                self.assertFalse(w._start.isEnabled())
                self.assertIn("charger", w.start_blocker().lower())
                w._connect_charger()
                self.assertIn("energy meter", w.start_blocker().lower())
                w._model_box.setCurrentIndex(w._model_box.findData("carlo_gavazzi/EM540"))
                w._polling.setValue(200)
                w._connect_meter()
                deadline = time.monotonic() + 5
                while w.start_blocker() and time.monotonic() < deadline:
                    QTest.qWait(50)
                self.assertEqual(w.start_blocker(), "")
                w._samples.setValue(1)
                w._interval.setValue(0.1)
                w._settle.setValue(0)
                w._accuracy.setCurrentIndex(w._accuracy.findData(0.5))
                w._start_run(verify_only=False)
                self.assertTrue(w.busy)
                self.assertFalse(w._max_rounds.isEnabled())
                deadline = time.monotonic() + 90
                while (w.busy or w.engine.state.status == "running") and time.monotonic() < deadline:
                    QTest.qWait(100)
                st = w.engine.state
                self.assertEqual(st.result, "PASS", st.message)
                self.assertTrue(all(ps.final.error_pct <= 0.5 for ps in st.active()))
                self.assertEqual(w._run_chip.text(), "PASS")
                self.assertEqual(w._table.item(0, len(window_module.COLUMNS) - 1).text(), "PASS")
                # original and new gain columns: every written parameter shows its new gain
                orig_col = window_module.COLUMNS.index("Original gain")
                new_col = window_module.COLUMNS.index("New gain")
                written = 0
                for row, p in enumerate(w.cmap.parameters):
                    ps = st.params[p.id]
                    self.assertEqual(w._table.item(row, orig_col).text(), f"0x{ps.original_gain:08X}")
                    if ps.iterations:
                        written += 1
                        self.assertEqual(w._table.item(row, new_col).text(), f"0x{ps.gain:08X}")
                        self.assertNotEqual(ps.gain, ps.original_gain)
                    else:
                        self.assertEqual(w._table.item(row, new_col).text(), "no change")
                self.assertGreater(written, 0)
                self.assertTrue(list((tmp / "sessions").glob("calibration_*_SIM.json")))
                self.assertTrue(list((tmp / "reports").glob("Calibration_*.pdf")))
                self.assertEqual(w._history.rowCount(), 1)
                # restore the session's original gains through the window
                w._history.selectRow(0)
                w._restore_originals()
                deadline = time.monotonic() + 30
                while w.busy and time.monotonic() < deadline:
                    QTest.qWait(100)
                self.assertEqual(w.engine.state.result, "RESTORED")
                self.assertEqual(w.sim_bridge.charger.gains, w.sim_bridge.charger.defaults)
                # factory defaults through the window (the charger is at its defaults already: nothing written)
                writes = len(w.sim_bridge.charger.writes)
                w._factory_defaults()
                deadline = time.monotonic() + 30
                while w.busy and time.monotonic() < deadline:
                    QTest.qWait(100)
                self.assertEqual(w.engine.state.result, "RESTORED")
                self.assertEqual(len(w.sim_bridge.charger.writes), writes)
            finally:
                QMessageBox.exec = exec_original
                w.meter.disconnect()
                w.close()
                w.deleteLater()
                app.processEvents()
                window_module.SETTINGS_FILE = originals[0]
                session.SessionStore.__init__.__defaults__ = (originals[1],)
                session.report_paths.__defaults__ = original_paths
                _ = paths


if __name__ == "__main__":
    unittest.main()
