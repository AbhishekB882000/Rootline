"""BLE Command Function window, offscreen (spec Section 10, items 1, 2, 3, 5, 6, 7 and 8)."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox, QPushButton  # noqa: E402

from ble_ate.command_function import codec, registry  # noqa: E402
from ble_ate.command_function.ui.buttons import CommandButton  # noqa: E402
from ble_ate.command_function.ui.window import BleCommandWindow  # noqa: E402
from ble_ate.models import ConnectionState  # noqa: E402

APP = QApplication.instance() or QApplication([])
REG = registry.load()


class FakeController(QObject):
    """The signals and calls of BleController the window uses."""
    rx_received = Signal(object, str)
    io_error = Signal(str)
    connection_state_changed = Signal(object, str)

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[bytes] = []
        self.connects: list[str] = []

    def send(self, data: bytes) -> None:
        self.sent.append(bytes(data))

    def connect_device(self, address: str) -> None:
        self.connects.append(address)


class WindowTest(unittest.TestCase):
    def setUp(self) -> None:
        self.controller = FakeController()
        self.blocker = ""
        self.window = BleCommandWindow(self.controller, lambda: self.blocker)
        self.window.show()
        APP.processEvents()
        self.dialogs: list[str] = []
        self._exec = QMessageBox.exec
        QMessageBox.exec = lambda box: (self.dialogs.append(box.text()), QMessageBox.StandardButton.No)[1]

    def tearDown(self) -> None:
        QMessageBox.exec = self._exec
        self.window.close()
        self.window.deleteLater()
        APP.processEvents()

    def connect(self) -> None:
        self.controller.connection_state_changed.emit(ConnectionState.CONNECTED, "AA:BB:CC:DD:EE:FF")
        APP.processEvents()

    def buttons(self) -> list[CommandButton]:
        return self.window.findChildren(CommandButton)

    def open(self, cid: str):
        self.window._open_command(REG.by_id(cid))
        APP.processEvents()
        return self.window.detail


class Layout(WindowTest):
    def test_one_button_per_record_from_the_registry(self) -> None:
        buttons = self.buttons()
        self.assertEqual(len(buttons), 231)
        self.assertEqual(sorted(b.command.id for b in buttons), sorted(c.id for c in REG.commands))
        self.assertTrue(all(b.command is REG.by_id(b.command.id) or b.command.id == REG.by_id(b.command.id).id
                            for b in buttons))

    def test_twenty_sections_in_order(self) -> None:
        sections = self.window._sections
        self.assertEqual([s.category.id for s in sections], [f"G{n:02d}" for n in range(1, 21)])
        # one G01 command is other-model, hidden by default: the header says so
        # ('&&' in the button text shows as one '&'; the tooltip holds the plain title)
        self.assertEqual(sections[0]._toggle.text(), "1. Device Identification && Version Information (9 of 10)")
        self.assertEqual(sections[0]._toggle.toolTip(), "Device Identification & Version Information (9 of 10)")
        self.window._show_other.setChecked(True)
        self.assertEqual(sections[0]._toggle.toolTip(), "Device Identification & Version Information (10)")

    def test_other_model_filter(self) -> None:
        visible = lambda: [b for b in self.buttons() if not b.isHidden()]  # noqa: E731
        self.assertEqual(len(visible()), 201)
        self.window._show_other.setChecked(True)
        self.assertEqual(len(visible()), 231)
        other = [b for b in self.buttons() if b.command.other_model]
        self.assertEqual(len(other), 30)
        self.assertTrue(all(not b.isEnabled() and b.toolTip() == "Not in SpinAir LC firmware" for b in other))
        self.window._advanced.setChecked(True)
        self.assertTrue(all(b.isEnabled() for b in other))

    def test_search(self) -> None:
        self.window._search.setText("track model")
        visible = [b.command.id for b in self.buttons() if not b.isHidden()]
        self.assertEqual(visible, ["0x95 (D3 0x00)", "0x95 (D3 0x02)", "0x95 (D3 0x04)"])

    def test_every_command_opens_after_another(self) -> None:
        # 0xE5 / 0xE6 crashed: their text SET synced the previous page's (deleted) raw editor
        self.window._show_other.setChecked(True)
        for cid in ("0x10", "0xE5", "0x0A", "0xE6", "0xE6"):
            panel = self.open(cid)
            self.assertEqual(panel.raw_frame()[2], REG.by_id(cid).code, cid)
        for command in REG.commands:
            panel = self.open(command.id)
            self.assertEqual(panel.raw_frame()[2], command.code, command.id)

    def test_nothing_sent_on_open(self) -> None:
        self.connect()
        self.window.open_window()
        APP.processEvents()
        self.assertEqual(self.controller.sent, [])


class Controls(WindowTest):
    def state(self, panel) -> dict[str, bool | None]:
        return {name: (None if getattr(panel, f"_{name}_btn") is None else getattr(panel, f"_{name}_btn").isEnabled())
                for name in ("get", "set", "verify", "send", "raw")}

    def test_offline_everything_disabled(self) -> None:
        panel = self.open("0x10")
        self.assertEqual(self.state(panel), {"get": False, "set": False, "verify": False, "send": None, "raw": False})

    def test_ro(self) -> None:
        self.connect()
        self.assertEqual(self.state(self.open("0x0A")),
                         {"get": True, "set": None, "verify": None, "send": None, "raw": True})

    def test_rw(self) -> None:
        self.connect()
        self.assertEqual(self.state(self.open("0x10")),
                         {"get": True, "set": True, "verify": True, "send": None, "raw": True})

    def test_wo_action(self) -> None:
        self.connect()
        self.assertEqual(self.state(self.open("0x3B")),
                         {"get": None, "set": None, "verify": None, "send": True, "raw": True})

    def test_undefined_needs_advanced_for_set(self) -> None:
        self.connect()
        panel = self.open("0x06")
        self.assertEqual(self.state(panel), {"get": True, "set": False, "verify": False, "send": None, "raw": True})
        self.assertTrue(any("Access not defined in command sheet" in w.text()
                            for w in panel.findChildren(type(panel._result))))
        self.window._advanced.setChecked(True)
        self.assertEqual(self.state(panel)["set"], True)

    def test_echo_only_enabled_with_banner(self) -> None:
        self.connect()
        panel = self.open("0x44")
        self.assertEqual(self.state(panel), {"get": True, "set": True, "verify": True, "send": None, "raw": True})
        self.assertTrue(any("Echo only" in w.text() for w in panel.findChildren(type(panel._result))))

    def test_other_model_raw_only_with_advanced(self) -> None:
        self.connect()
        panel = self.open("0x83")
        self.assertEqual(self.state(panel), {"get": False, "set": False, "verify": False, "send": None, "raw": False})
        self.window._advanced.setChecked(True)
        self.assertEqual(self.state(panel)["raw"], True)
        self.assertEqual(self.state(panel)["get"], False)

    def test_blocked_by_the_terminal(self) -> None:
        self.connect()
        self.blocker = "A terminal command is waiting for its response."
        panel = self.open("0x10")
        self.assertFalse(panel._get_btn.isEnabled())


class RawFrame(WindowTest):
    def test_set_sends_the_bytes_the_editor_shows(self) -> None:
        self.connect()
        panel = self.open("0x10")
        value = next(e for e in panel.findChildren(QLineEdit) if e.placeholderText().startswith("value"))
        value.setText("265.5")
        value.textEdited.emit("265.5")
        shown = panel.raw_frame()
        self.assertEqual(shown, codec.build_frame(0x10, 0x01, codec.encode_float32(265.5)))
        panel._set_btn.click()
        self.assertEqual(self.controller.sent[-1], shown)

    def test_get_and_send_raw(self) -> None:
        self.connect()
        panel = self.open("0x0A")
        panel._get_btn.click()
        self.assertEqual(self.controller.sent[-1], panel.raw_frame())
        self.assertEqual(panel.raw_frame(), bytes.fromhex("10AC0A0000000000"))
        self.window.service.cancel()
        for edit, value in zip(panel._raw.edits, "10 AC 0A 00 00 00 00 07".split()):
            edit.setText(value)
        panel._raw_btn.click()
        # the configured 100 ms frame gap after the GET holds the frame back briefly
        for _ in range(100):
            if self.controller.sent[-1][7] == 0x07:
                break
            QTest.qWait(20)
        self.assertEqual(self.controller.sent[-1], bytes.fromhex("10AC0A0000000007"), panel._result.text())


class Confirmations(WindowTest):
    SECTION_9 = {"0x3B", "0x53", "0x41", "0x88", "0x98", "0xD7", "0x80", "0xCA", "0x32", "0x33", "0xD6", "0x3D",
                 "0x5B", "0x4B", "0x3A", "0xAC", "0x85", "0xE0", "0xDE"}

    def test_every_flagged_command_asks_first(self) -> None:
        self.connect()
        flagged = [c for c in REG.commands if c.confirm_before_send]
        self.assertTrue(self.SECTION_9 <= {c.id for c in flagged})
        for command in flagged:
            frame = codec.build_frame(command.code, (command.set_options or command.get_options)[0].value)
            before = len(self.dialogs)
            self.assertEqual(self.window.run_send(command, "ACTION", [frame]), "Cancelled.", command.id)
            self.assertEqual(len(self.dialogs), before + 1, command.id)
        self.assertEqual(self.controller.sent, [])

    def test_raw_frame_of_a_flagged_command_asks_too(self) -> None:
        self.connect()
        self.assertEqual(self.window.run_raw(bytes.fromhex("10AC3B0100000000")), "Cancelled.")
        self.assertEqual(len(self.dialogs), 1)

    def test_plain_set_does_not_ask(self) -> None:
        self.connect()
        frame = codec.build_frame(0x10, 0x01, codec.encode_float32(265.0))
        self.assertEqual(self.window.run_send(REG.by_id("0x10"), "SET", [frame]), "")
        self.assertEqual(self.dialogs, [])
        self.assertEqual(self.controller.sent, [frame])


class MainWindowButton(unittest.TestCase):
    """The header now has BLE_APP (built on this package's service) instead of BLE Command Function."""

    def test_only_the_ble_and_firmware_buttons(self) -> None:
        from ble_ate.ble_controller import BleController
        from ble_ate.ui.main_window import MainWindow
        controller = BleController()
        try:
            main = MainWindow(controller)
            texts = [b.text() for b in main.findChildren(QPushButton) if b.property("variant") == "header"]
            self.assertEqual(texts, ["⇪  Software Update", "⇪  Software No Ack", "⟳  Firmware Brownout",
                                     "⟳  Brownout No Ack", "BLE_APP", "ⓘ  Info"])
            main._shut_down = True
            main.close()
        finally:
            controller.shutdown()

    def test_button_exists_and_opens_the_window(self) -> None:
        from ble_ate.ble_controller import BleController
        from ble_ate.ui.main_window import MainWindow
        controller = BleController()
        try:
            main = MainWindow(controller)
            buttons = [b for b in main.findChildren(QPushButton) if b.text() == "BLE_APP"]
            self.assertEqual(len(buttons), 1)
            buttons[0].click()
            APP.processEvents()
            self.assertTrue(main._ble_app.isVisible())
            self.assertEqual(main._ble_app._nav.count(), 19)
            main._ble_app.close()
            main._shut_down = True
            main.close()
        finally:
            controller.shutdown()

    def test_terminal_waits_while_the_window_is_busy(self) -> None:
        from ble_ate.ble_controller import BleController
        from ble_ate.ui.main_window import MainWindow
        controller = BleController()
        sent: list[bytes] = []
        controller.send = sent.append                    # nothing reaches a radio
        try:
            main = MainWindow(controller)
            service = main._ble_app.service
            terminal = main._terminal
            notes: list[str] = []
            terminal.append_error = notes.append
            service.title = "GET 0x0A"
            service._set_state("busy")
            self.assertTrue(terminal._busy)
            self.assertIn("BLE_APP is busy (GET 0x0A)", terminal._busy_reason)
            main._send_terminal(b"\x10\xAC\x52\x00")
            main._run_frame(bytes.fromhex("10AC5200"))
            main._run_get(main._commands[0])
            self.assertEqual(sent, [])
            self.assertFalse(main._runner.busy)
            self.assertEqual(len(notes), 3)
            # a reconnect clears the terminal's own flag; the lock is applied again
            main._on_connection_state_changed(ConnectionState.RECONNECTING, "AA:BB:CC:DD:EE:FF")
            self.assertTrue(terminal._busy)
            service._set_state("waiting_reconnect")
            self.assertIn("reconnect", terminal._busy_reason)
            service._set_state("idle")
            self.assertFalse(terminal._busy)
            main._send_terminal(b"\x10\xAC\x52\x00")
            self.assertEqual(sent, [b"\x10\xAC\x52\x00"])
            main._shut_down = True
            main.close()
        finally:
            controller.shutdown()


if __name__ == "__main__":
    unittest.main()
