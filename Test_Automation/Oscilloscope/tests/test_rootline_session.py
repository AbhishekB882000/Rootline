"""In the app, every Oscilloscope session is a Rootline session in the data folder [A1-001, A1-002, D5]."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from helpers import make_info
from rootline_common import config as rl_config
from rootline_common import session as rl_session
from rootline_common.errors import DataRootNotSet
from rootline_common.testing import sessions, snapshot, temp_rootline

from oscilloscope import paths
from oscilloscope.models.session import EventCategory, EventLevel, SessionOrigin, SessionStatus
from oscilloscope.session_logger.session_manager import SessionManager
from oscilloscope.session_logger.store import SessionStore


class RootlineStore(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.ctx = temp_rootline(Path(self.tmp.name))
        self.cfg, self.root = self.ctx.__enter__()
        self.before = snapshot(paths.APP_DIR)
        self.store = SessionStore(rootline=True)
        self.manager = SessionManager(self.store, operator="Tester")
        self.opened = []

    def tearDown(self) -> None:
        for s in self.opened:
            if s.is_open:
                s._conn.close()
                s._conn = None
        self.ctx.__exit__(None, None, None)
        self.tmp.cleanup()

    def doc(self, folder: Path) -> dict:
        return json.loads((folder / "session.json").read_text(encoding="utf-8"))

    def test_session_folder_name_index_and_completion(self) -> None:
        s = self.manager.start(make_info(serial="CN123", model="DSOX1204G"))
        self.opened.append(s)
        [d] = sessions(self.root, "SCOPE")
        self.assertEqual(s.folder, d)
        self.assertTrue(d.name.startswith("SCOPE_DSOX1204G-CN123_") and "_UTC" in d.name, d.name)
        self.assertTrue((d / "session.db").is_file() and (d / "waveforms").is_dir())
        self.assertEqual(self.doc(d)["notes"]["sessionId"], s.session_id)
        self.assertEqual(self.store.session_ids(), [s.session_id])         # found by its OSC ID

        reports = self.manager.finish(SessionStatus.COMPLETED)
        self.assertEqual(reports["pdf"].parent.parent, d)                  # reports inside the session
        self.assertEqual(self.doc(d)["status"], "completed")
        [entry] = rl_session.read_index(self.root)
        self.assertEqual((entry["stem"], entry["status"]), (d.name, "completed"))
        with self.store.open_readonly(s.session_id) as r:
            self.assertEqual(r.session()["status"], "COMPLETED")
        self.assertEqual(snapshot(paths.APP_DIR), self.before)

    def test_stopped_is_aborted_and_simulated_device_is_sim(self) -> None:
        s = self.manager.start(make_info(simulated=True))
        self.opened.append(s)
        self.assertIn("SCOPE_SIM_", s.folder.name)
        s.close(SessionStatus.STOPPED)
        doc = self.doc(s.folder)
        self.assertEqual((doc["status"], doc["summary"]["reason"]), ("aborted", "stopped before the end"))

    def test_crash_recovery_also_ends_session_json(self) -> None:
        s = self.store.create(operator="T", app_version="a", module_version="m", origin=SessionOrigin.HARDWARE,
                              device="X-1")
        s.set_status(SessionStatus.RUNNING)
        s.record_event(EventLevel.INFO, EventCategory.TEST_START, "CP-003 started")
        self.opened.append(s)
        later = SessionStore(rootline=True)                       # the next app start
        self.assertEqual(later.incomplete(), [s.session_id])
        later.recover(s.session_id)
        doc = self.doc(s.folder)
        self.assertEqual(doc["status"], "aborted")
        self.assertIn("recovered", doc["summary"]["reason"])
        self.assertEqual(later.incomplete(), [])

    def test_no_data_folder_writes_nothing(self) -> None:
        rl_config.save({**rl_config.load(), "dataRoot": None})
        self.assertIsNone(self.store.root)
        self.assertEqual(self.store.session_ids(), [])
        with self.assertRaises(DataRootNotSet):
            self.store.create(operator="T", app_version="a", module_version="m", origin=SessionOrigin.HARDWARE)
        self.assertEqual(snapshot(paths.APP_DIR), self.before)


class SettingsMove(unittest.TestCase):
    def test_old_settings_file_moves_to_appdata_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, temp_rootline(Path(tmp), with_data_root=False) as (cfg, _):
            old = Path(tmp) / "oscilloscope_settings.json"
            old.write_text('{"sessions": {"operator": "A"}}', encoding="utf-8")
            original = paths.OLD_SETTINGS_FILE
            paths.OLD_SETTINGS_FILE = old
            try:
                target = paths.settings_file()
            finally:
                paths.OLD_SETTINGS_FILE = original
            self.assertEqual(target, cfg / "SCOPE" / "oscilloscope_settings.json")
            self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["sessions"]["operator"], "A")
            self.assertFalse(old.exists())
            self.assertTrue(old.with_name(old.name + ".migrated").exists())


if __name__ == "__main__":
    unittest.main()
