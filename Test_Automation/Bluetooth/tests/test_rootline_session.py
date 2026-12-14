"""Bluetooth ATE and the Rootline data folder [A1-001, A1-002, A3-001, A3-006].

Every test runs against a private config folder and data root (rootline_common.testing):
the real %APPDATA%\\Rootline and the program folder are never touched.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from rootline_common import config as rl_config  # noqa: E402
from rootline_common import testing  # noqa: E402

from ble_ate import config, rootline  # noqa: E402
from ble_ate.brownout.model import FirmwareStep  # noqa: E402
from ble_ate.brownout.runner import BrownoutRunner  # noqa: E402
from ble_ate.commands.store import CommandStore, default_commands  # noqa: E402
from ble_ate.firmware import FirmwareImage  # noqa: E402
from ble_ate.models import ConnectionState  # noqa: E402

APP = QApplication.instance() or QApplication([])
INSTALL_DATA = config.APP_DIR / "data"


class FakeController(QObject):
    connection_state_changed = Signal(object, str)
    update_finished = Signal(bool, str)
    update_progress = Signal(int, int)
    update_packet = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.updates = 0

    def start_update(self, data: bytes, **_kwargs) -> None:
        self.updates += 1

    def cancel_update(self) -> None:
        pass

    def connect_device(self, _address: str) -> None:
        pass


class FakeCommands(QObject):
    finished = Signal(object)
    busy = False

    def execute(self, _command, _function) -> bool:
        return True        # a reply never comes: the runner waits for the version


def image(name: str = "fw.bin") -> FirmwareImage:
    data = bytes(range(64))
    return FirmwareImage(Path(name), data, _dt.datetime(2026, 1, 1, tzinfo=_dt.timezone.utc),
                         zlib.crc32(data), "0" * 64)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._install_before = testing.snapshot(INSTALL_DATA) if INSTALL_DATA.is_dir() else {}
        ctx = testing.temp_rootline(self._tmp.name)
        self.cfg, self.root = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)

    def tearDown(self) -> None:
        after = testing.snapshot(INSTALL_DATA) if INSTALL_DATA.is_dir() else {}
        self.assertEqual(self._install_before, after, "the program folder was written to")

    def sessions(self) -> list[Path]:
        return testing.sessions(self.root, rootline.CODE)

    @staticmethod
    def meta(folder: Path) -> dict:
        return json.loads((folder / "session.json").read_text(encoding="utf-8"))


class BrownoutSessions(Base):
    def make_runner(self, definitions) -> tuple[BrownoutRunner, FakeController]:
        controller = FakeController()
        runner = BrownoutRunner(controller, FakeCommands(), lambda: definitions)
        controller.connection_state_changed.emit(ConnectionState.CONNECTED, "AA:BB:CC:DD:EE:FF")
        return runner, controller

    def start(self, runner: BrownoutRunner):
        session = rootline.start_session(None, rootline.device_label("AA:BB:CC:DD:EE:FF"), ask=False)
        self.assertIsNotNone(session)
        steps = [FirmwareStep(image(), "1.0.0")]
        self.assertTrue(runner.can_start(steps, 1))
        self.assertTrue(runner.start(steps, 1, "AA:BB:CC:DD:EE:FF", "EVAC (AA:BB:CC:DD:EE:FF)", session))
        return session

    def test_stop_ends_the_session_aborted_with_trace_and_report_inside(self) -> None:
        runner, _ = self.make_runner(default_commands())
        session = self.start(runner)
        runner.stop()
        self.assertTrue(session.finished)
        [folder] = self.sessions()
        self.assertEqual(folder, session.dir)
        self.assertEqual(self.meta(folder)["status"], "aborted")
        names = {p.name for p in folder.iterdir()}
        self.assertIn(f"{session.stem}_trace.log", names)
        self.assertIn(f"{session.stem}_report.pdf", names)
        self.assertEqual(runner.report_path, folder / f"{session.stem}_report.pdf")
        trace = (folder / f"{session.stem}_trace.log").read_text(encoding="utf-8")
        self.assertIn("stopped by the operator", trace)

    def test_a_fatal_error_ends_the_session_failed(self) -> None:
        runner, _ = self.make_runner([])          # no Software Version command: cannot verify
        session = self.start(runner)
        self.assertTrue(session.finished)
        self.assertEqual(self.meta(session.dir)["status"], "failed")

    def test_the_session_is_named_after_the_charger(self) -> None:
        runner, _ = self.make_runner(default_commands())
        session = self.start(runner)
        runner.stop()
        self.assertIn("AA-BB-CC-DD-EE-FF", session.dir.name)
        self.assertTrue(session.dir.name.startswith(f"{rootline.CODE}_"))


class Exports(Base):
    def test_an_export_is_a_short_session_holding_the_file(self) -> None:
        path = rootline.export_into_session(None, "AA:BB", "command_log", ".csv",
                                            lambda p: p.open("a", encoding="utf-8").close(), ask=False)
        [folder] = self.sessions()
        self.assertEqual(path.parent, folder)
        self.assertTrue(path.name.endswith("_command_log.csv"))
        self.assertEqual(self.meta(folder)["status"], "completed")

    def test_two_exports_never_overwrite_each_other(self) -> None:
        paths = [rootline.export_into_session(None, "AA:BB", "config_snapshot", ".json",
                                              lambda p: p.write_bytes(b"{}"), ask=False) for _ in range(2)]
        self.assertNotEqual(paths[0], paths[1])
        self.assertTrue(all(p.exists() for p in paths))

    def test_a_write_error_ends_the_session_failed_and_is_raised(self) -> None:
        def broken(_path: Path) -> None:
            raise OSError("disk full")

        with self.assertRaises(OSError):
            rootline.export_into_session(None, "AA:BB", "command_log", ".csv", broken, ask=False)
        [folder] = self.sessions()
        self.assertEqual(self.meta(folder)["status"], "failed")

    def test_open_sessions_are_aborted_when_the_app_is_stopped(self) -> None:
        session = rootline.start_session(None, "AA:BB", ask=False)
        rootline.abort_open_sessions("stopped from Rootline")
        self.assertEqual(self.meta(session.dir)["status"], "aborted")


class NoDataRoot(unittest.TestCase):
    def test_nothing_is_started_or_saved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, testing.temp_rootline(tmp, with_data_root=False):
            with mock.patch.object(rootline, "_warn") as warn:
                self.assertIsNone(rootline.start_session(None, "AA:BB", ask=False))
                written: list[Path] = []
                self.assertIsNone(rootline.export_into_session(None, "AA:BB", "command_log", ".csv",
                                                               written.append, ask=False))
            self.assertEqual(written, [])
            self.assertEqual(warn.call_count, 2)


class UserFiles(Base):
    def test_commands_are_read_from_the_shipped_list_and_saved_in_the_user_folder(self) -> None:
        shipped = Path(self._tmp.name) / "shipped.json"
        shipped.write_text(json.dumps({"version": 1, "commands": [c.to_dict() for c in default_commands()]}),
                           encoding="utf-8")
        before = shipped.read_bytes()
        store = CommandStore(rootline.commands_file(), default=shipped)
        self.assertEqual(rootline.commands_file().parent, self.cfg / rootline.CODE)
        loaded = store.load().commands
        store.save(loaded[:1])
        self.assertTrue(rootline.commands_file().exists())
        self.assertEqual(shipped.read_bytes(), before)
        self.assertEqual(len(store.load().commands), 1)

    def test_old_brownout_settings_move_into_config(self) -> None:
        old = Path(self._tmp.name) / "old data"
        old.mkdir()
        (old / "brownout.json").write_text(json.dumps({"cycles": 7}), encoding="utf-8")
        with mock.patch.object(rootline, "OLD_DATA_DIR", old):
            rootline.move_out_of_install_folder()
            rootline.move_out_of_install_folder()          # once only
        self.assertEqual(rootline.load_settings("brownout"), {"cycles": 7})
        self.assertIsNone(rootline.load_settings("brownout_no_ack"))
        self.assertFalse((old / "brownout.json").exists())
        self.assertTrue(any(p.name.startswith("brownout.json") for p in old.iterdir()))

    def test_settings_round_trip_through_config(self) -> None:
        self.assertTrue(rootline.save_settings("brownout_no_ack", {"gap": 40}))
        self.assertEqual(rl_config.tool_settings(rootline.CODE)["brownout_no_ack"], {"gap": 40})


if __name__ == "__main__":
    unittest.main()
