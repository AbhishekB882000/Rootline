"""Connection info window: details, GATT verification, services and activity log.

Kept out of the main screen so the dashboard stays focused on devices and the
terminal. The window is non-modal and keeps updating while hidden.
"""
from __future__ import annotations

from datetime import datetime
from html import escape

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import config
from ..models import (
    CharacteristicCheck,
    ConnectionState,
    DeviceInfo,
    ExpectedCharacteristic,
    ServiceInfo,
)
from .theme import TOKENS, mono_font
from .widgets import ToneLabel, fit_to_screen, make_button, muted_label

STATE_TONES = {
    ConnectionState.DISCONNECTED: "neutral",
    ConnectionState.CONNECTING: "warning",
    ConnectionState.CONNECTED: "success",
    ConnectionState.DISCONNECTING: "warning",
    ConnectionState.RECONNECTING: "warning",
}
_LOG_COLOURS = {
    "INFO": TOKENS["info"],
    "SUCCESS": TOKENS["success"],
    "WARNING": TOKENS["warning"],
    "ERROR": TOKENS["danger"],
}


class CharacteristicRow(QFrame):
    """Verification status for one configured characteristic."""

    def __init__(self, expected: ExpectedCharacteristic, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("CharRow")
        self._expected = expected

        grid = QGridLayout(self)
        grid.setContentsMargins(12, 10, 12, 10)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(4)

        role = ToneLabel("Chip", expected.role, "accent")
        role.setFixedWidth(36)
        title = QLabel(f"{expected.role} characteristic")
        title.setObjectName("RowTitle")
        purpose = muted_label(expected.purpose)
        self._status = ToneLabel("Chip")
        self._status.setMinimumWidth(84)
        uuid = QLabel(expected.uuid)
        uuid.setObjectName("Mono")
        uuid.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._detail = muted_label()
        self._detail.setWordWrap(True)

        grid.addWidget(role, 0, 0)
        grid.addWidget(title, 0, 1)
        grid.addWidget(purpose, 0, 2)
        grid.addWidget(self._status, 0, 3, Qt.AlignmentFlag.AlignRight)
        grid.addWidget(uuid, 1, 1, 1, 3)
        grid.addWidget(self._detail, 2, 1, 1, 3)
        grid.setColumnStretch(2, 1)
        self.reset()

    def reset(self) -> None:
        self._status.set_tone("NOT CHECKED", "neutral")
        required = " or ".join(self._expected.required_properties)
        self._detail.setText(f"Checked after connecting. Requires: {required}.")

    def set_checking(self) -> None:
        self._status.set_tone("CHECKING…", "info")
        self._detail.setText("Waiting for GATT service discovery…")

    def set_result(self, check: CharacteristicCheck) -> None:
        if check.passed:
            self._status.set_tone("✓  VERIFIED", "success")
        else:
            self._status.set_tone("✕  FAILED", "danger")
        self._detail.setText(check.summary)

    def set_error(self, message: str) -> None:
        self._status.set_tone("ERROR", "danger")
        self._detail.setText(message)


class InfoDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{config.APP_NAME} — Connection Info")
        fit_to_screen(self, 820, 600)
        self.setModal(False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        self._tabs = QTabWidget()
        self._tabs.addTab(self._build_overview(), "Overview")
        self._tabs.addTab(self._build_services(), "GATT Services")
        self._tabs.addTab(self._build_log(), "Activity Log")
        layout.addWidget(self._tabs)
        self.set_connection(ConnectionState.DISCONNECTED, None)
        self.reset_gatt()

    def show_tab(self, index: int = 0) -> None:
        self._tabs.setCurrentIndex(index)
        self.show()
        self.raise_()
        self.activateWindow()

    # ---- layout -------------------------------------------------------------

    def _build_overview(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 12, 4, 4)
        layout.setSpacing(14)

        grid = QGridLayout()
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(4)
        self._name = self._value_label()
        self._address = self._value_label()
        self._address.setFont(mono_font(13))
        self._rssi = self._value_label()
        self._status = ToneLabel("Chip")
        for column, (key, value) in enumerate(
            (("DEVICE", self._name), ("ADDRESS", self._address), ("SIGNAL", self._rssi))
        ):
            grid.addWidget(self._key_label(key), 0, column)
            grid.addWidget(value, 1, column)
        grid.addWidget(self._key_label("STATUS"), 0, 3)
        grid.addWidget(self._status, 1, 3, Qt.AlignmentFlag.AlignLeft)
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 3)
        grid.setColumnStretch(2, 1)
        grid.setColumnStretch(3, 2)
        layout.addLayout(grid)

        head = QHBoxLayout()
        title = QLabel("GATT Verification")
        title.setObjectName("CardTitle")
        self._verify_summary = ToneLabel("Chip")
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(self._verify_summary)
        layout.addLayout(head)
        self._char_rows = [CharacteristicRow(e) for e in config.EXPECTED_CHARACTERISTICS]
        for row in self._char_rows:
            layout.addWidget(row)
        layout.addStretch(1)
        return page

    def _build_services(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 12, 4, 4)
        self._services_count = muted_label()
        layout.addWidget(self._services_count)
        self._services = QTreeWidget()
        self._services.setHeaderLabels(["SERVICE / CHARACTERISTIC", "HANDLE", "PROPERTIES"])
        self._services.setAlternatingRowColors(True)
        self._services.setUniformRowHeights(True)
        self._services.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = self._services.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self._services, 1)
        return page

    def _build_log(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 12, 4, 4)
        self._log = QPlainTextEdit()
        self._log.setObjectName("Log")
        self._log.setReadOnly(True)
        self._log.setMaximumBlockCount(2000)
        clear = make_button("Clear log", "ghost")
        clear.clicked.connect(self._log.clear)
        layout.addWidget(self._log, 1)
        layout.addWidget(clear, 0, Qt.AlignmentFlag.AlignRight)
        return page

    @staticmethod
    def _key_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("FieldKey")
        return label

    @staticmethod
    def _value_label() -> QLabel:
        label = QLabel("—")
        label.setObjectName("FieldValue")
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return label

    # ---- updates ------------------------------------------------------------

    def set_connection(self, state: ConnectionState, device: DeviceInfo | None) -> None:
        self._status.set_tone(state.value.upper(), STATE_TONES[state])
        self._name.setText(device.display_name if device else "No device connected")
        self._address.setText(device.address if device else "—")
        self._rssi.setText(f"{device.rssi} dBm" if device and device.rssi is not None else "—")

    def reset_gatt(self) -> None:
        self._services.clear()
        self._services_count.setText("Not connected.")
        for row in self._char_rows:
            row.reset()
        self._verify_summary.set_tone("NOT CHECKED", "neutral")

    def set_checking(self) -> None:
        for row in self._char_rows:
            row.set_checking()
        self._verify_summary.set_tone("CHECKING…", "info")

    def set_gatt(self, services: list[ServiceInfo], checks: list[CharacteristicCheck]) -> None:
        self._populate_services(services, checks)
        for row, check in zip(self._char_rows, checks, strict=True):
            row.set_result(check)
        if all(check.passed for check in checks):
            self._verify_summary.set_tone("TX / RX VERIFIED", "success")
        else:
            self._verify_summary.set_tone("VERIFICATION FAILED", "danger")

    def set_gatt_error(self, message: str) -> None:
        for row in self._char_rows:
            row.set_error(message)
        self._verify_summary.set_tone("ERROR", "danger")

    def append_log(self, level: str, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")  # display-only
        colour = _LOG_COLOURS.get(level, TOKENS["text"])
        self._log.appendHtml(
            f'<span style="color:{TOKENS["muted"]}">{stamp}</span>&nbsp;&nbsp;'
            f'<span style="color:{colour};font-weight:700">{escape(level)}</span>&nbsp;&nbsp;'
            f'<span style="color:{TOKENS["text"]}">{escape(message)}</span>'
        )

    def _populate_services(self, services: list[ServiceInfo],
                           checks: list[CharacteristicCheck]) -> None:
        roles = {c.expected.uuid.lower(): c.expected.role for c in checks if c.found}
        accent = QColor(TOKENS["accent_strong"])
        bold = QFont()
        bold.setBold(True)
        mono = mono_font()

        self._services.clear()
        char_count = 0
        for service in services:
            parent = QTreeWidgetItem([f"{service.description}  ·  {service.uuid}",
                                      f"0x{service.handle:04X}", ""])
            parent.setFont(0, bold)
            for char in service.characteristics:
                char_count += 1
                role = roles.get(char.uuid.lower())
                label = f"{char.description}  ·  {char.uuid}"
                if role:
                    label = f"[{role}]  {label}"
                item = QTreeWidgetItem(parent, [label, f"0x{char.handle:04X}",
                                                ", ".join(char.properties)])
                item.setFont(1, mono)
                if role:
                    for column in range(3):
                        item.setForeground(column, accent)
                    item.setFont(0, bold)
            self._services.addTopLevelItem(parent)
            parent.setExpanded(any(c.uuid.lower() in roles for c in service.characteristics))
        self._services_count.setText(f"{len(services)} services · {char_count} characteristics")
