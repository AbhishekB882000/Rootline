"""Main window: device list on the left, TX/RX terminal on the right.

Connection details, GATT verification, services and the activity log live in
the Info window (header button) to keep this screen uncluttered.
"""
from __future__ import annotations

import logging
import math
import time

from PySide6.QtCore import QItemSelection, QModelIndex, Qt, QTimer, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QSpinBox,
    QSplitter,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from .. import config, rootline
from ..ble_controller import BleController
from ..brownout.model import BrownoutState
from ..brownout.runner import BrownoutRunner
from ..brownout.runner_combined import CombinedUpdateRunner
from ..brownout.runner_no_ack import NoAckBrownoutRunner
from ..commands.model import CommandDefinition
from ..commands.runner import CommandResult, CommandRunner
from ..commands.store import CommandStore
from ..ble_app.ui.window import BleAppWindow
from ..firmware import FirmwareImage, format_size
from ..ota.protocol import pad_image
from ..models import CharacteristicCheck, ConnectionState, DeviceInfo, ServiceInfo
from .brownout_dialog import BrownoutDialog
from .combined_dialog import CombinedUpdateDialog
from .no_ack_brownout_dialog import NoAckBrownoutDialog
from .commands_dialog import SetValueDialog
from .device_model import DeviceFilterProxy, DeviceTableModel
from .info_dialog import STATE_TONES, InfoDialog
from .terminal import TerminalPanel
from .no_ack_dialog import NoAckUpdateDialog
from .update_dialog import UpdateDialog
from .widgets import Banner, Card, ToneLabel, fit_to_screen, make_button, muted_label

logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    def __init__(self, controller: BleController) -> None:
        super().__init__()
        self.setWindowTitle(config.APP_NAME)
        fit_to_screen(self, 1240, 780)
        self.setMinimumSize(960, 600)

        self._controller = controller
        self._state = ConnectionState.DISCONNECTED
        self._scanning = False
        self._target: DeviceInfo | None = None  # device being connected / connected
        self._scan_deadline = 0.0
        self._reconnect_attempt = 0
        self._shut_down = False

        self._model = DeviceTableModel(self)
        self._proxy = DeviceFilterProxy(self)
        self._proxy.setSourceModel(self._model)
        self._countdown = QTimer(self)
        self._countdown.setInterval(250)
        self._countdown.timeout.connect(self._update_scan_status)
        self._info = InfoDialog(self)
        self._update = UpdateDialog(self)
        self._update.image_selected.connect(self._on_firmware_selected)
        self._update.selection_failed.connect(lambda reason: self._log("ERROR", reason))
        self._update.start_requested.connect(self._start_update)
        self._update.cancel_requested.connect(controller.cancel_update)
        self._update_no_ack = NoAckUpdateDialog(self)
        self._update_no_ack.image_selected.connect(self._on_firmware_selected)
        self._update_no_ack.selection_failed.connect(lambda reason: self._log("ERROR", reason))
        self._update_no_ack.start_requested.connect(self._start_update_no_ack)
        self._update_no_ack.cancel_requested.connect(controller.cancel_update)
        self._update_target: UpdateDialog = self._update  # the window showing the current update
        self._verify_pending = False
        self._verify_after_reconnect = False
        self._store = CommandStore(rootline.commands_file(), default=config.COMMANDS_FILE)
        loaded = self._store.load()
        self._commands: list[CommandDefinition] = loaded.commands
        self._runner = CommandRunner(controller.send, self)
        self._brownout_runner = BrownoutRunner(controller, self._runner, lambda: self._commands, self)
        self._brownout_runner.state_changed.connect(self._on_brownout_state)
        self._brownout = BrownoutDialog(self._brownout_runner, self)
        self._combined_runner = CombinedUpdateRunner(controller, self._runner, lambda: self._commands, self)
        self._combined_runner.state_changed.connect(self._on_combined_state)
        self._combined = CombinedUpdateDialog(self._combined_runner, self)
        self._brownout_no_ack_runner = NoAckBrownoutRunner(controller, self._runner, lambda: self._commands, self)
        self._brownout_no_ack_runner.state_changed.connect(self._on_brownout_no_ack_state)
        self._brownout_no_ack = NoAckBrownoutDialog(self._brownout_no_ack_runner, self)
        # Sequence automations: each owns the charger while it runs (window, runner, name).
        self._automations = ((self._brownout, self._brownout_runner, "Firmware Brownout"),
                             (self._brownout_no_ack, self._brownout_no_ack_runner, "Firmware Brownout No Ack"),
                             (self._combined, self._combined_runner, "Combined Software Update"))
        self._ble_app = BleAppWindow(controller, self._ble_app_blocker, self,
                                     open_update=self._update.open_window,
                                     open_update_no_ack=self._update_no_ack.open_window)

        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_header())

        body = QWidget()
        body.setObjectName("Body")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(16, 14, 16, 16)
        body_layout.setSpacing(12)
        self._banner = Banner()
        body_layout.addWidget(self._banner)

        self._terminal = TerminalPanel()
        self._terminal.send_requested.connect(self._send_terminal)
        self._terminal.frame_requested.connect(self._run_frame)
        self._terminal.command_bar.get_requested.connect(self._run_get)
        self._terminal.command_bar.set_requested.connect(self._run_set)
        self._terminal.set_commands(self._commands)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(12)
        split.addWidget(self._build_devices_card())
        split.addWidget(self._terminal)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 6)
        body_layout.addWidget(split, 1)
        root.addWidget(body, 1)
        self.setCentralWidget(central)

        self._wire_controller()
        self._apply_connection_state()
        self._update_scan_status()
        self._log("INFO", "Ready. Click Scan to discover nearby BLE devices.")
        self._log("INFO", f"Loaded {len(self._commands)} command(s) from {config.COMMANDS_FILE}.")
        for warning in loaded.warnings:
            self._log("WARNING", warning)
        if loaded.warnings:
            self._banner.show_message(" ".join(loaded.warnings), "warning")

    # ---- layout -------------------------------------------------------------

    def _build_header(self) -> QWidget:
        header = QFrame()
        header.setObjectName("Header")
        layout = QHBoxLayout(header)
        layout.setContentsMargins(20, 10, 20, 10)
        layout.setSpacing(12)

        logo = QLabel("BT")
        logo.setObjectName("Logo")
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = QLabel(config.APP_NAME)
        title.setObjectName("HeaderTitle")
        self._pill = ToneLabel("Pill")
        update = make_button("⇪  Software Update", "header",
                             "Software update with BLE OTA mode 1 (acked, 00 CC per packet); selects mode 1 "
                             "first on firmware 35.32.10.1 or later")
        update.clicked.connect(self._update.open_window)
        update_no_ack = make_button("⇪  Software No Ack", "header",
                                    "Software update with BLE OTA mode 0: packet number + CRC-16, NACK and "
                                    "resend (as the reference script)")
        update_no_ack.clicked.connect(self._update_no_ack.open_window)
        combined = make_button("⇉  Combined Software Update", "header",
                               "Send several software files in order; each file is marked ACK (BLE OTA mode 1) "
                               "or No-ACK (mode 0) and sent with that mechanism, then its version is verified")
        combined.clicked.connect(self._combined.open_window)
        brownout = make_button("⟳  Firmware Brownout", "header",
                               "Flash a firmware sequence for N cycles and verify each version "
                               "(BLE OTA mode 1, acked)")
        brownout.clicked.connect(self._brownout.open_window)
        brownout_no_ack = make_button("⟳  Brownout No Ack", "header",
                                      "Flash a firmware sequence for N cycles and verify each version "
                                      "(BLE OTA mode 0, no ack: NACK and resend)")
        brownout_no_ack.clicked.connect(self._brownout_no_ack.open_window)
        ble_app = make_button("BLE_APP", "header",
                              "The Engineer app's BLE commands (App_Implementation/ENGINEER_BLE_COMMANDS.md): "
                              "live parameters, settings, LAN, Wi-Fi, OCPP, RMS, alarms, RFID, logs, reset, FOTA. "
                              "Opens offline (browse only) while no charger is connected.")
        ble_app.clicked.connect(self._ble_app.open_window)
        info = make_button("ⓘ  Info", "header", "Connection details, GATT services and activity log")
        info.clicked.connect(lambda: self._info.show_tab(0))

        layout.addWidget(logo)
        layout.addWidget(title)
        layout.addStretch(1)
        layout.addWidget(self._pill)
        layout.addWidget(update)
        layout.addWidget(update_no_ack)
        layout.addWidget(combined)
        layout.addWidget(brownout)
        layout.addWidget(brownout_no_ack)
        layout.addWidget(ble_app)
        layout.addWidget(info)
        return header

    def _build_devices_card(self) -> QWidget:
        card = Card("Devices")

        self._scan_btn = make_button("Scan", "primary", "Start scanning for BLE devices")
        self._scan_btn.clicked.connect(self._start_scan)
        self._stop_btn = make_button("Stop", tooltip="Stop the current scan")
        self._stop_btn.clicked.connect(self._controller.stop_scan)
        self._duration = QSpinBox()
        self._duration.setRange(config.MIN_SCAN_TIMEOUT_S, config.MAX_SCAN_TIMEOUT_S)
        self._duration.setValue(config.DEFAULT_SCAN_TIMEOUT_S)
        self._duration.setSuffix(" s")
        self._duration.setMinimumWidth(80)
        self._duration.setToolTip(f"Scan duration ({config.MIN_SCAN_TIMEOUT_S}–{config.MAX_SCAN_TIMEOUT_S} s)")
        for widget in (self._duration, self._stop_btn, self._scan_btn):
            card.header.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)

        filters = QHBoxLayout()
        filters.setSpacing(10)
        self._filter = QLineEdit()
        self._filter.setPlaceholderText("Filter by name or address")
        self._filter.setClearButtonEnabled(True)
        self._filter.textChanged.connect(self._proxy.set_text)
        self._named_only = QCheckBox("Named only")
        self._named_only.toggled.connect(self._proxy.set_named_only)
        filters.addWidget(self._filter, 1)
        filters.addWidget(self._named_only)
        card.body.addLayout(filters)

        self._scan_progress = QProgressBar()
        self._scan_progress.setObjectName("ScanProgress")
        self._scan_progress.setRange(0, 0)
        self._scan_progress.setTextVisible(False)
        self._scan_progress.setFixedHeight(3)
        self._scan_progress.setVisible(False)
        card.body.addWidget(self._scan_progress)

        self._table = QTableView()
        self._table.setModel(self._proxy)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setAlternatingRowColors(True)
        self._table.setShowGrid(False)
        self._table.setWordWrap(False)
        self._table.setSortingEnabled(True)
        self._table.sortByColumn(DeviceTableModel.NAME, Qt.SortOrder.AscendingOrder)
        self._table.verticalHeader().setVisible(False)
        self._table.verticalHeader().setDefaultSectionSize(32)
        header = self._table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(DeviceTableModel.NAME, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(DeviceTableModel.ADDRESS, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(DeviceTableModel.RSSI, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(DeviceTableModel.RSSI, 84)
        self._table.doubleClicked.connect(self._on_row_double_clicked)
        self._table.selectionModel().selectionChanged.connect(self._on_selection_changed)
        card.body.addWidget(self._table, 1)

        for signal in (self._proxy.rowsInserted, self._proxy.rowsRemoved,
                       self._proxy.modelReset, self._proxy.layoutChanged):
            signal.connect(self._update_scan_status)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self._scan_status = muted_label()
        self._scan_status.setWordWrap(True)
        self._connect_btn = make_button("Connect", "primary", "Connect to the selected device")
        self._connect_btn.clicked.connect(self._connect_selected)
        self._disconnect_btn = make_button("Disconnect", "danger")
        self._disconnect_btn.clicked.connect(self._disconnect)
        footer.addWidget(self._scan_status, 1)
        footer.addWidget(self._connect_btn)
        footer.addWidget(self._disconnect_btn)
        card.body.addLayout(footer)
        return card

    def _wire_controller(self) -> None:
        c = self._controller
        c.log.connect(self._on_controller_log)
        c.scan_state_changed.connect(self._on_scan_state_changed)
        c.device_discovered.connect(self._model.upsert)
        c.scan_error.connect(self._on_scan_error)
        c.connection_state_changed.connect(self._on_connection_state_changed)
        c.connection_error.connect(self._on_connection_error)
        c.gatt_discovered.connect(self._on_gatt_discovered)
        c.gatt_error.connect(self._on_gatt_error)
        c.link_lost.connect(self._on_link_lost)
        c.reconnect_attempt.connect(self._on_reconnect_attempt)
        c.io_ready.connect(self._terminal.set_io)
        c.io_ready.connect(lambda *_: self._sync_terminal_busy())  # set_io re-enables sending: re-apply the lock
        c.tx_sent.connect(self._terminal.append_tx)
        c.rx_received.connect(self._terminal.append_rx)
        c.io_error.connect(self._terminal.append_error)
        # Command execution: responses and failures feed the runner.
        c.rx_received.connect(self._runner.on_rx)
        c.io_error.connect(self._runner.on_send_failed)
        self._runner.busy_changed.connect(lambda _busy: self._sync_terminal_busy())
        app_bridge = getattr(self._ble_app, "bridge", None)         # absent if the catalogue failed to load
        if app_bridge is not None:
            app_bridge.state_changed.connect(lambda _state: self._sync_terminal_busy())
        self._runner.finished.connect(self._on_command_finished)
        c.update_started.connect(self._on_update_started)
        c.update_stage.connect(self._on_update_stage)
        c.update_progress.connect(self._on_update_progress)
        c.update_packet.connect(self._on_update_packet)
        c.update_finished.connect(self._on_update_finished)

    # ---- commands -----------------------------------------------------------

    def _ble_app_busy(self) -> str:
        """Why the terminal must wait for the BLE_APP window ('' = it needn't)."""
        return self._window_busy(self._ble_app, "BLE_APP")

    @staticmethod
    def _window_busy(window: object, name: str) -> str:
        service = getattr(window, "service", None)
        if service is None or service.state == "idle":
            return ""
        if service.state == "waiting_reconnect":
            return f"{name} is waiting for the charger to reconnect after a reboot."
        return f"{name} is busy ({service.title}); wait for it to finish."

    def _sync_terminal_busy(self) -> None:
        """The terminal holds off while its own command or the BLE Command Function awaits a reply."""
        reason = self._ble_app_busy()
        if self._runner.busy:
            reason = "Wait for the current command's response."
        self._terminal.set_command_busy(bool(reason), reason)

    def _terminal_blocked(self) -> bool:
        reason = self._ble_app_busy()
        if reason:
            self._terminal.append_error(reason)
        return bool(reason)

    @Slot(object)
    def _send_terminal(self, data: bytes) -> None:
        if not self._terminal_blocked():
            self._controller.send(data)

    @Slot(object)
    def _run_get(self, command: CommandDefinition) -> None:
        if not self._terminal_blocked():
            self._runner.execute(command, command.read_function)

    @Slot(object)
    def _run_set(self, command: CommandDefinition) -> None:
        if self._terminal_blocked():
            return
        dialog = SetValueDialog(command, self)
        if dialog.exec() and dialog.payload is not None and not self._terminal_blocked():
            self._runner.execute(command, command.write_function, dialog.payload)

    @Slot(object)
    def _run_frame(self, frame: bytes) -> None:
        if self._terminal_blocked():
            return
        if not self._runner.execute_frame(frame, self._commands):
            self._terminal.append_error("A command is still waiting for its response.")

    @Slot(object)
    def _on_command_finished(self, result: CommandResult) -> None:
        self._terminal.append_result(result)
        self._log("SUCCESS" if result.ok else "ERROR", result.summary())
        if self._verify_pending:
            self._verify_pending = False
            self._update_target.set_verification(
                f"After update: {result.summary()}" if result.ok
                else f"Could not read the version after the update: {result.summary()}")

    # ---- software update ----------------------------------------------------

    @Slot(object)
    def _start_update(self, image: FirmwareImage) -> None:
        if self._runner.busy:
            self._update.on_finished(False, "A command is still waiting for its response; try again.")
            return
        self._update_target = self._update
        self._controller.start_update(self._prepare_image(image), gap_s=self._update.gap_s)

    @Slot(object)
    def _start_update_no_ack(self, image: FirmwareImage) -> None:
        if self._runner.busy:
            self._update_no_ack.on_finished(False, "A command is still waiting for its response; try again.")
            return
        self._update_target = self._update_no_ack
        # Mode 0 sends the file as it is (no FF padding): the charger pads it only for the CRC-32.
        self._log("INFO", f"Starting firmware update (Software No Ack, mode 0) with {image.path} "
                          f"(CRC32 0x{image.crc32:08X}).")
        self._controller.start_update_no_ack(image.data, gap_s=self._update_no_ack.gap_s)

    def _prepare_image(self, image: FirmwareImage) -> bytes:
        data = pad_image(image.data, config.OTA_PAD_TO)
        if len(data) != image.size:
            self._log("INFO", f"Image padded with FF from {image.size:,} to {len(data):,} bytes.")
        self._log("INFO", f"Starting firmware update with {image.path} (CRC32 0x{image.crc32:08X}).")
        return data

    @Slot(int, int)
    def _on_update_started(self, total: int, chunk: int) -> None:
        self._update_target.on_started(total, chunk)
        self._sync_update_locks()
        self._terminal.append_error(f"Firmware update started ({total:,} bytes). "
                                    "Commands are paused until it finishes.")

    @Slot(str)
    def _on_update_stage(self, stage: str) -> None:
        self._update_target.on_stage(stage)

    @Slot(int, int)
    def _on_update_progress(self, sent: int, total: int) -> None:
        self._update_target.on_progress(sent, total)

    @Slot(object)
    def _on_update_packet(self, event: object) -> None:
        self._update_target.on_packet(event)

    @Slot(bool, str)
    def _on_update_finished(self, ok: bool, message: str) -> None:
        self._update_target.on_finished(ok, message)
        self._sync_update_locks()
        self._terminal.append_error(f"Firmware update {'complete' if ok else 'failed'}: {message}")
        self._banner.show_message(f"Firmware update {'complete' if ok else 'failed'}: {message}",
                                  "success" if ok else "danger")
        if not ok or any(runner.running for _, runner, _ in self._automations):
            return  # the brownout / combined update reads and checks the version itself
        if self._update_target is self._update_no_ack:
            # 24 24 24 comes just before the charger resets, so the link may still be up here: read the
            # version once it is back.
            self._verify_after_reconnect = True
            self._update_target.set_verification(
                "Waiting for the charger to install the firmware and reconnect (about 1 minute). If it "
                "stays connected, it did not reboot: read the Software Version manually.")
            return
        if self._state is ConnectionState.CONNECTED:
            # The charger did not reboot; read the version on the current link.
            QTimer.singleShot(int(config.OTA_VERIFY_DELAY_S * 1000), self._verify_update)
        else:
            # It rebooted to install the image; read the version once it is back.
            self._verify_after_reconnect = True
            self._update_target.set_verification(
                "Waiting for the charger to install the firmware and reconnect (about 20–40 s)…")

    @Slot()
    def _verify_update(self) -> None:
        command = next((c for c in self._commands
                        if c.header.upper() == config.OTA_VERIFY_HEADER and c.readable), None)
        if command is None:
            self._update_target.set_verification(
                f"No saved command with header {config.OTA_VERIFY_HEADER} to read the version.")
            return
        if self._state is not ConnectionState.CONNECTED:
            self._update_target.set_verification("Not connected; reconnect and read the Software Version.")
            return
        self._verify_pending = self._runner.execute(command, command.read_function)
        if not self._verify_pending:
            self._update_target.set_verification("Could not request the software version; read it manually.")

    @Slot(object)
    def _on_brownout_state(self, state: BrownoutState) -> None:
        self._on_any_brownout_state(state, "Firmware Brownout", self._update)

    @Slot(object)
    def _on_brownout_no_ack_state(self, state: BrownoutState) -> None:
        self._on_any_brownout_state(state, "Firmware Brownout No Ack", self._update_no_ack)

    @Slot(object)
    def _on_combined_state(self, state: BrownoutState) -> None:
        self._on_any_brownout_state(state, "Combined Software Update", self._update)

    def _on_any_brownout_state(self, state: BrownoutState, name: str, window: UpdateDialog) -> None:
        if state.running:
            self._update_target = window
        self._sync_update_locks()
        if state in (BrownoutState.COMPLETED, BrownoutState.STOPPED, BrownoutState.FAILED):
            self._log("INFO", f"{name} {state.value.lower()}.")

    def _sync_update_locks(self) -> None:
        """Only one update or brownout can use the charger: lock the Start of all the others."""
        updates = ((self._update, "Software Update"), (self._update_no_ack, "Software No Ack"))
        brownouts = self._automations
        brownout = next((name for _, runner, name in brownouts if runner.running), None)
        update = next((name for window, name in updates if window.running), None)
        for window, name in updates:
            if brownout:
                window.set_locked(f"{brownout} is running.")
            else:
                window.set_locked(f"{update} is running." if update and update != name else None)
        for window, runner, name in brownouts:
            if runner.running:
                window.set_locked(None)
            elif brownout or update:
                window.set_locked(f"{brownout or update} is running.")
            else:
                window.set_locked(None)

    @Slot(object)
    def _on_firmware_selected(self, image: FirmwareImage) -> None:
        self._log("INFO", f"Firmware selected: {image.path} ({format_size(image.size)}, "
                          f"CRC32 0x{image.crc32:08X}).")

    # ---- user actions -------------------------------------------------------

    @Slot()
    def _start_scan(self) -> None:
        self._banner.hide()
        self._model.clear()
        self._scan_btn.setEnabled(False)  # re-enabled by scan_state_changed
        duration = self._duration.value()
        self._scan_deadline = time.monotonic() + duration
        self._controller.start_scan(float(duration))

    @Slot()
    def _connect_selected(self) -> None:
        device = self._selected_device()
        if device is None or self._state is not ConnectionState.DISCONNECTED:
            return
        self._banner.hide()
        self._target = device
        self._connect_btn.setEnabled(False)  # re-enabled by connection_state_changed
        self._controller.connect_device(device.address)

    @Slot()
    def _disconnect(self) -> None:
        self._disconnect_btn.setEnabled(False)
        self._controller.disconnect_device()

    @Slot(QModelIndex)
    def _on_row_double_clicked(self, index: QModelIndex) -> None:
        if index.isValid():
            self._connect_selected()

    @Slot(QItemSelection, QItemSelection)
    def _on_selection_changed(self, _selected: QItemSelection, _deselected: QItemSelection) -> None:
        self._refresh_controls()

    # ---- controller events --------------------------------------------------

    @Slot(str, str)
    def _on_controller_log(self, level: str, message: str) -> None:
        self._info.append_log(level, message)

    @Slot(bool)
    def _on_scan_state_changed(self, scanning: bool) -> None:
        self._scanning = scanning
        self._scan_progress.setVisible(scanning)
        if scanning:
            self._countdown.start()
        else:
            self._countdown.stop()
        self._update_scan_status()
        self._refresh_controls()

    @Slot(str)
    def _on_scan_error(self, message: str) -> None:
        self._banner.show_message(f"Scan failed: {message}", "danger")

    @Slot(object, str)
    def _on_connection_state_changed(self, state: ConnectionState, address: str) -> None:
        previous = self._state
        self._state = state
        if address and (self._target is None or self._target.address != address):
            self._target = self._model_device(address) or DeviceInfo(address=address)
        if state is ConnectionState.CONNECTED:
            self._info.set_checking()
            name = self._target.display_name if self._target else address
            self._terminal.set_session(True, f"{name} ({address})")
            if previous is ConnectionState.RECONNECTING:
                self._banner.show_message(f"Reconnected to {name}.", "success")
            if self._verify_after_reconnect:
                self._verify_after_reconnect = False
                self._update_target.set_verification(
                    f"Charger is back; reading the software version in {config.OTA_VERIFY_DELAY_S:g} s…")
                QTimer.singleShot(int(config.OTA_VERIFY_DELAY_S * 1000), self._verify_update)
        elif state is ConnectionState.RECONNECTING:
            self._reconnect_attempt = 0
            self._runner.on_disconnected()
            self._info.reset_gatt()
            self._terminal.set_reconnecting()
        elif state is ConnectionState.DISCONNECTED:
            if previous is ConnectionState.RECONNECTING:
                self._banner.hide()
            self._runner.on_disconnected()
            self._target = None
            self._info.reset_gatt()
            self._terminal.set_session(False)
        self._apply_connection_state()
        self._sync_terminal_busy()          # set_session / set_reconnecting clear the terminal's busy flag

    @Slot(str)
    def _on_connection_error(self, message: str) -> None:
        self._banner.show_message(f"Connection failed: {message}", "danger")

    @Slot(object, object)
    def _on_gatt_discovered(self, services: list[ServiceInfo],
                            checks: list[CharacteristicCheck]) -> None:
        if self._state is not ConnectionState.CONNECTED:
            return
        self._info.set_gatt(services, checks)
        if not all(check.passed for check in checks):
            failed = ", ".join(c.expected.role for c in checks if not c.passed)
            self._banner.show_message(
                f"Connected, but the {failed} characteristic could not be verified. "
                "Open Info for details.",
                "warning",
            )

    @Slot(str)
    def _on_gatt_error(self, message: str) -> None:
        self._info.set_gatt_error(message)
        self._banner.show_message(f"GATT service discovery failed: {message}", "danger")

    @Slot(str)
    def _on_link_lost(self, address: str) -> None:
        if config.AUTO_RECONNECT:
            message = (f"Connection to {address} was lost. Reconnecting automatically; "
                       "press Stop reconnecting to give up.")
        else:
            message = f"Connection to {address} was lost unexpectedly. Check the device and reconnect."
        self._banner.show_message(message, "warning")

    @Slot(int, float)
    def _on_reconnect_attempt(self, attempt: int, _delay: float) -> None:
        if self._state is not ConnectionState.RECONNECTING:
            return
        self._reconnect_attempt = attempt
        self._terminal.set_reconnecting(attempt)
        self._apply_connection_state()

    # ---- view updates -------------------------------------------------------

    def _apply_connection_state(self) -> None:
        state = self._state
        device = self._target if state is not ConnectionState.DISCONNECTED else None
        label = state.value
        if device and state is ConnectionState.CONNECTED:
            label = f"Connected · {device.display_name}"
        elif device and state is ConnectionState.RECONNECTING:
            attempt = f" (attempt {self._reconnect_attempt})" if self._reconnect_attempt else ""
            label = f"Reconnecting · {device.display_name}{attempt}"
        self._pill.set_tone(f"●  {label}", STATE_TONES[state])
        self._info.set_connection(state, device)
        self._update.set_connection(state, device)
        self._update_no_ack.set_connection(state, device)
        for window, _, _ in self._automations:
            window.set_connection(state, device)
        self._ble_app.set_connection(state, device)
        self._refresh_controls()

    def _ble_app_blocker(self) -> str:
        """Why BLE_APP must not send now ('' = it may): one request at a time."""
        return self._shared_blocker()

    def _shared_blocker(self) -> str:
        if self._runner.busy:
            return "A terminal command is waiting for its response."
        if self._update.running or self._update_no_ack.running:
            return "A firmware update is running."
        running = next((name for _, runner, name in self._automations if runner.running), None)
        if running:
            return f"{running} is running."
        return ""

    def _refresh_controls(self) -> None:
        busy = self._state in (ConnectionState.CONNECTING, ConnectionState.DISCONNECTING,
                               ConnectionState.RECONNECTING)
        self._scan_btn.setEnabled(not self._scanning and not busy)
        self._stop_btn.setEnabled(self._scanning)
        self._duration.setEnabled(not self._scanning)
        self._connect_btn.setEnabled(
            self._state is ConnectionState.DISCONNECTED and self._selected_device() is not None
        )
        self._disconnect_btn.setEnabled(
            self._state in (ConnectionState.CONNECTING, ConnectionState.CONNECTED,
                            ConnectionState.RECONNECTING)
        )
        self._disconnect_btn.setText({
            ConnectionState.CONNECTING: "Cancel",
            ConnectionState.RECONNECTING: "Stop reconnecting",
        }.get(self._state, "Disconnect"))

    @Slot()
    def _update_scan_status(self) -> None:
        total = self._model.rowCount()
        shown = self._proxy.rowCount()
        count = f"{total} device{'s' if total != 1 else ''}"
        if shown != total:
            count = f"{shown} of {count}"
        if self._scanning:
            remaining = max(0, math.ceil(self._scan_deadline - time.monotonic()))
            self._scan_status.setText(f"Scanning… {remaining} s · {count}")
        elif total:
            self._scan_status.setText(f"{count} · double-click to connect")
        else:
            self._scan_status.setText("Click Scan to find devices.")

    def _log(self, level: str, message: str) -> None:
        logger.info(message)
        self._info.append_log(level, message)

    # ---- helpers ------------------------------------------------------------

    def _selected_device(self) -> DeviceInfo | None:
        rows = self._table.selectionModel().selectedRows()
        if not rows:
            return None
        return self._proxy.device_at(rows[0].row())

    def _model_device(self, address: str) -> DeviceInfo | None:
        for row in range(self._model.rowCount()):
            device = self._model.device_at(row)
            if device.address == address:
                return device
        return None

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt override
        running = next((runner.automation_name for _, runner, _ in self._automations
                        if runner.running), None)
        if not self._shut_down and running:
            answer = QMessageBox.question(
                self, f"{running} running",
                f"{running} is still running. Stop it and quit? The report is saved in the run's "
                "session folder (Rootline data folder).",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        if not self._shut_down:
            self._shut_down = True
            self._info.close()
            self._update.close()
            self._update_no_ack.close()
            self._ble_app.close()
            for window, _, _ in self._automations:
                window.shutdown()
            QApplication.processEvents()
            self._controller.shutdown()
        super().closeEvent(event)
