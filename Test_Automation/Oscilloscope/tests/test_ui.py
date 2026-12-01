"""The window end to end on the simulator (offscreen Qt): scan → connect → capture → measure → live view
→ session with CP tests → reports → history → disconnect. Every button used here is wired to real logic."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import helpers  # noqa: E402,F401

from oscilloscope.communication.discovery import discover  # noqa: E402
from oscilloscope.drivers.simulated_driver import SimulatedOscilloscopeDriver  # noqa: E402


def wait(app, predicate, timeout: float = 30.0) -> bool:  # type: ignore[no-untyped-def]
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return False


class WindowFlow(unittest.TestCase):
    def test_full_flow(self) -> None:
        from PySide6.QtWidgets import QApplication

        from oscilloscope.ui.window import OscilloscopeWindow

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            w = OscilloscopeWindow(sessions_dir=tmp_path / "sessions", settings_file=tmp_path / "settings.json",
                                   discover_fn=lambda **kw: discover(list_resources=lambda q: [], mdns=lambda: [], **kw),
                                   ask_on_start=False,
                                   simulator_factory=lambda: SimulatedOscilloscopeDriver(seed=3, record_length=20_000))
            try:
                self.assertFalse(w.run_btn.isEnabled())                     # nothing connected yet
                w.scan()
                self.assertEqual(w.instrument_table.rowCount(), 1)
                self.assertIn("No oscilloscopes detected", w.banner.text())
                w.connect_selected()
                self.assertIsNotNone(w.info)
                self.assertEqual(w.mode_chip.text(), "SIMULATED")
                self.assertTrue(w.sim_group.isVisibleTo(w))
                self.assertTrue(w.run_btn.isEnabled() and w.single_btn.isEnabled())
                self.assertEqual(w.caps_table.rowCount(), 8)

                w.single()
                self.assertIn("CH1", w.last_frame)
                self.assertTrue(w.sim_text.isVisible())                    # SIMULATED label on the plot
                w.meas_channel.setCurrentText("CH1")
                w.measure()
                rows = {w.meas_table.item(r, 0).text(): r for r in range(w.meas_table.rowCount())}
                self.assertIn("FREQ", rows)
                self.assertIn("Hz", w.meas_table.item(rows["FREQ"], 1).text())
                self.assertIn("SIMULATED", w.meas_table.item(rows["FREQ"], 5).text())

                w.export_csv(tmp_path / "wf.csv")
                self.assertTrue((tmp_path / "wf.csv").read_text(encoding="utf-8").startswith("# SIMULATED"))
                w.export_png(tmp_path / "wf.png")
                self.assertTrue((tmp_path / "wf.png").read_bytes().startswith(b"\x89PNG"))
                saved = w.save_waveforms(tmp_path / "saved")
                self.assertTrue(saved)
                w.load_waveform_overlay(saved[0])
                self.assertIsNotNone(w.overlay)
                w.instrument_screenshot(tmp_path / "shot.png")
                self.assertTrue((tmp_path / "shot.png").exists())

                w.run_live()
                self.assertTrue(wait(app, lambda: w.acquisition.running and w.stop_btn.isEnabled()))
                w.stop_live()
                self.assertFalse(w.acquisition.running)

                w.operator = "Tester"
                w.new_session()
                self.assertTrue(w.sessions.active)
                w.duty_setpoint.setValue(25.0)
                w.run_tests(["CP-003", "CP-004"])
                self.assertTrue(wait(app, lambda: w.runner is not None and not w.runner.is_alive()
                                     and w.results_table.rowCount() == 2, 60))
                statuses = [w.results_table.item(r, 2).text() for r in range(2)]
                self.assertEqual(statuses, ["PASS", "PASS"])
                self.assertIn("UNVERIFIED LIMIT", w.results_table.item(0, 5).text())
                reports = w.finish_session()
                self.assertIsNotNone(reports)
                assert reports is not None
                self.assertTrue(reports["pdf"].exists())
                self.assertEqual(w.history_table.rowCount(), 1)

                w.disconnect_instrument()
                self.assertIsNone(w.info)
                self.assertEqual(len(w.curves["CH1"].getData()[0] or []), 0)   # no stale data after disconnect
                self.assertFalse(w.banner.isVisible() and "Traceback" in w.banner.text())
            finally:
                w.shutdown()
                w.close()
                w.deleteLater()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
