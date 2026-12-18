"""Combined Software Update (each file sent with the mechanism its "Supports ACK" box says) and
Firmware Brownout No Ack (every file by mode 0).

Every test runs against a private config folder and data root (rootline_common.testing):
the real %APPDATA%\\Rootline and the program folder are never touched.
"""
from __future__ import annotations

import datetime as _dt
import os
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from rootline_common import testing  # noqa: E402

from ble_ate import config, rootline  # noqa: E402
from ble_ate.brownout.model import BrownoutState, FirmwareStep  # noqa: E402
from ble_ate.brownout.runner_combined import CombinedUpdateRunner  # noqa: E402
from ble_ate.brownout.runner_no_ack import NoAckBrownoutRunner  # noqa: E402
from ble_ate.commands.store import default_commands  # noqa: E402
from ble_ate.firmware import FirmwareImage  # noqa: E402
from ble_ate.models import ConnectionState  # noqa: E402
from ble_ate.ota import trace  # noqa: E402
from ble_ate.ota.protocol import pad_image  # noqa: E402
from ble_ate.ota.trace import PacketEvent  # noqa: E402

APP = QApplication.instance() or QApplication([])
INSTALL_DATA = config.APP_DIR / "data"
ADDRESS = "AA:BB:CC:DD:EE:FF"
DATA = bytes(range(63))  # not a multiple of 4: mode 1 pads it, mode 0 sends it as it is


class FakeController(QObject):
    connection_state_changed = Signal(object, str)
    update_finished = Signal(bool, str)
    update_progress = Signal(int, int)
    update_packet = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple] = []

    def start_update(self, data: bytes, **kwargs) -> None:
        self.calls.append(("ack", data, kwargs.get("gap_s")))

    def start_update_no_ack(self, data: bytes, gap_s: float = 0.0) -> None:
        self.calls.append(("no_ack", data, gap_s))

    def cancel_update(self) -> None:
        pass

    def connect_device(self, _address: str) -> None:
        pass


class FakeCommands(QObject):
    finished = Signal(object)
    busy = False

    def execute(self, _command, _function) -> bool:
        return True  # the test answers with reply()


def image(name: str) -> FirmwareImage:
    return FirmwareImage(Path(name), DATA, _dt.datetime(2026, 1, 1, tzinfo=_dt.timezone.utc),
                         zlib.crc32(DATA), "0" * 64)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._install_before = testing.snapshot(INSTALL_DATA) if INSTALL_DATA.is_dir() else {}
        ctx = testing.temp_rootline(self._tmp.name)
        ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        for name, value in (("OTA_VERIFY_DELAY_S", 0.0), ("BROWNOUT_STEP_DELAY_S", 0.0),
                            ("BROWNOUT_RETRY_DELAY_S", 0.0)):
            patcher = mock.patch.object(config, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        after = testing.snapshot(INSTALL_DATA) if INSTALL_DATA.is_dir() else {}
        self.assertEqual(self._install_before, after, "the program folder was written to")


class RunnerTest(Base):
    def make(self, cls=CombinedUpdateRunner) -> tuple[CombinedUpdateRunner, FakeController, FakeCommands]:
        controller, commands = FakeController(), FakeCommands()
        runner = cls(controller, commands, default_commands)
        controller.connection_state_changed.emit(ConnectionState.CONNECTED, ADDRESS)
        return runner, controller, commands

    def start(self, runner: CombinedUpdateRunner, steps: list[FirmwareStep]) -> None:
        session = rootline.start_session(None, rootline.device_label(ADDRESS), ask=False)
        self.assertIsNotNone(session)
        self.assertTrue(runner.start(steps, 1, ADDRESS, "EVAC", session))

    @staticmethod
    def reply(commands: FakeCommands, version: str) -> None:
        commands.finished.emit(SimpleNamespace(ok=True, value=version, summary=lambda: version))
        QTest.qWait(20)

    @staticmethod
    def reboot(controller: FakeController) -> None:
        controller.update_finished.emit(True, "sent")
        controller.connection_state_changed.emit(ConnectionState.DISCONNECTED, ADDRESS)
        controller.connection_state_changed.emit(ConnectionState.CONNECTED, ADDRESS)
        QTest.qWait(20)

    def test_each_file_goes_with_its_own_mechanism_and_gap(self) -> None:
        runner, controller, commands = self.make()
        runner.gap_ms, runner.no_ack_gap_ms = 40, 20
        self.start(runner, [FirmwareStep(image("a.bin"), "1.0", ack=True, name="Main"),
                            FirmwareStep(image("b.bin"), "2.0", ack=False, name="Comm")])
        self.reply(commands, "0.9")                       # current version
        self.assertEqual(controller.calls, [("ack", pad_image(DATA, config.OTA_PAD_TO), 0.04)])
        self.reboot(controller)
        self.reply(commands, "1.0")                       # FW 1 verified
        self.assertEqual(controller.calls[1], ("no_ack", DATA, 0.02))
        self.reboot(controller)
        self.reply(commands, "2.0")
        self.assertEqual(runner.state, BrownoutState.COMPLETED)
        report = runner.report()
        self.assertEqual(report.overall_result, "PASS")
        self.assertEqual([(s.ack, s.name) for s in report.steps], [(True, "Main"), (False, "Comm")])

    def test_the_order_is_never_rotated(self) -> None:
        runner, controller, commands = self.make()
        self.start(runner, [FirmwareStep(image("a.bin"), "1.0", ack=False),
                            FirmwareStep(image("b.bin"), "2.0", ack=True)])
        self.reply(commands, "1.0")                       # the charger already runs FW 1's version
        self.assertEqual(controller.calls[0][0], "no_ack")
        self.assertTrue(any("already runs 1.0" in e.message for e in runner.report().events))
        runner.stop()

    def test_a_no_ack_crc_refusal_is_a_fail_not_retried(self) -> None:
        runner, controller, commands = self.make()
        self.start(runner, [FirmwareStep(image("a.bin"), "1.0", ack=False)])
        self.reply(commands, "0.9")
        controller.update_packet.emit(PacketEvent(trace.FAIL, "END", note="END: EE EE: the charger refused"))
        controller.update_finished.emit(False, "FAIL_EE: EE EE")
        QTest.qWait(20)
        self.assertEqual(len(controller.calls), 1)        # not sent again
        [entry] = runner.report().history
        self.assertFalse(entry.passed)
        self.assertEqual(entry.retries, 0)


    def test_brownout_no_ack_sends_every_file_by_mode_0_and_rotates(self) -> None:
        runner, controller, commands = self.make(NoAckBrownoutRunner)
        runner.gap_ms = 5
        self.start(runner, [FirmwareStep(image("a.bin"), "1.0"), FirmwareStep(image("b.bin"), "2.0")])
        self.reply(commands, "1.0")                       # at FW 1 already: the brownout starts at FW 2
        self.assertEqual(controller.calls, [("no_ack", DATA, 0.005)])
        self.assertEqual(runner.report().start_fw_index, 1)
        self.reboot(controller)
        self.reply(commands, "2.0")
        self.assertEqual(controller.calls[1], ("no_ack", DATA, 0.005))
        runner.stop()

    def test_brownout_no_ack_crc_refusal_is_a_fail_not_retried(self) -> None:
        runner, controller, commands = self.make(NoAckBrownoutRunner)
        self.start(runner, [FirmwareStep(image("a.bin"), "1.0")])
        self.reply(commands, "0.9")
        controller.update_packet.emit(PacketEvent(trace.FAIL, "END", note="END: EE EE: the charger refused"))
        controller.update_finished.emit(False, "FAIL_EE: EE EE")
        QTest.qWait(20)
        self.assertEqual(len(controller.calls), 1)
        self.assertEqual(runner.report().overall_result, "FAIL")


class DialogTest(Base):
    def test_brownout_no_ack_window_defaults_to_0_ms_and_keeps_its_own_settings(self) -> None:
        from ble_ate.ui.no_ack_brownout_dialog import NoAckBrownoutDialog

        runner = NoAckBrownoutRunner(FakeController(), FakeCommands(), default_commands)
        dialog = NoAckBrownoutDialog(runner)
        self.assertEqual(dialog._gap.value(), 0)
        self.assertGreater(dialog._estimated_kb_per_s(), 6)
        dialog._cycles.setValue(7)
        dialog._gap.setValue(10)
        dialog._configure_runner()
        self.assertEqual(runner.gap_ms, 10)
        saved = rootline.load_settings("brownout_no_ack")
        self.assertEqual((saved["cycles"], saved["gap_ms"]), (7, 10))
        self.assertIsNone(rootline.load_settings("brownout"))
        dialog.close()

    def test_name_and_ack_are_saved_and_loaded(self) -> None:
        from ble_ate.ui.combined_dialog import CombinedUpdateDialog

        fw = Path(self._tmp.name) / "fw.bin"
        fw.write_bytes(DATA)
        runner = CombinedUpdateRunner(FakeController(), FakeCommands(), default_commands)
        dialog = CombinedUpdateDialog(runner)
        self.assertEqual(len(dialog._rows), 2)
        self.assertTrue(all(row.ack for row in dialog._rows))  # new rows default to ACK
        row = dialog._rows[1]
        row._set_file(str(fw), quiet=True)
        row._name.setText("Comm board")
        row._version.setText("2.0")
        row._ack.setChecked(False)
        dialog._no_ack_gap.setValue(15)
        saved = rootline.load_settings("combined_update")
        self.assertEqual(saved["firmware"][1]["name"], "Comm board")
        self.assertFalse(saved["firmware"][1]["ack"])
        self.assertEqual(saved["no_ack_gap_ms"], 15)
        self.assertIn("No-ACK (mode 0)", row._ack.text())
        dialog.close()

        again = CombinedUpdateDialog(CombinedUpdateRunner(FakeController(), FakeCommands(), default_commands))
        step = again._rows[1].step()
        self.assertIsNotNone(step)
        self.assertEqual((step.name, step.ack, step.expected_version), ("Comm board", False, "2.0"))
        self.assertEqual(again._no_ack_gap.value(), 15)
        again._configure_runner()
        self.assertEqual(again._runner.no_ack_gap_ms, 15)
        again.close()
        self.assertIsNone(rootline.load_settings("brownout"))  # the brownout's settings are separate


if __name__ == "__main__":
    unittest.main()
