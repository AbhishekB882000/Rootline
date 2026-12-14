"""Logging writes a Rootline session in the data root [A1-001, A1-002, A3-005, B3-001]
(``python -m unittest`` from the Serial folder)."""
from __future__ import annotations

import errno
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402
from rootline_common import config as rl_config  # noqa: E402
from rootline_common import session as rl_session  # noqa: E402
from rootline_common.testing import sessions, snapshot, temp_rootline  # noqa: E402

from serial_dbg import clock, config  # noqa: E402
from serial_dbg.decode.replay import read_log  # noqa: E402
from serial_dbg.link import SerialLink  # noqa: E402
from serial_dbg.ui import main_window  # noqa: E402
from serial_dbg.ui.main_window import MainWindow  # noqa: E402

LINE = b"TRACK_TEMP: T_amb=31.5 T_relay=40.2\r\n"


class _Broken:
    def write(self, _):
        raise OSError(errno.ENOSPC, "No space left on device")

    def flush(self):
        pass

    def close(self):
        pass


class RootlineSessionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        ctx = temp_rootline(self.base)
        self.cfg, self.root = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        self.addCleanup(self.tmp.cleanup)
        # never the real install-folder settings file: migration renames it
        p = mock.patch.object(config, "OLD_SETTINGS_FILE", self.base / "serial_settings.json")
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(main_window.QInputDialog, "getText", return_value=("board A/1", True))
        p.start()
        self.addCleanup(p.stop)
        self.before = snapshot(config.APP_DIR)
        self.link = SerialLink()
        self.win = MainWindow(self.link)
        self.addCleanup(self.link.shutdown)

    def _log(self, d: Path) -> Path:
        [log] = d.glob("*.log")
        return log

    def test_start_stop_gives_a_completed_session(self):
        self.win._start_logging()
        self.win._on_data(LINE, clock.now())
        self.win._stop_logging()

        [d] = sessions(self.root, "SERIAL")
        self.assertTrue(d.name.startswith("SERIAL_NA_") and "_UTC" in d.name, d.name)
        log = self._log(d)
        self.assertEqual(log.name, f"{d.name}_board-A-1.log")            # the label goes after the stem
        self.assertTrue(log.with_suffix(".raw").read_bytes().startswith(LINE))
        rx = [ln for ln in log.read_text(encoding="utf-8").splitlines() if " [RX] - " in ln]
        self.assertEqual(rx, [rx[0]])
        stamp = rx[0].split(" ")[0]
        self.assertRegex(stamp, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}[+-]\d{2}:\d{2}$")
        self.assertEqual(read_log(log)[0].data, b"TRACK_TEMP: T_amb=31.5 T_relay=40.2\n")   # replays
        self.assertTrue(list(d.glob("*_report.pdf")))

        doc = json.loads((d / "session.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["status"], "completed")
        self.assertEqual(doc["summary"]["lines"], 1)
        self.assertEqual(doc["meta"]["label"], "board-A-1")
        [entry] = rl_session.read_index(self.root)
        self.assertEqual((entry["stem"], entry["status"]), (d.name, "completed"))
        self.assertEqual(snapshot(config.APP_DIR), self.before)

    def test_write_error_is_shown_and_fails_the_session(self):
        self.win._start_logging()
        self.win._session.capture._text.close()
        self.win._session.capture._text = _Broken()
        self.win._on_data(LINE, clock.now())
        self.assertIn("LOGGING FAILED: ", self.win._banner._label.text())
        self.assertFalse(self.win._session.capture.active)
        [d] = sessions(self.root, "SERIAL")
        doc = json.loads((d / "session.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["status"], "failed")
        self.assertTrue(doc["failure"].startswith("log write error"), doc["failure"])

    def test_window_closed_while_logging_is_aborted(self):
        self.win._start_logging()
        self.win.close()
        [d] = sessions(self.root, "SERIAL")
        doc = json.loads((d / "session.json").read_text(encoding="utf-8"))
        self.assertEqual(doc["status"], "aborted")
        self.assertEqual(doc["summary"]["reason"], "window closed")

    def test_emergency_stop_aborts(self):
        self.win._start_logging()
        self.win.emergency_stop()
        [d] = sessions(self.root, "SERIAL")
        self.assertEqual(json.loads((d / "session.json").read_text(encoding="utf-8"))["status"], "aborted")

    def test_no_data_root_means_no_session_and_no_file(self):
        rl_config.save({**rl_config.load(), "dataRoot": None})
        with mock.patch("rootline_common.ui._ask_folder", return_value=""):
            self.win._start_logging()
        self.assertFalse(self.win._session.capture.active)
        self.assertEqual(sessions(self.root, "SERIAL"), [])
        self.assertEqual(snapshot(config.APP_DIR), self.before)


class SettingsMigrationTest(unittest.TestCase):
    def test_old_settings_move_to_config_json(self):
        with tempfile.TemporaryDirectory() as tmp, temp_rootline(Path(tmp), with_data_root=False):
            old = Path(tmp) / "serial_settings.json"
            old.write_text(json.dumps({"port": "COM7", "baud": 9600, "capture_dir": "D:\\caps"}), encoding="utf-8")
            with mock.patch.object(config, "OLD_SETTINGS_FILE", old):
                from serial_dbg import settings
                s = settings.load()
            self.assertEqual((s.port, s.baud), ("COM7", 9600))
            self.assertEqual(rl_config.tool_settings("SERIAL")["port"], "COM7")
            self.assertFalse(old.exists())


if __name__ == "__main__":
    unittest.main()
