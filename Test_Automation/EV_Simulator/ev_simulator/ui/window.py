"""The EV Simulator window: connection, 12 / 9 / 6 V, the card's relays one by one, and a log.

Every Modbus request runs on one worker thread (the window never waits on the RS-485 line), one at
a time. While a request the user started is running, the controls are disabled and further clicks
are ignored. Nothing is switched when the window opens or connects.
"""
from __future__ import annotations

import html
import logging
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ble_ate.ui.theme import TOKENS, mono_font
from rootline_common import timeutil
from rootline_common import ui as rl_ui
from rootline_common.datafile import SessionFile
from rootline_common.errors import DataRootNotSet, DataRootUnavailable
from rootline_common.session import Session
from ble_ate.ui.widgets import Banner, Card, ToneLabel, make_button, muted_label, repolish
from ev_simulator import paths
from ev_simulator import settings as settings_module
from ev_simulator import voltage_map as vm
from ev_simulator.controller import EvSimulator, OperationResult
from ev_simulator.relay_card import (
    KEEPALIVE_S,
    RELAY_COUNT,
    CardSettings,
    RelayCard,
    available_ports,
    bits_text,
    normalise_port,
)

LOGGER = logging.getLogger(__name__)
BAUD_RATES = ("9600", "19200", "38400", "57600", "115200")
KEEPALIVE_FAILS = 2                 # keep-alives in a row without an answer before "Card not answering"


class _Worker(QObject):
    """Runs one job at a time on its own thread; every job returns an OperationResult."""

    done = Signal(str, object)

    @Slot(str, object)
    def run(self, kind: str, job: Callable[[], OperationResult]) -> None:
        try:
            result = job()
        except Exception as exc:                          # noqa: BLE001 - a bug here must still reach the log
            LOGGER.exception("%s: unexpected error", kind)
            result = OperationResult(kind, False, f"{kind}: unexpected error.", error=repr(exc))
        self.done.emit(kind, result)


class EvSimulatorWindow(QMainWindow):
    _submit = Signal(str, object)

    def __init__(self, card_factory: Callable[[CardSettings], RelayCard] = RelayCard) -> None:
        super().__init__()
        self.setWindowTitle("EV Simulator")
        self._card_factory = card_factory
        self._settings = settings_module.load()
        self._vmap = vm.load(paths.voltage_map_to_load())
        self._sim: EvSimulator | None = None
        self._run_session: Session | None = None   # Connect -> Disconnect: one EVSIM session in the data folder
        self._run_log: SessionFile | None = None
        self._pending_end: tuple[str, dict | None] | None = None   # set by a Connect/Disconnect result
        self._busy = False                    # a job the user started is running
        self._keepalive_pending = False
        self._keepalive_fails = 0
        self._initialized = False             # the card answered since Connect
        self._relays: int | None = None
        self._closing = False

        self._thread = QThread(self)
        self._worker = _Worker()
        self._worker.moveToThread(self._thread)
        self._submit.connect(self._worker.run, Qt.ConnectionType.QueuedConnection)
        self._worker.done.connect(self._on_done)
        self._thread.start()

        self._timer = QTimer(self)
        self._timer.setInterval(int(KEEPALIVE_S * 1000))
        self._timer.timeout.connect(self._keepalive)

        body = QWidget()
        body.setObjectName("Body")
        outer = QVBoxLayout(body)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_header())
        content = QVBoxLayout()
        content.setContentsMargins(20, 16, 20, 20)
        content.setSpacing(12)
        self._banner = Banner()
        content.addWidget(self._banner)
        columns = QHBoxLayout()
        columns.setSpacing(16)
        columns.addWidget(self._build_left(), 0)
        columns.addLayout(self._build_right(), 1)
        content.addLayout(columns, 1)
        outer.addLayout(content, 1)
        self.setCentralWidget(body)

        self._refresh_ports()
        self._show_map_status()
        self._style_relay_buttons()
        self._update_controls()
        self._log_line("-", "Start", None, "Not connected. Nothing is switched until you press a voltage or relay.")

    # ================================================================ layout

    def _build_header(self) -> QWidget:
        header = QFrame()
        header.setObjectName("Header")
        row = QHBoxLayout(header)
        row.setContentsMargins(20, 10, 20, 10)
        row.setSpacing(12)
        logo = QLabel("EV")
        logo.setObjectName("Logo")
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = QLabel("EV Simulator")
        title.setObjectName("HeaderTitle")
        sub = QLabel("CP 12 V / 9 V / 6 V through the custom I/O relay card (Modbus RTU)")
        sub.setObjectName("HeaderSubtitle")
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(title)
        titles.addWidget(sub)
        self._pill = ToneLabel("Pill", "Not connected", "neutral")
        self._map_btn = make_button("⚙  Voltage map", "header", "Which relays give 12 V, 9 V and 6 V")
        self._map_btn.clicked.connect(self._edit_map)
        row.addWidget(logo)
        row.addLayout(titles)
        row.addStretch(1)
        row.addWidget(self._pill)
        row.addWidget(self._map_btn)
        return header

    def _build_left(self) -> QWidget:
        column = QWidget()
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        layout.addWidget(self._build_connection())
        layout.addWidget(self._build_relays())
        layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidget(column)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(540)
        scroll.setMaximumWidth(600)
        return scroll

    def _field(self, grid: QGridLayout, row: int, key: str, value: QWidget) -> None:
        label = QLabel(key)
        label.setObjectName("FieldKey")
        grid.addWidget(label, row, 0, Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(value, row, 1)

    def _build_connection(self) -> QWidget:
        card = Card("Connection", "USB-RS485 adapter to the relay card. Defaults are main.py's.")
        form = QGridLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(8)
        form.setColumnStretch(1, 1)

        port_row = QHBoxLayout()
        self._port = QComboBox()
        self._port.setEditable(True)
        self._port.setToolTip("The relay card's COM port. You can also type it, e.g. COM5 or 5.")
        refresh = make_button("Refresh", "secondary", "List the COM ports again")
        refresh.clicked.connect(self._refresh_ports)
        port_row.addWidget(self._port, 1)
        port_row.addWidget(refresh)
        port_box = QWidget()
        port_box.setLayout(port_row)
        port_row.setContentsMargins(0, 0, 0, 0)
        self._refresh_btn = refresh

        self._slave = QSpinBox()
        self._slave.setRange(1, 247)
        self._slave.setDisplayIntegerBase(16)
        self._slave.setPrefix("0x")
        self._slave.setValue(self._settings.slave_id)
        self._baud = QComboBox()
        self._baud.setEditable(True)
        self._baud.addItems(BAUD_RATES)
        self._baud.setCurrentText(str(self._settings.baudrate))

        self._field(form, 0, "COM PORT", port_box)
        self._field(form, 1, "SLAVE ID", self._slave)
        self._field(form, 2, "BAUD RATE", self._baud)
        card.body.addLayout(form)

        buttons = QHBoxLayout()
        self._connect_btn = make_button("Connect", "primary", "Open the port and read the relays. Nothing is switched.")
        self._connect_btn.clicked.connect(self._connect)
        self._disconnect_btn = make_button("Disconnect", "danger",
                                           "Close the port. The relays stay as they are (as when main.py quits).")
        self._disconnect_btn.clicked.connect(self._disconnect)
        buttons.addWidget(self._connect_btn, 1)
        buttons.addWidget(self._disconnect_btn, 1)
        card.body.addLayout(buttons)

        status = QGridLayout()
        status.setHorizontalSpacing(12)
        status.setVerticalSpacing(6)
        status.setColumnStretch(1, 1)
        self._port_chip = ToneLabel("Chip", "CLOSED", "neutral")
        self._card_chip = ToneLabel("Chip", "—", "neutral")
        self._init_chip = ToneLabel("Chip", "NO", "neutral")
        self._relay_value = QLabel("—")
        self._relay_value.setObjectName("Mono")
        self._status_value = QLabel("—")
        self._status_value.setObjectName("Mono")
        self._seen_value = muted_label("—")
        for row, (key, widget) in enumerate((("PORT", self._port_chip), ("CARD", self._card_chip),
                                             ("INITIALIZED", self._init_chip), ("RELAYS 0x0000", self._relay_value),
                                             ("STATUS 0x0001", self._status_value), ("LAST ANSWER", self._seen_value))):
            if isinstance(widget, ToneLabel):
                holder = QHBoxLayout()
                holder.addWidget(widget)
                holder.addStretch(1)
                box = QWidget()
                holder.setContentsMargins(0, 0, 0, 0)
                box.setLayout(holder)
                widget = box
            self._field(status, row, key, widget)
        card.body.addLayout(status)
        return card

    def _build_relays(self) -> QWidget:
        card = Card("Relays, one by one",
                    "The card's 16 relay bits, as main.py's '<bit> <0|1>' and 'c <bit> <0|1>'. Use it to find "
                    "which relays give which CP voltage, then save them in Voltage map.")
        method_row = QHBoxLayout()
        method_label = QLabel("WRITE WITH")
        method_label.setObjectName("FieldKey")
        self._method = QComboBox()
        self._method.addItem("Register 0x0000 (FC 06)", "register")
        self._method.addItem("Coil (FC 05)", "coil")
        self._method.setToolTip("main.py's two ways to switch one relay. Each is checked by reading back "
                                "the same thing (register or coils).")
        method_row.addWidget(method_label)
        method_row.addWidget(self._method, 1)
        card.body.addLayout(method_row)

        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)
        self._relay_btns: list[QPushButton] = []
        for bit in range(RELAY_COUNT):
            b = QPushButton(f"{bit}\nOFF")
            b.setCheckable(True)
            b.setMinimumHeight(44)
            b.setMinimumWidth(0)
            b.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(f"Switch relay bit {bit}")
            b.clicked.connect(lambda _checked=False, bit=bit: self._toggle_relay(bit))
            grid.addWidget(b, bit // 8, bit % 8)
            self._relay_btns.append(b)
        card.body.addLayout(grid)

        reads = QHBoxLayout()
        self._read_btn = make_button("Read relays", "secondary", "Relay register 0x0000 (FC 03) and status 0x0001 (FC 04)")
        self._read_btn.clicked.connect(lambda: self._run("Read", lambda s: s.read_state()))
        self._coils_btn = make_button("Read coils", "secondary", "Coils 0..15 (FC 01), as main.py's 'rc'")
        self._coils_btn.clicked.connect(lambda: self._run("Read coils", lambda s: s.read_coils()))
        reads.addWidget(self._read_btn)
        reads.addWidget(self._coils_btn)
        reads.addStretch(1)
        card.body.addLayout(reads)
        self._style_relay_buttons()
        return card

    def _build_right(self) -> QVBoxLayout:
        right = QVBoxLayout()
        right.setSpacing(16)

        card = Card("CP voltage", "Switches only the EV simulator's relays (from Voltage map); the card's other "
                                  "relays are kept. One switch at a time.")
        self._map_chip = ToneLabel("Chip", "", "neutral")
        card.header.addWidget(self._map_chip, 0, Qt.AlignmentFlag.AlignTop)

        now = QHBoxLayout()
        now.setSpacing(16)
        self._now_value = QLabel("—")
        self._now_value.setStyleSheet(f"font-size: 34px; font-weight: 800; color: {TOKENS['text']};")
        now_text = QVBoxLayout()
        now_text.setSpacing(2)
        key = QLabel("SELECTED ON THE CARD")
        key.setObjectName("FieldKey")
        self._now_state = QLabel("Not connected")
        self._now_state.setObjectName("FieldValue")
        self._now_note = muted_label("From the relays read back from the card. Measure the CP with the scope or a "
                                     "meter to confirm the voltage.")
        self._now_note.setWordWrap(True)
        now_text.addWidget(key)
        now_text.addWidget(self._now_state)
        now_text.addWidget(self._now_note)
        now.addWidget(self._now_value, 0, Qt.AlignmentFlag.AlignTop)
        now.addLayout(now_text, 1)
        card.body.addLayout(now)

        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        self._volt_btns: dict[str, QPushButton] = {}
        for v in vm.VOLTAGES:
            b = QPushButton(f"{v[:-1]} V\n{vm.CP_STATE[v].split(':')[0]}")
            b.setMinimumHeight(84)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(vm.CP_STATE[v])
            b.clicked.connect(lambda _c=False, v=v: self._set_voltage(v))
            buttons.addWidget(b, 1)
            self._volt_btns[v] = b
        card.body.addLayout(buttons)

        self._result = QLabel("")
        self._result.setObjectName("SaveStatus")
        self._result.setWordWrap(True)
        self._result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._result.hide()
        card.body.addWidget(self._result)
        right.addWidget(card)

        log_card = Card("Execution log", "Time, voltage, operation, result and error of every hardware operation. "
                                         "Also written to logs\\ev_simulator.log.")
        clear = make_button("Clear logs", "ghost", "Clear this view (the log file is kept)")
        clear.clicked.connect(lambda: self._log.clear())
        log_card.header.addWidget(clear, 0, Qt.AlignmentFlag.AlignTop)
        self._log = QPlainTextEdit()
        self._log.setObjectName("Log")
        self._log.setReadOnly(True)
        self._log.setFont(mono_font())
        self._log.setMaximumBlockCount(5000)
        log_card.body.addWidget(self._log, 1)
        right.addWidget(log_card, 1)
        return right

    # ================================================================ state

    def _connected(self) -> bool:
        return self._sim is not None and self._sim.card.is_open

    def _update_controls(self) -> None:
        connected = self._connected()
        idle = not self._busy
        for w in (self._port, self._slave, self._baud, self._refresh_btn):
            w.setEnabled(idle and not connected)
        self._connect_btn.setEnabled(idle and not connected)
        self._disconnect_btn.setEnabled(idle and connected)
        self._read_btn.setEnabled(idle and connected)
        self._coils_btn.setEnabled(idle and connected)
        self._method.setEnabled(idle and connected)
        for b in self._relay_btns:                   # a relay can only be toggled from a known state
            b.setEnabled(idle and connected and self._initialized and self._relays is not None)
        for v, b in self._volt_btns.items():
            ready = idle and connected and self._initialized and self._vmap.is_set(v)
            b.setEnabled(ready)
            if not self._vmap.is_set(v):
                b.setToolTip(f"{vm.CP_STATE[v]}. Not set up: choose its relays in Voltage map.")
            elif not connected or not self._initialized:
                b.setToolTip(f"{vm.CP_STATE[v]}. Connect to the card first.")
            else:
                b.setToolTip(f"{vm.CP_STATE[v]}: relays {bits_text(self._vmap.mask(v) or 0)}")
        self._map_btn.setEnabled(idle)

        if not connected:
            self._pill.set_tone("Not connected", "neutral")
        elif self._busy:
            self._pill.set_tone("Working…", "info")
        elif not self._initialized or self._keepalive_fails >= KEEPALIVE_FAILS:
            self._pill.set_tone("Card not answering", "danger")
        else:
            self._pill.set_tone("Connected", "success")

        self._port_chip.set_tone("OPEN" if connected else "CLOSED", "success" if connected else "neutral")
        if not connected:
            self._card_chip.set_tone("—", "neutral")
        elif self._keepalive_fails >= KEEPALIVE_FAILS or not self._initialized:
            self._card_chip.set_tone("NOT ANSWERING", "danger")
        else:
            self._card_chip.set_tone("ANSWERING", "success")
        self._init_chip.set_tone("YES" if connected and self._initialized else "NO",
                                 "success" if connected and self._initialized else "neutral")
        self._show_relays()

    def _show_relays(self) -> None:
        relays = self._relays if self._connected() else None
        self._relay_value.setText("—" if relays is None else f"0x{relays:04X}  {relays:016b}")
        for bit, b in enumerate(self._relay_btns):
            on = relays is not None and bool(relays >> bit & 1)
            b.setChecked(on)
            b.setText(f"{bit}\n{'ON' if on else 'OFF'}" if relays is not None else f"{bit}\n—")
        if relays is None:
            self._now_value.setText("—")
            self._now_state.setText("Not connected" if not self._connected()
                                    else "Unknown: the relays could not be read. Press Read relays.")
            return
        v = self._sim.voltage_of(relays) if self._sim else None
        if v is not None:
            self._now_value.setText(f"{v[:-1]} V")
            self._now_state.setText(vm.CP_STATE[v])
        elif not self._vmap.any_set:
            self._now_value.setText("?")
            self._now_state.setText("Voltage map not set up")
        else:
            self._now_value.setText("?")
            self._now_state.setText(f"No voltage of the map: relays {bits_text(relays & self._vmap.used_mask)}")
        for name, b in self._volt_btns.items():
            b.setProperty("selected", name == v)
            repolish(b)

    def _style_relay_buttons(self) -> None:
        t = TOKENS
        style = (f"QPushButton:checked {{ background: {t['accent_soft']}; color: {t['accent_strong']}; "
                 f"border-color: {t['accent']}; font-weight: 700; }}")
        for b in self._relay_btns:
            b.setStyleSheet(style)
        volt = (f"QPushButton {{ font-size: 18px; font-weight: 700; }}"
                f"QPushButton[selected=\"true\"] {{ background: {t['accent_strong']}; color: #ffffff; "
                f"border-color: {t['accent_strong']}; }}"
                f"QPushButton:disabled {{ background: {t['disabled_bg']}; color: {t['disabled_text']}; "
                f"border-color: {t['border']}; }}")
        for b in getattr(self, "_volt_btns", {}).values():
            b.setStyleSheet(volt)

    def _show_map_status(self) -> None:
        m = self._vmap
        if not m.any_set:
            self._map_chip.set_tone("MAP NOT SET UP", "warning")
        elif m.verified:
            self._map_chip.set_tone("MAP VERIFIED", "success")
        else:
            self._map_chip.set_tone("MAP NOT VERIFIED", "warning")
        self._map_chip.setToolTip(m.verified_note or "Voltage map: which relays give each CP voltage")

    # ================================================================ actions

    def _refresh_ports(self) -> None:
        current = normalise_port(self._port.currentText().split(" — ")[0]) or self._settings.port
        self._port.clear()
        for device, description in available_ports():
            self._port.addItem(f"{device} — {description}", device)
        index = self._port.findData(current)
        if index >= 0:
            self._port.setCurrentIndex(index)
        else:
            self._port.setEditText(current)

    def _chosen_settings(self) -> CardSettings:
        port = normalise_port(self._port.currentText().split(" — ")[0])
        try:
            baud = int(self._baud.currentText().strip())
        except ValueError as exc:
            raise ValueError(f"Baud rate must be a number, not '{self._baud.currentText()}'") from exc
        return CardSettings(port, self._slave.value(), baud)

    def _connect(self) -> None:
        if self._busy or self._connected():
            return
        try:
            card_settings = self._chosen_settings()
        except ValueError as exc:
            self._banner.show_message(str(exc), "danger")
            return
        if not self._start_session(card_settings):
            return
        self._settings = settings_module.Settings(card_settings.port, card_settings.slave_id, card_settings.baudrate)
        settings_module.save(self._settings)
        self._sim = EvSimulator(self._card_factory(card_settings), self._vmap)
        self._initialized = False
        self._keepalive_fails = 0
        self._relays = None
        self._banner.hide()
        self._log_line("-", "Connect", None, f"Opening {card_settings.label}…")
        self._run("Connect", lambda s: s.connect())

    def _disconnect(self) -> None:
        if self._busy or self._sim is None:
            return
        self._timer.stop()
        self._run("Disconnect", lambda s: s.disconnect())

    def _set_voltage(self, voltage: str) -> None:
        self._run("Set voltage", lambda s: s.set_voltage(voltage))

    def _toggle_relay(self, bit: int) -> None:
        if self._relays is None:
            self._show_relays()
            return
        on = not bool(self._relays >> bit & 1)
        method = str(self._method.currentData())
        self._run("Set relay", lambda s: s.set_relay(bit, on, method))

    def _run(self, kind: str, job: Callable[[EvSimulator], OperationResult]) -> None:
        """Start a job the user asked for; ignored while another one is running."""
        if self._busy or self._sim is None:
            self._show_relays()                      # undo a checkable button's own toggle
            return
        sim = self._sim
        self._busy = True
        self._update_controls()
        self._submit.emit(kind, lambda: job(sim))

    def _keepalive(self) -> None:
        if self._busy or self._keepalive_pending or not self._connected() or self._sim is None:
            return
        self._keepalive_pending = True
        sim = self._sim
        self._submit.emit("Keep-alive", sim.keepalive)

    # ================================================================ results

    @Slot(str, object)
    def _on_done(self, kind: str, result: OperationResult) -> None:
        if kind == "Keep-alive":
            self._keepalive_pending = False
            self._on_keepalive(result)
            return
        self._busy = False
        if self._closing:
            return
        if result.status is not None:
            self._status_value.setText(f"0x{result.status:04X}  {result.status:016b}")
        if result.ok:
            self._seen(result)
        if self._sim is not None and kind != "Disconnect":
            self._relays = self._sim.last_relays     # the relay register as last read (None: unknown)

        if kind == "Connect":
            self._initialized = result.ok
            if self._connected():
                self._timer.start()
            else:
                self._sim = None
                self._banner.show_message(result.error or result.message, "danger")
                self._pending_end = ("failed", {"reason": result.error or result.message})
            if not result.ok and self._connected():
                self._banner.show_message(f"{result.message} {result.error} Press Read relays to try again, or "
                                          "Disconnect and check the port, slave ID and baud rate.", "danger")
        elif kind == "Disconnect":
            lost = self._keepalive_fails >= KEEPALIVE_FAILS
            self._pending_end = (("failed", {"reason": "the relay card was not answering"}) if lost
                                 else ("completed", None))
            self._sim = None
            self._initialized = False
            self._relays = None
            self._status_value.setText("—")
            self._seen_value.setText("—")
        elif kind == "Read" and result.ok:
            self._initialized = True
            self._keepalive_fails = 0
            self._banner.hide()
        if result.ok and kind in ("Set voltage", "Set relay", "Read", "Read coils"):
            self._keepalive_fails = 0
        elif not result.ok and not result.busy and self._connected() and self._relays is None:
            self._keepalive_fails = KEEPALIVE_FAILS    # no answer to what the user asked: show it now

        self._log_result(result)
        if self._pending_end is not None:
            status, summary = self._pending_end
            self._pending_end = None
            self._end_session(status, summary)
        self._show_result(result)
        self._update_controls()

    def _on_keepalive(self, result: OperationResult) -> None:
        if result.busy or self._closing or not self._connected():
            return
        if result.ok:
            if self._keepalive_fails >= KEEPALIVE_FAILS:
                self._log_line("-", "Keep-alive", True, "The card answers again.")
                self._banner.hide()
            self._keepalive_fails = 0
            if result.status is not None:
                self._status_value.setText(f"0x{result.status:04X}  {result.status:016b}")
            self._seen(result)
        else:
            self._keepalive_fails += 1
            if self._keepalive_fails == KEEPALIVE_FAILS:
                self._log_line("-", "Keep-alive", False, "The card stopped answering.", result.error)
                self._banner.show_message("The relay card stopped answering (keep-alive). Check the USB-RS485 adapter, "
                                          "the card's power and the A/B wiring. Its relays may still be set.", "danger")
        self._update_controls()

    def _seen(self, result: OperationResult) -> None:
        self._seen_value.setText(result.at.strftime("%H:%M:%S"))

    def _show_result(self, result: OperationResult) -> None:
        if result.operation in ("Keep-alive",):
            return
        text = result.message + (f"  {result.error}" if result.error else "")
        self._result.setText(text)
        self._result.setProperty("tone", "success" if result.ok else ("warning" if result.busy else "danger"))
        repolish(self._result)
        self._result.show()

    # ================================================================ log

    def _log_result(self, result: OperationResult) -> None:
        self._log_line(result.voltage or "-", result.operation, result.ok, result.message, result.error)

    def _log_line(self, voltage: str, operation: str, ok: bool | None, message: str, error: str = "") -> None:
        now = timeutil.now()
        stamp = now.strftime("%H:%M:%S.%f")[:-3]                 # display-only
        verdict, colour = ("", TOKENS["muted"]) if ok is None else (("OK", TOKENS["success"]) if ok
                                                                       else ("FAILED", TOKENS["danger"]))
        line = (f"{stamp}  {voltage:<4} {operation:<12} <b style='color:{colour}'>{verdict:<6}</b> "
                f"{html.escape(message)}")
        if error:
            line += f" <span style='color:{TOKENS['danger']}'>{html.escape(error)}</span>"
        self._log.appendHtml(f"<pre style=\"margin:0; font-family:'Cascadia Mono', Consolas, 'Courier New'\">"
                             f"{line}</pre>")
        LOGGER.info("[%s] %s %s %s %s", voltage, operation, verdict, message, error)
        if self._run_log is not None and not self._run_log.closed:
            text = f"{timeutil.iso(now)}  {voltage:<4} {operation:<12} {verdict:<6} {message}"
            if not self._run_log.write_line(text + (f"  {error}" if error else "")) and self._run_log.write_errors == 1:
                self._banner.show_message(f"LOGGING FAILED: {self._run_log.last_error}. This run is not being "
                                          "recorded; it is marked failed.", "danger")

    # ================================================================ session

    def _start_session(self, card: CardSettings) -> bool:
        """Connect starts a session (D6). No data folder, or the user cancels: no Connect."""
        try:
            rl_ui.require_data_root(parent=self)
            session = Session.start(paths.CODE, "NA", meta={"port": card.port, "slave_id": card.slave_id,
                                                            "baudrate": card.baudrate})
        except DataRootNotSet:
            self._banner.show_message("Choose the Rootline data folder to connect: every run is recorded there.",
                                      "warning")
            return False
        except DataRootUnavailable as exc:
            self._banner.show_message(str(exc), "danger")
            return False
        try:
            self._run_log = SessionFile(session, f"{session.stem}.log")
        except OSError as exc:
            session.finish("failed", {"reason": f"could not create the log: {exc}"})
            self._banner.show_message(f"Could not create the run log in {session.dir}: {exc}", "danger")
            return False
        self._run_session = session
        self._pending_end = None
        return True

    def _end_session(self, status: str, summary: dict | None = None) -> None:
        session, self._run_session = self._run_session, None
        if self._run_log is not None:
            self._run_log.close()
        if session is None:
            return
        try:
            if status == "aborted":
                session.abort((summary or {}).get("reason", "closed"))
            else:
                session.finish(status, summary)
        except OSError as exc:
            LOGGER.error("Could not record the end of the session: %s", exc)

    def emergency_stop(self) -> None:
        """Logoff, shutdown or the console closed (another thread, ~5 s): record 'aborted'."""
        self._end_session("aborted", {"reason": "closed (logoff, shutdown or console window)"})

    # ================================================================ voltage map

    def _edit_map(self) -> None:
        if self._busy:
            return
        dialog = VoltageMapDialog(self._vmap, self._relays if self._connected() else None, self)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.result_map is None:
            return
        try:
            target = paths.user_voltage_map_file()
            target.parent.mkdir(parents=True, exist_ok=True)
            vm.save(dialog.result_map, target)
        except (OSError, vm.VoltageMapError) as exc:
            self._banner.show_message(f"The voltage map was not saved: {exc}", "danger")
            return
        self._vmap = dialog.result_map
        if self._sim is not None:
            self._sim.vmap = self._vmap
        states = ", ".join(f"{v} = {bits_text(self._vmap.mask(v) or 0)}" if self._vmap.is_set(v) else f"{v} = not set"
                           for v in vm.VOLTAGES)
        self._log_line("-", "Voltage map", True, f"Saved: {states}. "
                       f"{'Verified' if self._vmap.verified else 'NOT verified'}.")
        self._show_map_status()
        self._update_controls()

    # ================================================================ close

    def closeEvent(self, event: QCloseEvent) -> None:     # noqa: N802 - Qt
        self._closing = True
        self._timer.stop()
        sim = self._sim
        if sim is not None:
            self._submit.emit("Disconnect", sim.disconnect)
        self._thread.quit()
        self._thread.wait(15000)                  # a switch that is timing out takes a few seconds
        self._end_session("aborted", {"reason": "window closed"})
        super().closeEvent(event)


class VoltageMapDialog(QDialog):
    """Choose the relays that are on for each voltage. ``result_map`` is set on Save."""

    def __init__(self, current: vm.VoltageMap, relays_now: int | None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Voltage map")
        self.result_map: vm.VoltageMap | None = None
        self._loaded = current
        self._relays_now = relays_now
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        intro = muted_label("Tick the relay bits that are ON for each CP voltage (bit numbers as in main.py). "
                            "Find them with 'Relays, one by one' while measuring the CP, then use "
                            "'Use current relays'. Untick 'Set up' for a voltage you don't use yet.")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        grid = QGridLayout()
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(8)
        head = QLabel("SET UP")
        head.setObjectName("FieldKey")
        grid.addWidget(head, 0, 1)
        for bit in range(RELAY_COUNT):
            h = QLabel(str(bit))
            h.setObjectName("FieldKey")
            h.setAlignment(Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(h, 0, bit + 2)
        self._use: dict[str, QCheckBox] = {}
        self._bits: dict[str, list[QCheckBox]] = {}
        for row, v in enumerate(vm.VOLTAGES, start=1):
            name = QLabel(f"{v[:-1]} V")
            name.setObjectName("RowTitle")
            name.setToolTip(vm.CP_STATE[v])
            use = QCheckBox()
            use.setToolTip(f"Use {v}")
            bits = current.states[v]
            use.setChecked(bits is not None)
            boxes = []
            for bit in range(RELAY_COUNT):
                box = QCheckBox()
                box.setChecked(bits is not None and bit in bits)
                box.setToolTip(f"{v}: relay bit {bit} ON")
                grid.addWidget(box, row, bit + 2, Qt.AlignmentFlag.AlignCenter)
                boxes.append(box)
            use.toggled.connect(lambda on, boxes=boxes: [b.setEnabled(on) for b in boxes])
            for b in boxes:
                b.setEnabled(use.isChecked())
            take = make_button("Use current relays", "secondary",
                               "Copy the relays read from the card now" if relays_now is not None
                               else "Connect to the card first")
            take.setEnabled(relays_now is not None)
            take.clicked.connect(lambda _c=False, v=v: self._take(v))
            grid.addWidget(name, row, 0)
            grid.addWidget(use, row, 1, Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(take, row, RELAY_COUNT + 2)
            self._use[v] = use
            self._bits[v] = boxes
        layout.addLayout(grid)

        failure = QHBoxLayout()
        failure_label = QLabel("IF A SWITCH FAILS")
        failure_label.setObjectName("FieldKey")
        self._on_failure = QComboBox()
        self._on_failure.addItem("Leave the relays as they are, and report them", None)
        for v in vm.VOLTAGES:
            self._on_failure.addItem(f"Go back to {v[:-1]} V ({vm.CP_STATE[v].split(':')[0]})", v)
        self._on_failure.setCurrentIndex(max(0, self._on_failure.findData(current.on_failure)))
        self._on_failure.setToolTip("Only if you know which state is safe for your set-up.")
        failure.addWidget(failure_label)
        failure.addWidget(self._on_failure, 1)
        layout.addLayout(failure)

        self._verified = QCheckBox("Verified: I measured the CP voltage of each state set up here")
        self._verified.setChecked(current.verified)
        self._note = QLineEdit(current.verified_note)
        self._note.setPlaceholderText("How it was verified, e.g. 'DSOX1204A CH1, 2026-12-07: 11.9 / 8.9 / 5.9 V'")
        layout.addWidget(self._verified)
        layout.addWidget(self._note)

        self._error = QLabel("")
        self._error.setObjectName("InputError")
        self._error.setWordWrap(True)
        layout.addWidget(self._error)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _take(self, voltage: str) -> None:
        if self._relays_now is None:
            return
        self._use[voltage].setChecked(True)
        for bit, box in enumerate(self._bits[voltage]):
            box.setChecked(bool(self._relays_now >> bit & 1))

    def build(self) -> vm.VoltageMap:
        states = {v: (frozenset(b for b, box in enumerate(self._bits[v]) if box.isChecked())
                      if self._use[v].isChecked() else None) for v in vm.VOLTAGES}
        verified = self._verified.isChecked()
        if states != self._loaded.states and self._loaded.verified:
            verified = False                       # the relays changed: the old measurement no longer holds
        return vm.VoltageMap(states, verified, self._note.text().strip(), self._on_failure.currentData())

    def _save(self) -> None:
        try:
            self.result_map = self.build()
        except vm.VoltageMapError as exc:
            self._error.setText(str(exc))
            return
        self.accept()
