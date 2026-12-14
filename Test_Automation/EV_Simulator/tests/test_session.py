"""Connect -> Disconnect is one EVSIM session in the data folder [A1-001, A1-002, B3-001, B4-001]."""
from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import FakeCard, card_with, sample_map

from PySide6.QtWidgets import QApplication
from rootline_common import config as rl_config
from rootline_common import session as rl_session
from rootline_common.testing import sessions, snapshot, temp_rootline

from ev_simulator import paths
from ev_simulator import voltage_map as vm

APP = QApplication.instance() or QApplication([])


class RunSession(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        folder = Path(self.tmp.name)
        self.map_file = folder / "voltage_map.json"
        vm.save(sample_map(), self.map_file)
        self.rootline = temp_rootline(folder)
        self.cfg, self.root = self.rootline.__enter__()
        self.patches = [mock.patch.object(paths, "user_voltage_map_file", lambda: self.map_file),
                        mock.patch.object(paths, "OLD_SETTINGS_FILE", folder / "ev_simulator_settings.json")]
        for p in self.patches:
            p.start()
        self.before = snapshot(paths.APP_DIR)
        self.fake = FakeCard(relays=0x0100)
        from ev_simulator.ui.window import EvSimulatorWindow
        self.w = EvSimulatorWindow(card_factory=lambda s: card_with(self.fake, s.port))
        self.w._port.setEditText("COM9")

    def tearDown(self) -> None:
        self.w.close()
        for p in self.patches:
            p.stop()
        self.rootline.__exit__(None, None, None)
        self.tmp.cleanup()

    def wait(self) -> None:
        end = time.monotonic() + 5
        while (self.w._busy or self.w._keepalive_pending) and time.monotonic() < end:
            APP.processEvents()
            time.sleep(0.005)
        APP.processEvents()

    def doc(self) -> tuple[Path, dict]:
        [d] = sessions(self.root, "EVSIM")
        return d, json.loads((d / "session.json").read_text(encoding="utf-8"))

    def test_connect_disconnect_is_a_completed_session_with_a_log(self) -> None:
        self.w._connect_btn.click()
        self.wait()
        d, doc = self.doc()
        self.assertEqual(doc["status"], "running")
        self.assertTrue(d.name.startswith("EVSIM_NA_") and "_UTC" in d.name, d.name)
        self.assertEqual(doc["meta"]["port"], "COM9")
        self.w._disconnect()
        self.wait()
        d, doc = self.doc()
        self.assertEqual(doc["status"], "completed")
        lines = (d / f"{d.name}.log").read_text(encoding="utf-8").splitlines()
        self.assertTrue(any("Connect" in ln for ln in lines) and any("Disconnect" in ln for ln in lines), lines)
        self.assertRegex(lines[0], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}[+-]\d{2}:\d{2}  ")
        [entry] = rl_session.read_index(self.root)
        self.assertEqual(entry["status"], "completed")
        self.assertEqual(snapshot(paths.APP_DIR), self.before)

    def test_window_closed_while_connected_is_aborted(self) -> None:
        self.w._connect_btn.click()
        self.wait()
        self.w.close()
        _, doc = self.doc()
        self.assertEqual((doc["status"], doc["summary"]["reason"]), ("aborted", "window closed"))

    def test_no_data_folder_means_no_connect(self) -> None:
        rl_config.save({**rl_config.load(), "dataRoot": None})
        with mock.patch("rootline_common.ui._ask_folder", return_value=""):
            self.w._connect_btn.click()
            self.wait()
        self.assertIsNone(self.w._sim)
        self.assertEqual(sessions(self.root, "EVSIM"), [])

    def test_this_pcs_voltage_map_wins_and_the_shipped_one_is_untouched(self) -> None:
        shipped = paths.VOLTAGE_MAP_FILE.read_bytes()
        self.assertEqual(paths.voltage_map_to_load(), self.map_file)
        self.assertEqual(paths.VOLTAGE_MAP_FILE.read_bytes(), shipped)


if __name__ == "__main__":
    unittest.main()
