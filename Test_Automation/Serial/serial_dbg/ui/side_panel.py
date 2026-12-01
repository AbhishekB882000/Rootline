"""Left column: port settings + connect, session logging, and log replay."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import QComboBox, QGridLayout, QHBoxLayout, QLabel, QProgressBar, QWidget

from .. import config
from ..link import LinkState, PortInfo, PortSettings
from ..settings import SavedSettings
from .widgets import Card, ToneLabel, field_label, make_button, muted_label

PORT_INFO_ROLE = int(Qt.ItemDataRole.UserRole) + 1  # UserRole holds the port name


class ConnectionCard(Card):
    connect_requested = Signal(object)  # PortSettings
    disconnect_requested = Signal()
    refresh_requested = Signal()

    def __init__(self, saved: SavedSettings, parent: QWidget | None = None) -> None:
        super().__init__("Serial Port", "USB-to-serial device, Send/Receive mode", parent)
        self._state = ToneLabel("Chip", LinkState.DISCONNECTED.value, "neutral")
        self.header.addWidget(self._state, 0, Qt.AlignmentFlag.AlignTop)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        self.port = QComboBox()
        self.port.setMinimumContentsLength(12)  # long adapter names are elided, not widening the column
        self.port.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        refresh = make_button("↻", "ghost", "Refresh the COM port list")
        refresh.clicked.connect(self.refresh_requested)
        port_row = QHBoxLayout()
        port_row.setSpacing(4)
        port_row.addWidget(self.port, 1)
        port_row.addWidget(refresh)
        grid.addWidget(field_label("COM port", "FieldKey"), 0, 0, 1, 2)
        grid.addLayout(port_row, 1, 0, 1, 2)
        self._port_info = muted_label("")
        self._port_info.setWordWrap(True)
        grid.addWidget(self._port_info, 2, 0, 1, 2)

        self.baud = QComboBox()
        self.baud.setEditable(True)  # custom rates are allowed
        self.baud.lineEdit().setValidator(QIntValidator(50, 10_000_000, self))
        for rate in config.BAUD_RATES:
            self.baud.addItem(str(rate))
        self.baud.setCurrentText(str(saved.baud))
        self.data_bits = self._combo([str(b) for b in config.DATA_BITS], str(saved.data_bits))
        self.parity = self._combo(list(config.PARITIES), saved.parity)
        self.stop_bits = self._combo(list(config.STOP_BITS), saved.stop_bits)
        for row, (label, combo) in enumerate((("Baud rate", self.baud), ("Data bits", self.data_bits),
                                              ("Parity", self.parity), ("Stop bits", self.stop_bits)), start=3):
            grid.addWidget(field_label(label, "FieldKey"), row, 0)
            grid.addWidget(combo, row, 1)
        self.body.addLayout(grid)

        self.button = make_button("Connect", "primary")
        self.button.clicked.connect(self._on_button)
        self.body.addWidget(self.button)
        self.detail = muted_label("Plug in the USB-serial adapter, pick its COM port and connect.")
        self.detail.setWordWrap(True)
        self.body.addWidget(self.detail)

        self._preferred = saved.port
        self._link_state = LinkState.DISCONNECTED
        self.port.currentIndexChanged.connect(self._show_port_info)

    @staticmethod
    def _combo(items: list[str], current: str) -> QComboBox:
        combo = QComboBox()
        combo.addItems(items)
        if current in items:
            combo.setCurrentText(current)
        return combo

    def set_ports(self, ports: list[PortInfo]) -> None:
        current = self.port.currentData() or self._preferred
        self.port.blockSignals(True)
        self.port.clear()
        for info in ports:
            self.port.addItem(info.label, info.name)
            self.port.setItemData(self.port.count() - 1, info, PORT_INFO_ROLE)
        if not ports:
            self.port.addItem("No COM ports found", None)
        index = self.port.findData(current)
        self.port.setCurrentIndex(index if index >= 0 else 0)
        self.port.blockSignals(False)
        self._show_port_info()
        self._apply_enabled()

    def _show_port_info(self) -> None:
        info = self.port.currentData(PORT_INFO_ROLE)
        if isinstance(info, PortInfo):
            parts = [p for p in (info.manufacturer, f"VID:PID {info.vid_pid}" if info.vid_pid else "",
                                 f"S/N {info.serial_number}" if info.serial_number else "") if p]
            self._port_info.setText(" · ".join(parts))
        else:
            self._port_info.setText("Connect a USB-serial device; the list updates by itself.")

    def settings(self) -> PortSettings | None:
        name = self.port.currentData()
        baud = self.baud.currentText().strip()
        if not name or not baud.isdigit():
            return None
        return PortSettings(name, int(baud), int(self.data_bits.currentText()), self.parity.currentText(),
                            self.stop_bits.currentText())

    def set_state(self, state: LinkState, detail: str) -> None:
        self._link_state = state
        tone = {LinkState.CONNECTED: "success", LinkState.LOST: "warning"}.get(state, "neutral")
        self._state.set_tone(state.value, tone)
        self.detail.setText(detail)
        self.button.setText("Connect" if state is LinkState.DISCONNECTED else "Disconnect")
        self.button.setProperty("variant", "primary" if state is LinkState.DISCONNECTED else "danger")
        self.button.style().unpolish(self.button)
        self.button.style().polish(self.button)
        self._apply_enabled()

    def set_busy_elsewhere(self, busy: bool) -> None:
        """A replay is running: connecting is disabled until it ends."""
        self.setEnabled(not busy)

    def _apply_enabled(self) -> None:
        idle = self._link_state is LinkState.DISCONNECTED
        for widget in (self.port, self.baud, self.data_bits, self.parity, self.stop_bits):
            widget.setEnabled(idle)
        self.button.setEnabled(not idle or self.port.currentData() is not None)

    def _on_button(self) -> None:
        if self._link_state is not LinkState.DISCONNECTED:
            self.disconnect_requested.emit()
            return
        settings = self.settings()
        if settings is None:
            self.detail.setText("Pick a COM port and a valid baud rate first.")
            return
        self.connect_requested.emit(settings)


class LoggingCard(Card):
    start_requested = Signal()
    stop_requested = Signal()
    clear_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Logging", "Timestamped .log, the exact bytes in .raw, and a PDF session report "
                                    "when logging stops", parent)
        self._state = ToneLabel("Chip", "Not logging", "neutral")
        self.header.addWidget(self._state, 0, Qt.AlignmentFlag.AlignTop)
        self.path = QLabel("No log file selected.")
        self.path.setObjectName("Mono")
        self.path.setWordWrap(True)
        self.body.addWidget(self.path)
        self.counts = muted_label("")
        self.body.addWidget(self.counts)
        buttons = QGridLayout()
        buttons.setSpacing(6)
        self.start = make_button("Start Logging", "primary", "Choose a folder and file name, then start logging")
        self.stop = make_button("Stop Logging", "danger")
        self.clear = make_button("Clear Log", "secondary", "Clear the on-screen log (the file is kept)")
        self.start.clicked.connect(self.start_requested)
        self.stop.clicked.connect(self.stop_requested)
        self.clear.clicked.connect(self.clear_requested)
        buttons.addWidget(self.start, 0, 0)
        buttons.addWidget(self.stop, 0, 1)
        buttons.addWidget(self.clear, 1, 0, 1, 2)
        self.body.addLayout(buttons)
        self.set_logging(None)

    def set_logging(self, path: str | None) -> None:
        self._state.set_tone("Logging" if path else "Not logging", "success" if path else "neutral")
        if path:
            # Zero-width spaces after separators let a long path wrap instead of widening the column.
            self.path.setText(path.replace("\\", "\\​").replace("/", "/​"))
            self.path.setToolTip(path)
        self.start.setEnabled(path is None)
        self.stop.setEnabled(path is not None)

    def set_counts(self, lines: int, written: int, received: int) -> None:
        self.counts.setText(f"{lines:,} lines · {written:,} bytes written · {received:,} bytes received")


class ReplayCard(Card):
    open_requested = Signal()
    sample_requested = Signal()
    stop_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Replay a Log", "Feed a saved log (this app or Docklight) through the decoder", parent)
        buttons = QGridLayout()
        buttons.setSpacing(6)
        self.open = make_button("Open log…")
        self.sample = make_button("Sample log", "secondary",
                                  f"Replay a sample session (boot, modem, network, OCPP, MQTT, temperature):\n"
                                  f"{config.SAMPLE_SESSION_LOG}")
        self.stop = make_button("Stop Replay", "danger")
        self.open.clicked.connect(self.open_requested)
        self.sample.clicked.connect(self.sample_requested)
        self.stop.clicked.connect(self.stop_requested)
        buttons.addWidget(self.open, 0, 0)
        buttons.addWidget(self.sample, 0, 1)
        buttons.addWidget(self.stop, 1, 0, 1, 2)
        self.body.addLayout(buttons)
        self.bar = QProgressBar()
        self.bar.setObjectName("ReplayBar")
        self.bar.setTextVisible(False)
        self.body.addWidget(self.bar)
        self.status = muted_label("")
        self.status.setWordWrap(True)
        self.body.addWidget(self.status)
        self.set_running(False)

    def set_running(self, running: bool, allowed: bool = True) -> None:
        self.open.setEnabled(allowed and not running)
        self.sample.setEnabled(allowed and not running)
        self.stop.setEnabled(running)
        self.bar.setVisible(running)
