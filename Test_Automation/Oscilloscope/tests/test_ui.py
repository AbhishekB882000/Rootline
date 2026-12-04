"""The window end to end on the simulator (offscreen Qt): scan → connect → capture → measure → live view
→ session with CP tests → reports → history → disconnect. Every button used here is wired to real logic."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from unittest import mock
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
    def test_connect_to_a_scope_without_driver_explains_itself(self) -> None:
        from PySide6.QtWidgets import QApplication

        from oscilloscope.communication.usb_presence import UsbDevice
        from oscilloscope.ui.window import OscilloscopeWindow

        app = QApplication.instance() or QApplication([])
        scope = UsbDevice("USB/VID_2A8D&PID_0386/CN64016121", "DSOX1204A", usbtmc=True, problem=28)
        with tempfile.TemporaryDirectory() as tmp:
            w = OscilloscopeWindow(sessions_dir=Path(tmp) / "sessions", settings_file=Path(tmp) / "settings.json",
                                   discover_fn=lambda **kw: discover(list_resources=lambda q: [], mdns=lambda: [],
                                                                     list_usb=lambda: [scope], **kw),
                                   ask_on_start=False)
            try:
                w.scan()
                w.instrument_table.selectRow(1)
                with self.assertNoLogs("oscilloscope", level="ERROR"):      # no traceback: it is not a fault of the tool
                    w.connect_selected()
                self.assertIsNone(w.info)
                self.assertIn("DSOX1204A", w.banner.text())
                self.assertIn("Install_USB_Driver.bat", w.banner.text())
            finally:
                w.close()
                app.processEvents()

    def test_file_buttons_do_not_take_the_click_for_a_path(self) -> None:
        from PySide6.QtWidgets import QApplication

        from oscilloscope.ui.window import OscilloscopeWindow

        app = QApplication.instance() or QApplication([])
        methods = {"save_wf_btn": "save_waveforms", "load_wf_btn": "load_waveform_overlay", "csv_btn": "export_csv",
                   "png_btn": "export_png", "shot_btn": "instrument_screenshot", "settings_btn": "save_instrument_settings"}
        with tempfile.TemporaryDirectory() as tmp:
            calls: dict[str, tuple] = {}
            stubs = {m: (lambda self, *args, _m=m: calls.__setitem__(_m, args)) for m in methods.values()}
            with mock.patch.multiple(OscilloscopeWindow, **stubs):
                w = OscilloscopeWindow(sessions_dir=Path(tmp) / "sessions", settings_file=Path(tmp) / "settings.json",
                                       discover_fn=lambda **kw: discover(list_resources=lambda q: [], mdns=lambda: [],
                                                                         list_usb=lambda: [], **kw), ask_on_start=False)
                try:
                    for button in methods:
                        getattr(w, button).setEnabled(True)
                        getattr(w, button).click()
                finally:
                    w.close()
                    app.processEvents()
        self.assertEqual(calls, {m: () for m in methods.values()})

    def test_full_flow(self) -> None:
        from PySide6.QtWidgets import QApplication

        from oscilloscope.ui.window import OscilloscopeWindow

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            w = OscilloscopeWindow(sessions_dir=tmp_path / "sessions", settings_file=tmp_path / "settings.json",
                                   discover_fn=lambda **kw: discover(list_resources=lambda q: [], mdns=lambda: [], list_usb=lambda: [], **kw),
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
