"""Guided multi-frame procedures (spec Section 5)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...ui.widgets import Card, make_button, muted_label, repolish
from .. import codec, operations, sequences
from ..registry import Command, Registry
from ..service import CommandService, Job, Outcome, Result
from ..settings import Settings
from .detail_panel import ECHO_BANNER, _status


class Runner(Protocol):
    registry: Registry
    settings: Settings
    service: CommandService

    def run_send(self, command: Command, op: str, frames: list[bytes], verify: bool = False,
                 preview: bool = False) -> str: ...
    def run_job(self, title: str, job: Callable[[], Job], command: Command | None,
                frames: list[bytes]) -> str: ...


class SequencesPanel(QScrollArea):
    open_command = Signal(str)       # registry id

    def __init__(self, runner: Runner, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._runner = runner
        self._networks: list[sequences.WifiNetwork] = []
        self._status_for: dict[str, QLabel] = {}
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(4, 4, 8, 4)
        lay.setSpacing(12)
        lay.addWidget(muted_label("Documented multi-frame procedures. Every frame is shown, and confirmed "
                                  "where the sheet asks, before it is sent."))
        lay.addWidget(self._serial_card())
        lay.addWidget(self._ble_name_card())
        lay.addWidget(self._appointment_card())
        lay.addWidget(self._wifi_card())
        lay.addWidget(self._defaults_card())
        lay.addWidget(self._links_card())
        lay.addStretch(1)
        self.setWidget(body)
        self._buttons = [b for b in body.findChildren(QPushButton) if b.property("runs")]

    # ---- context / results -------------------------------------------------------

    def set_context(self, can_send: bool, reason: str) -> None:
        for button in self._buttons:
            button.setEnabled(can_send)
            button.setToolTip("" if can_send else reason)

    def show_outcome(self, outcome: Outcome) -> None:
        label = self._status_for.get(outcome.title)
        if label is None:
            return
        label.setText(f"{outcome.result.value}: {outcome.text}")
        label.setProperty("tone", "success" if outcome.result.good else "danger")
        label.setVisible(True)
        repolish(label)
        if outcome.title == "Wi-Fi scan" and isinstance(outcome.data, list):
            self._show_networks(outcome.data)

    def _start(self, title: str, label: QLabel, error: str) -> None:
        self._status_for[title] = label
        label.setText(error or "Running…")
        label.setProperty("tone", "danger" if error else "info")
        label.setVisible(True)
        repolish(label)

    def _run_button(self, text: str, variant: str = "primary") -> Any:
        button = make_button(text, variant)
        button.setProperty("runs", True)
        return button

    # ---- 0x4B serial number + BLE name ---------------------------------------------

    def _serial_card(self) -> Card:
        card = Card("System serial number + BLE name (0x4B)",
                    "0x4B sub 0x01, 0x11, 0x21, 0x31 with 4 ASCII characters each, then 10 AC 5B 31 00 00 00 00. "
                    "BLE boots; its name becomes the last 12 characters of the serial. The app waits for the reconnect.")
        edit = QLineEdit()
        edit.setMaxLength(16)
        edit.setPlaceholderText("Serial number (up to 16 characters)")
        status = _status("", "info")
        status.setVisible(False)
        button = self._run_button("Write serial and apply")
        row = QHBoxLayout()
        row.addWidget(edit, 1)
        row.addWidget(button)
        card.body.addLayout(row)
        card.body.addWidget(_status(operations.COMMAND_NOTES[0x5B], "warning"))
        card.body.addWidget(status)

        def run() -> None:
            command = self._runner.registry.by_id("0x4B")
            try:
                plan = operations.ascii_plan(command, edit.text())
            except codec.CodecError as exc:
                self._start("SET 0x4B", status, str(exc))
                return
            self._start("SET 0x4B", status, self._runner.run_send(command, "SET", list(plan.frames), preview=True))
        button.clicked.connect(run)
        return card

    # ---- 0x5B BLE name ------------------------------------------------------------

    def _ble_name_card(self) -> Card:
        card = Card("BLE name (0x5B)", "Sub 0x01, 0x11, 0x21 (4 characters each, 12 at most), then 0x31 applies "
                                       "the name and BLE reboots.")
        edit = QLineEdit()
        edit.setMaxLength(operations.BLE_NAME_MAX)
        edit.setPlaceholderText("e.g. BLENAMESET01")
        status = _status("", "info")
        status.setVisible(False)
        button = self._run_button("Set BLE name")
        row = QHBoxLayout()
        row.addWidget(edit, 1)
        row.addWidget(button)
        card.body.addLayout(row)
        card.body.addWidget(_status(ECHO_BANNER, "warning"))
        card.body.addWidget(status)

        def run() -> None:
            command = self._runner.registry.by_id("0x5B")
            try:
                plan = operations.ascii_plan(command, edit.text())
            except codec.CodecError as exc:
                self._start("SET 0x5B", status, str(exc))
                return
            self._start("SET 0x5B", status, self._runner.run_send(command, "SET", list(plan.frames), preview=True))
        button.clicked.connect(run)
        return card

    # ---- appointment charging --------------------------------------------------------

    def _appointment_card(self) -> Card:
        card = Card("Appointment charging", "Set charge time (0x58) → appointment time (0x6C) → appointment date "
                                            "(0x6D) → GET 0x6C and 0x6D to verify → enable with 0x6E (D7 = 01).")
        grid = QGridLayout()
        spins: dict[str, QSpinBox] = {}
        for col, (key, label, low, high, value) in enumerate((
                ("hour", "Hour", 0, 23, 0), ("min", "Minute", 0, 59, 0), ("sec", "Second", 0, 59, 0),
                ("day", "Day", 1, 31, 1), ("month", "Month", 1, 12, 1), ("year", "Year", 1900, 2155, 2026))):
            spin = QSpinBox()
            spin.setRange(low, high)
            spin.setValue(value)
            grid.addWidget(muted_label(label), 0, col)
            grid.addWidget(spin, 1, col)
            spins[key] = spin
        card.body.addLayout(grid)
        card.body.addWidget(muted_label("Sent as the sheet defines: 0x6C D5 sec, D6 min, D7 hour; 0x6D D5 day, "
                                        "D6 month (January = 0), D7 year since 1900."))
        charge = QCheckBox("Also set the charge time 0x58 (D6 CHARGE_TIME, minutes)")
        charge_value = QSpinBox()
        charge_value.setRange(0, 255)
        charge_value.setEnabled(False)
        charge.toggled.connect(charge_value.setEnabled)
        row = QHBoxLayout()
        row.addWidget(charge)
        row.addWidget(charge_value)
        row.addStretch(1)
        card.body.addLayout(row)
        card.body.addWidget(_status(operations.COMMAND_NOTES[0x58], "warning"))
        status = _status("", "info")
        status.setVisible(False)
        button = self._run_button("Set appointment")
        card.body.addWidget(button, 0, Qt.AlignmentFlag.AlignRight)
        card.body.addWidget(status)

        def run() -> None:
            time_data = bytes((0, spins["sec"].value(), spins["min"].value(), spins["hour"].value()))
            date_data = bytes((0, spins["day"].value(), spins["month"].value() - 1, spins["year"].value() - 1900))
            charge_data = bytes((0, 0, charge_value.value(), 0)) if charge.isChecked() else None
            frames = ([codec.build_frame(0x58, 0x01, charge_data)] if charge_data else []) + [
                codec.build_frame(0x6C, 0x01, time_data), codec.build_frame(0x6D, 0x01, date_data),
                codec.get_frame(0x6C, 0), codec.get_frame(0x6D, 0), codec.build_frame(0x6E, 0x01, bytes((0, 0, 0, 1)))]
            reg, svc = self._runner.registry, self._runner.service
            self._start("Appointment", status, self._runner.run_job(
                "Appointment", lambda: sequences.appointment_job(svc, reg, time_data, date_data, charge_data),
                None, frames))
        button.clicked.connect(run)
        return card

    # ---- Wi-Fi scan and join -------------------------------------------------------------

    def _wifi_card(self) -> Card:
        card = Card("Wi-Fi scan and join (0xE2)", "Start (10 AC E2 00 …), wait about 2 s, poll with D3 = 0xFF "
                                                  "(D4 state, D5 count), fetch results D3 = 0x01..0x0A. Join writes "
                                                  "0x63 (SSID) then 0x61 (password).")
        status = _status("", "info")
        status.setVisible(False)
        scan = self._run_button("Scan")
        card.body.addWidget(scan, 0, Qt.AlignmentFlag.AlignLeft)
        self._wifi_table = QTableWidget(0, 6)
        self._wifi_table.setHorizontalHeaderLabels(["#", "RSSI dBm", "security", "channel", "SSID", "raw"])
        self._wifi_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._wifi_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._wifi_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._wifi_table.verticalHeader().setVisible(False)
        self._wifi_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self._wifi_table.setMinimumHeight(140)
        card.body.addWidget(self._wifi_table)
        card.body.addWidget(muted_label("Record layout per the sheet (D4 index, D5 RSSI, D6 security, D7 channel, "
                                        "then a 32-byte SSID); offsets beyond that are not documented."))
        password = QLineEdit()
        password.setPlaceholderText("Wi-Fi password for the selected network")
        password.setEchoMode(QLineEdit.EchoMode.Password)
        join = self._run_button("Join", "secondary")
        row = QHBoxLayout()
        row.addWidget(password, 1)
        row.addWidget(join)
        card.body.addLayout(row)
        card.body.addWidget(muted_label("0x61 and 0x63 list different frame counts for the same 32-byte length "
                                        "(open item); the frames are shown before sending."))
        card.body.addWidget(status)
        reg = self._runner.registry

        def run_scan() -> None:
            svc, settings = self._runner.service, self._runner.settings
            frames = [codec.build_frame(0xE2, 0x00), codec.build_frame(0xE2, 0xFF)]
            self._start("Wi-Fi scan", status, self._runner.run_job(
                "Wi-Fi scan", lambda: sequences.wifi_scan_job(svc, reg, settings), None, frames))

        def run_join() -> None:
            rows = self._wifi_table.selectionModel().selectedRows()
            if not rows:
                self._start("Wi-Fi join", status, "Select a network first.")
                return
            ssid = self._networks[rows[0].row()].ssid
            try:
                frames = (list(operations.ascii_plan(reg.by_id("0x63"), ssid).frames)
                          + list(operations.ascii_plan(reg.by_id("0x61"), password.text()).frames))
            except codec.CodecError as exc:
                self._start("Wi-Fi join", status, str(exc))
                return
            svc = self._runner.service
            self._start("Wi-Fi join", status, self._runner.run_job(
                "Wi-Fi join", lambda: sequences.wifi_join_job(svc, reg, ssid, password.text()), None, frames))

        scan.clicked.connect(run_scan)
        join.clicked.connect(run_join)
        return card

    def _show_networks(self, networks: list[sequences.WifiNetwork]) -> None:
        self._networks = networks
        self._wifi_table.setRowCount(0)
        for n in networks:
            r = self._wifi_table.rowCount()
            self._wifi_table.insertRow(r)
            for col, value in enumerate((n.index, n.rssi, n.security, n.channel, n.ssid, codec.to_hex(n.raw))):
                self._wifi_table.setItem(r, col, QTableWidgetItem(str(value)))

    # ---- factory defaults ----------------------------------------------------------

    def _defaults_card(self) -> Card:
        card = Card("Factory defaults", "0xD7 saves the current configuration as factory defaults (reply D4 = 01). "
                                        "0x53 with D7 = 5 restores them; the charger reboots.")
        status = _status("", "info")
        status.setVisible(False)
        save = self._run_button("Save as factory defaults (0xD7)", "secondary")
        restore = self._run_button("Restore saved defaults (0x53 D7 = 5)", "danger")
        row = QHBoxLayout()
        row.addWidget(save)
        row.addWidget(restore)
        row.addStretch(1)
        card.body.addLayout(row)
        card.body.addWidget(status)
        reg = self._runner.registry

        def run(cid: str, frame: bytes) -> None:
            self._start(f"ACTION {cid}", status, self._runner.run_send(reg.by_id(cid), "ACTION", [frame]))
        save.clicked.connect(lambda: run("0xD7", sequences.SAVE_DEFAULTS))
        restore.clicked.connect(lambda: run("0x53", sequences.RESTORE_DEFAULTS))
        return card

    # ---- procedures that are a single command's SET / GET ------------------------------

    def _links_card(self) -> Card:
        card = Card("Other procedures", "These are done from the command itself: its SET splits the text into "
                                        "frames as the sheet describes, its GET takes the log offset and count.")
        grid = QGridLayout()
        items = (("0xDD", "RMS URL: chunk index + 3 characters, II = FF commits (max 128)"),
                 ("0xDA", "FTP URLs 0xDA / 0xDB / 0xDC: words 0x01..0x30, NUL ends (max 192)"),
                 ("0xD6", "Authorization key: 64 bytes in words 0x01..0x10"),
                 ("0x68", "Session logs: D4 start offset, D6 number of logs"),
                 ("0x70", "Alarm logs: D3 0x00 / 0x10, D4 start offset (from 01), D6 number of logs"))
        for row, (cid, text) in enumerate(items):
            button = make_button(f"Open {cid}", "ghost")
            button.clicked.connect(lambda _=False, c=cid: self.open_command.emit(c))
            grid.addWidget(button, row, 0)
            label = QLabel(text)
            label.setWordWrap(True)
            grid.addWidget(label, row, 1)
        grid.setColumnStretch(1, 1)
        card.body.addLayout(grid)
        return card


__all__ = ["SequencesPanel", "Result"]
