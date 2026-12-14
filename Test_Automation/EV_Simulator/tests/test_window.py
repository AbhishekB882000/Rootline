"""The window, offscreen, with the fake card behind the real worker thread."""
from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import FakeCard, card_with, sample_map

from PySide6.QtWidgets import QApplication

from rootline_common.testing import temp_rootline

from ev_simulator import paths
from ev_simulator import voltage_map as vm

APP = QApplication.instance() or QApplication([])


class Window(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        folder = Path(self.tmp.name)
        self.map_file = folder / "voltage_map.json"
        self.rootline = temp_rootline(folder)           # config.json, data folder: never the real ones
        self.cfg, self.root = self.rootline.__enter__()
        self.patches = [mock.patch.object(paths, "VOLTAGE_MAP_FILE", self.map_file),
                        mock.patch.object(paths, "user_voltage_map_file", lambda: self.map_file),
                        mock.patch.object(paths, "OLD_SETTINGS_FILE", folder / "ev_simulator_settings.json")]
        for p in self.patches:
            p.start()
        self.fake = FakeCard(relays=0x0100)

    def tearDown(self) -> None:
        if hasattr(self, "w"):
            self.w.close()
        for p in self.patches:
            p.stop()
        self.rootline.__exit__(None, None, None)
        self.tmp.cleanup()

    def open(self, vmap: vm.VoltageMap | None = None):
        from ev_simulator.ui.window import EvSimulatorWindow

        if vmap is not None:
            vm.save(vmap, self.map_file)
        self.w = EvSimulatorWindow(card_factory=lambda s: card_with(self.fake, s.port))
        self.w._port.setEditText("COM9")
        return self.w

    def wait(self) -> None:
        end = time.monotonic() + 5
        while (self.w._busy or self.w._keepalive_pending) and time.monotonic() < end:
            APP.processEvents()
            time.sleep(0.005)
        APP.processEvents()
        self.assertFalse(self.w._busy)

    def connect(self) -> None:
        self.w._connect_btn.click()
        self.wait()

    def test_nothing_switches_at_start_or_connect(self) -> None:
        w = self.open(sample_map())
        self.assertFalse(any(b.isEnabled() for b in w._volt_btns.values()))
        self.assertEqual(w._pill.text(), "Not connected")
        self.connect()
        self.assertEqual(self.fake.writes, [])
        self.assertEqual(w._pill.text(), "Connected")
        self.assertEqual(w._init_chip.text(), "YES")
        self.assertEqual(w._now_value.text(), "12 V")          # 0x0100: relays 0 and 1 off
        self.assertTrue(all(b.isEnabled() for b in w._volt_btns.values()))

    def test_without_a_map_the_voltages_stay_disabled(self) -> None:
        w = self.open()
        self.connect()
        self.assertFalse(any(b.isEnabled() for b in w._volt_btns.values()))
        self.assertEqual(w._map_chip.text(), "MAP NOT SET UP")
        self.assertTrue(all(b.isEnabled() for b in w._relay_btns))

    def test_switching_and_the_log(self) -> None:
        w = self.open(sample_map())
        self.connect()
        for v, relays in (("12V", 0x0100), ("9V", 0x0101), ("6V", 0x0103), ("12V", 0x0100)):
            w._volt_btns[v].click()
            self.assertFalse(w._volt_btns["9V"].isEnabled())    # disabled while the switch runs
            self.wait()
            self.assertEqual(self.fake.relays, relays)
            self.assertEqual(w._now_value.text(), f"{v[:-1]} V")
            self.assertEqual(w._result.property("tone"), "success")
        log = w._log.toPlainText()
        self.assertEqual(log.count("Set voltage"), 4)
        self.assertIn("6V   Set voltage  OK", log)

    def test_a_second_click_while_switching_is_ignored(self) -> None:
        w = self.open(sample_map())
        self.connect()
        w._set_voltage("9V")
        w._set_voltage("6V")                                    # e.g. a double click
        self.wait()
        self.assertEqual([x[2] for x in self.fake.writes], [0x0101])

    def test_failure_is_shown_not_success(self) -> None:
        w = self.open(sample_map())
        self.connect()
        self.fake.silent = True
        w._volt_btns["9V"].click()
        self.wait()
        self.assertEqual(w._result.property("tone"), "danger")
        self.assertIn("FAILED", w._log.toPlainText())
        self.assertEqual(w._now_value.text(), "—")              # relays unknown, not "9 V"
        self.assertEqual(w._card_chip.text(), "NOT ANSWERING")
        self.assertFalse(any(b.isEnabled() for b in w._relay_btns))
        self.fake.silent = False
        w._read_btn.click()
        self.wait()
        self.assertEqual((w._card_chip.text(), w._now_value.text()), ("ANSWERING", "12 V"))
        self.assertTrue(all(b.isEnabled() for b in w._relay_btns))

    def test_card_stops_answering_then_disconnect(self) -> None:
        w = self.open(sample_map())
        self.connect()
        self.fake.silent = True
        for _ in range(2):
            w._keepalive()
            self.wait()
        self.assertEqual(w._pill.text(), "Card not answering")
        self.assertIn("stopped answering", w._log.toPlainText())
        w._disconnect_btn.click()
        self.wait()
        self.assertEqual(w._pill.text(), "Not connected")
        self.assertFalse(any(b.isEnabled() for b in w._volt_btns.values()))
        self.assertFalse(self.fake.opened)

    def test_relay_buttons(self) -> None:
        w = self.open()
        self.connect()
        w._relay_btns[2].click()
        self.wait()
        self.assertEqual(self.fake.relays, 0x0104)
        self.assertTrue(w._relay_btns[2].isChecked())
        w._method.setCurrentIndex(1)                            # coil
        w._relay_btns[8].click()
        self.wait()
        self.assertEqual(self.fake.relays, 0x0004)
        self.assertEqual(self.fake.writes[-1], ("coil", 8, False))

    def test_map_dialog_takes_the_current_relays(self) -> None:
        from ev_simulator.ui.window import VoltageMapDialog

        d = VoltageMapDialog(vm.VoltageMap(), 0x0103)
        d._take("6V")
        d._use["12V"].setChecked(True)
        d._bits["9V"][0].setChecked(True)
        d._use["9V"].setChecked(True)
        m = d.build()
        self.assertEqual(m.states, {"12V": frozenset(), "9V": frozenset({0}), "6V": frozenset({0, 1, 8})})
        self.assertFalse(m.verified)
        d2 = VoltageMapDialog(sample_map(verified=True), None)
        d2._bits["9V"][3].setChecked(True)
        self.assertFalse(d2.build().verified)                  # relays changed: no longer verified


if __name__ == "__main__":
    unittest.main()
