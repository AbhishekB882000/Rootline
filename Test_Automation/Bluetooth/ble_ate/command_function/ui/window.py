"""The BLE Command Function window: categories of command buttons, the detail panel, the
guided sequences and the request/reply log (spec Section 3).

Opening the window sends nothing. Without a connected charger it is an offline browser of
the registry: every send control is disabled.
"""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QScrollArea,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ... import rootline
from ...ble_controller import BleController
from ...models import ConnectionState, DeviceInfo
from ...ui.info_dialog import STATE_TONES
from ...ui.widgets import Banner, ToneLabel, fit_to_screen, make_button, muted_label
from .. import codec, log as logfile, operations, registry as registry_module, sequences, settings as settings_module
from ..bridge import ServiceBridge
from ..registry import Category, Command, RegistryError
from ..service import Job, Outcome, Result
from .buttons import QSS, CategorySection, CommandButton
from .detail_panel import DetailPanel
from .all_test_panel import AllTestPanel
from .log_pane import LogPane
from .sequences_panel import SequencesPanel

TITLE = "BLE Command Function"
SNAPSHOT_TITLE = "Configuration snapshot"
SESSION_ID = "0x3C"
_REFRESH_MS = 400


class BleCommandWindow(QDialog):
    def __init__(self, controller: BleController, blocker: Callable[[], str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(TITLE)
        fit_to_screen(self, 1480, 900)
        self.setStyleSheet(QSS)
        self._device: DeviceInfo | None = None
        self._sections: list[CategorySection] = []
        self._buttons: list[CommandButton] = []
        self._selected: CommandButton | None = None
        self._session_wanted = True          # what the last 0x3C frame asked for (start / stop)
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 16)
        root.setSpacing(10)
        try:
            self.registry = registry_module.load()
        except RegistryError as exc:
            error = QLabel(str(exc))
            error.setWordWrap(True)
            root.addWidget(error)
            self.service = None
            return
        self.settings, warnings = settings_module.load()
        self.bridge = ServiceBridge(controller, self.registry, self.settings, blocker, self)
        self.service = self.bridge.service

        root.addLayout(self._build_title())
        root.addLayout(self._build_session())
        root.addLayout(self._build_status())
        self._settings_banner = Banner()
        root.addWidget(self._settings_banner)
        if warnings:
            self._settings_banner.show_message(" ".join(warnings), "warning")
        self._banner = Banner()
        root.addWidget(self._banner)

        self.detail = DetailPanel(self)
        self.sequences = SequencesPanel(self)
        self.sequences.open_command.connect(self._open_by_id)
        self.all_test = AllTestPanel(self)
        self._tabs = QTabWidget()
        self._tabs.addTab(self.detail, "Command")
        self._tabs.addTab(self.sequences, "Sequences")
        self._tabs.addTab(self.all_test, "All Command Test")
        top = QSplitter(Qt.Orientation.Horizontal)
        top.setChildrenCollapsible(False)
        top.addWidget(self._build_categories())
        top.addWidget(self._tabs)
        top.setStretchFactor(0, 5)
        top.setStretchFactor(1, 6)
        self.log = LogPane()
        self.log.device_text = self.device_text
        self.log.snapshot_requested.connect(self._snapshot)
        body = QSplitter(Qt.Orientation.Vertical)
        body.setChildrenCollapsible(False)
        body.addWidget(top)
        body.addWidget(self.log)
        body.setStretchFactor(0, 3)
        body.setStretchFactor(1, 1)
        root.addWidget(body, 1)

        self.bridge.logged.connect(self.log.append)
        self.bridge.finished.connect(self._on_finished)
        self.bridge.state_changed.connect(lambda _s: self._refresh())
        self.bridge.link_changed.connect(lambda _c: self._refresh())
        self._ticker = QTimer(self)                 # the terminal / an update may block sends at any time
        self._ticker.setInterval(_REFRESH_MS)
        self._ticker.timeout.connect(self._refresh)
        self._apply_filters()
        self._refresh()

    # ---- layout -------------------------------------------------------------------

    def _build_title(self) -> QHBoxLayout:
        row = QHBoxLayout()
        title = QLabel(TITLE)
        title.setObjectName("EmptyTitle")
        self._link_chip = ToneLabel("Chip", "DISCONNECTED", "neutral")
        self._search = QLineEdit()
        self._search.setPlaceholderText("Search code, name or category")
        self._search.setClearButtonEnabled(True)
        self._search.setMinimumWidth(260)
        self._search.textChanged.connect(lambda _t: self._apply_filters())
        self._show_other = QCheckBox("Show other-model commands")
        self._show_other.setToolTip("Commands documented for other charger models only (not in SpinAir LC firmware)")
        self._show_other.toggled.connect(lambda _c: self._apply_filters())
        self._advanced = QCheckBox("Advanced")
        self._advanced.setToolTip("Allows SET on commands whose access is not defined in the sheet, and Send raw "
                                  "on other-model commands")
        self._advanced.toggled.connect(lambda _c: (self._apply_filters(), self._refresh()))
        row.addWidget(title)
        row.addWidget(self._link_chip)
        row.addStretch(1)
        row.addWidget(self._search)
        row.addWidget(self._show_other)
        row.addWidget(self._advanced)
        return row

    def _build_session(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addWidget(QLabel("Session (0x3C BLE_START)"))
        self._password = QLineEdit()
        self._password.setPlaceholderText("D5 password byte (hex)")
        self._password.setMaximumWidth(170)
        self._session_start = make_button("Start", "primary", "10 AC 3C 01 01 <D5> 00 00")
        self._session_stop = make_button("Stop", tooltip="10 AC 3C 01 10 <D5> 00 00")
        self._session_start.clicked.connect(lambda: self._session(True))
        self._session_stop.clicked.connect(lambda: self._session(False))
        self._session_chip = ToneLabel("Chip", "NO SESSION", "neutral")
        note = muted_label("How the 7-digit BLE password fits D5 is not documented (open item): the byte is sent "
                           "as typed. Default password (0x32) 1234567 = 0x12D687. Other commands are not blocked.")
        note.setWordWrap(True)
        for widget in (self._password, self._session_start, self._session_stop, self._session_chip):
            row.addWidget(widget)
        row.addWidget(note, 1)
        return row

    def _build_status(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self._state_label = muted_label()
        self._cancel = make_button("Cancel", "danger", "Stop the running request (or stop waiting for the reconnect)")
        self._cancel.clicked.connect(self._on_cancel)
        self._count_label = muted_label()
        row.addWidget(self._state_label, 1)
        row.addWidget(self._count_label)
        row.addWidget(self._cancel)
        return row

    def _build_categories(self) -> QScrollArea:
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)   # buttons wrap instead
        area.setMinimumWidth(420)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(4, 4, 8, 4)
        lay.setSpacing(2)
        for number, category in enumerate(self.registry.categories, 1):
            section = CategorySection(number, category)
            section.command_clicked.connect(self._open_command)
            section.read_all_requested.connect(self._read_all)
            lay.addWidget(section)
            self._sections.append(section)
            self._buttons.extend(section.buttons)
        self._no_match = muted_label("No command matches the search.")
        lay.addWidget(self._no_match)
        lay.addStretch(1)
        area.setWidget(body)
        return area

    # ---- window ---------------------------------------------------------------------

    def open_window(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        if self.service is not None:
            self._ticker.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().hideEvent(event)
        if self.service is not None:
            self._ticker.stop()

    def set_connection(self, state: ConnectionState, device: DeviceInfo | None) -> None:
        if device is not None:
            self._device = device
        label = f"{state.value.upper()}  ·  {device.display_name}" if device else state.value.upper()
        self._link_chip.set_tone(label, STATE_TONES[state])
        if state is not ConnectionState.CONNECTED and self.service is not None and not self.service.waiting_for_reconnect:
            self._session_chip.set_tone("NO SESSION", "neutral")

    # ---- filters ----------------------------------------------------------------------

    def _apply_filters(self) -> None:
        text = self._search.text().strip().lower()
        show_other = self._show_other.isChecked()
        advanced = self._advanced.isChecked()
        shown_total = 0
        for section in self._sections:
            shown = 0
            for button in section.buttons:
                command = button.command
                visible = (show_other or not command.other_model) and (not text or text in command.search_text())
                button.setVisible(visible)
                button.setEnabled(not command.other_model or advanced)
                shown += visible
            section.set_counts(shown)
            section.setVisible(shown > 0)
            if text and shown:
                section.expand(True)
            shown_total += shown
        self._no_match.setVisible(shown_total == 0)
        self._count_label.setText(f"{shown_total} of {len(self._buttons)} commands shown")

    # ---- selecting a command -------------------------------------------------------------

    @Slot(object)
    def _open_command(self, command: Command) -> None:
        if self._selected is not None:
            self._selected.set_selected(False)
        self._selected = next((b for b in self._buttons if b.command is command), None)
        if self._selected is not None:
            self._selected.set_selected(True)
        self.detail.show_command(command)
        self._tabs.setCurrentWidget(self.detail)
        self._refresh()

    @Slot(str)
    def _open_by_id(self, command_id: str) -> None:
        self._open_command(self.registry.by_id(command_id))

    # ---- Actions (called by the panels) -------------------------------------------------

    def device_text(self) -> str:
        """The charger under test, for reports."""
        if self._device is None:
            return self.bridge.address
        return f"{self._device.display_name} ({self._device.address})"

    def run_get(self, command: Command, sub: int, request_data: bytes) -> str:
        return self.service.get(command, sub, request_data)

    def run_send(self, command: Command, op: str, frames: list[bytes], verify: bool = False,
                 preview: bool = False) -> str:
        if not frames:
            return "Nothing to send."
        if why := self.service.blocker_text():
            return why
        if not self._confirm(command, frames, preview):
            return "Cancelled."
        return self.service.send(command, op, frames, verify=verify)

    def run_raw(self, frame: bytes) -> str:
        if why := self.service.blocker_text():
            return why
        command = self.registry.by_code(frame[2], frame[3]) if len(frame) >= 4 else None
        if command is not None and not self._confirm(command, [frame], False):
            return "Cancelled."
        shown = self.detail.command
        title = f"RAW {shown.id}" if shown is not None else "RAW frame"
        return self.service.send(command, "RAW", [frame], title=title)

    def run_job(self, title: str, job: Callable[[], Job], command: Command | None, frames: list[bytes]) -> str:
        if why := self.service.blocker_text():
            return why
        if not self._confirm(command, frames, True, title):
            return "Cancelled."
        return self.service.run(title, job())

    def _confirm(self, command: Command | None, frames: list[bytes], preview: bool, title: str = "") -> bool:
        """Confirmation for confirm_before_send commands (spec 9), frame preview for ASCII / sequences."""
        flagged = command is not None and command.confirm_before_send
        reboot = any(operations.reboots(command, f) for f in frames)
        if not (flagged or preview or reboot):
            return True
        name = command.label if command else title
        lines = [f"Send {len(frames)} frame(s) for {name}?"]
        if command is not None:
            if command.side_effect:
                lines.append(f"Side effect: {command.side_effect}")
            if command.raw.get("dependencies"):
                lines.append(f"Dependencies: {command.raw['dependencies']}")
            if note := operations.COMMAND_NOTES.get(command.code):
                lines.append(note)
            if command.echo_only:
                lines.append("SpinAir LC: Echo only. The reply only confirms reception.")
        if reboot:
            lines.append("The charger or its BLE module reboots: nothing else is sent until the link is back.")
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning if flagged or reboot else QMessageBox.Icon.Question)
        box.setWindowTitle("Confirm before sending" if flagged else "Frames to send")
        box.setText(lines[0])
        box.setInformativeText("\n\n".join(lines[1:]) or "Check the frames below.")
        shown = [codec.to_hex(f) for f in frames[:80]] + ([f"… {len(frames) - 80} more"] if len(frames) > 80 else [])
        box.setDetailedText("\n".join(shown))
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        box.button(QMessageBox.StandardButton.Yes).setText("Send")
        return box.exec() == QMessageBox.StandardButton.Yes

    # ---- session, Read all, snapshot -----------------------------------------------------

    def _session(self, start: bool) -> None:
        try:
            password = sequences.password_byte(self._password.text(), self.settings)
        except codec.CodecError as exc:
            self._banner.show_message(str(exc), "danger")
            return
        self._session_wanted = start
        error = self.run_send(self.registry.by_id(SESSION_ID), "ACTION", [sequences.session_frame(start, password)])
        if error:
            self._banner.show_message(error, "danger" if error != "Cancelled." else "info")

    def _read_all(self, category: Category) -> None:
        commands = [c for c in category.commands
                    if c.get and c.get_options and c.ui_state == "active" and c.code not in operations.READ_ALL_SKIP]
        if not commands:
            self._banner.show_message(f"{category.title}: no active GET-capable command to read.", "info")
            return
        error = self.service.run(f"Read all {category.id}", self.service.job_read_all(commands))
        if error:
            self._banner.show_message(error, "danger")

    def _snapshot(self) -> None:
        commands = [c for c in self.registry.commands
                    if c.access_class == "RW" and c.get and c.get_options and c.ui_state == "active"
                    and c.code not in operations.READ_ALL_SKIP]
        error = self.service.run(SNAPSHOT_TITLE, self.service.job_read_all(commands, SNAPSHOT_TITLE))
        if error:
            self._banner.show_message(error, "danger")
        else:
            self._banner.show_message(f"Reading {len(commands)} read/write commands for the snapshot…", "info")

    def _save_snapshot(self, outcome: Outcome) -> None:
        """A short Rootline session holding the snapshot [A3-006]: named after the charger and the
        time it is saved, never "..._empty" and never overwriting (naming.unique)."""
        device = f"{self._device.display_name} ({self._device.address})" if self._device else ""
        address = self._device.address if self._device else ""
        try:
            path = rootline.export_into_session(
                self, rootline.device_label(address, device), "config_snapshot", ".json",
                lambda p: logfile.save_snapshot(outcome.data or {}, p, device))
        except OSError as exc:
            self._banner.show_message(f"Snapshot not saved: {exc}", "danger")
            return
        if path is None:
            self._banner.show_message("Snapshot not saved: no Rootline data folder.", "danger")
            return
        self._banner.show_message(f"Snapshot saved to {path}: {outcome.text}", "success")

    # ---- outcomes and state -----------------------------------------------------------------

    @Slot(object)
    def _on_finished(self, outcome: Outcome) -> None:
        self.detail.show_outcome(outcome)
        self.sequences.show_outcome(outcome)
        self.all_test.show_outcome(outcome)
        self._state_label.setText(f"Last: {outcome.title}: {outcome.result.value}: {outcome.text}")
        if outcome.title == f"ACTION {SESSION_ID}":
            wanted = self._session_wanted
            if outcome.result is Result.REJECTED:
                self._session_chip.set_tone("REJECTED (password?)", "danger")
            elif outcome.result.good:
                self._session_chip.set_tone("SESSION STARTED" if wanted else "SESSION STOPPED",
                                            "success" if wanted else "neutral")
            else:
                self._session_chip.set_tone(outcome.result.value, "danger")
        if outcome.title == SNAPSHOT_TITLE and outcome.data:
            self._save_snapshot(outcome)
        elif outcome.title.startswith("Read all"):
            self._banner.show_message(f"{outcome.title}: {outcome.text}",
                                      "success" if outcome.result.good else "warning")
        if "reboot" in outcome.text.lower() or "did not drop" in outcome.text:
            self._banner.show_message(outcome.text, "success" if "reconnected" in outcome.text else "warning")
        self._refresh()

    def _on_cancel(self) -> None:
        self.service.cancel()

    def _refresh(self) -> None:
        service = self.service
        if service is None:
            return
        connected = service.connected
        blocked = service.blocker_text() if connected else ""
        advanced = self._advanced.isChecked()
        self.detail.set_context(connected, advanced, blocked)
        can_send = connected and not blocked
        reason = blocked or "Not connected: connect to a charger first."
        self.sequences.set_context(can_send, reason)
        self.all_test.set_context(can_send, reason)
        for section in self._sections:
            section.read_all.setEnabled(can_send)
            section.read_all.setToolTip("GET every active, GET-capable command in this category"
                                        if can_send else reason)
        for button in (self._session_start, self._session_stop, self.log.snapshot):
            button.setEnabled(can_send)
        self._cancel.setVisible(service.state != "idle")
        if service.state == "waiting_reconnect":
            self._state_label.setText("Waiting for reconnect after a reboot. Nothing is sent until the link is back.")
        elif service.state == "busy":
            self._state_label.setText(f"Running: {service.title}…")
        elif not connected and not self._state_label.text().startswith("Last:"):
            self._state_label.setText("Offline: browse the commands; sending needs a connected charger.")
