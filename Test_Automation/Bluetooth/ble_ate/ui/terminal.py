"""TX/RX terminal: send commands to the TX characteristic, show RX notifications."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime
from html import escape

from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QCompleter,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import config
from ..codec import is_text, parse_hex, to_hex, to_text
from ..commands.model import FUNCTIONS, PREFIX_BYTES, CommandDefinition
from ..commands.runner import CommandResult
from .theme import TOKENS
from .widgets import Card, ToneLabel, make_button, muted_label


@dataclass(frozen=True)
class _Entry:
    stamp: str
    kind: str  # "TX", "RX", "RES" (command result) or "SYS"
    data: bytes = b""
    note: str = ""  # SYS/RES: the message; RX: source label when not the configured RX
    ok: bool = True  # RES only


class CommandBar(QWidget):
    """Saved-command picker with Get / Set actions."""

    get_requested = Signal(object)  # CommandDefinition
    set_requested = Signal(object)  # CommandDefinition

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self._combo = QComboBox()
        self._combo.setMinimumWidth(320)
        # Searchable: type any part of the name or header to filter the list.
        self._combo.setEditable(True)
        self._combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._combo.lineEdit().setPlaceholderText("Search commands…")
        completer = self._combo.completer()
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self._combo.currentIndexChanged.connect(self._refresh)
        self._get_btn = make_button("Get", "primary", "Send the read frame and parse the response")
        self._get_btn.clicked.connect(lambda: self._emit(self.get_requested))
        self._set_btn = make_button("Set…", tooltip="Send the write frame with a value")
        self._set_btn.clicked.connect(lambda: self._emit(self.set_requested))
        self._status = muted_label()
        layout.addWidget(muted_label("Command"))
        layout.addWidget(self._combo)
        layout.addWidget(self._get_btn)
        layout.addWidget(self._set_btn)
        layout.addStretch(1)
        layout.addWidget(self._status)
        self._enabled = False
        self._busy = False
        self._refresh()

    def set_commands(self, commands: list[CommandDefinition]) -> None:
        current = self.current()
        self._combo.blockSignals(True)
        self._combo.clear()
        for command in commands:
            self._combo.addItem(f"{command.name}  ·  {command.header}", command)
            tip = f"{command.category}\n{command.description}" if command.category else command.description
            self._combo.setItemData(self._combo.count() - 1, tip, Qt.ItemDataRole.ToolTipRole)
        if not commands:
            self._combo.addItem("No commands. Add them with Commands.", None)
        if current is not None:
            index = next((i for i in range(self._combo.count())
                          if getattr(self._combo.itemData(i), "id", None) == current.id), 0)
            self._combo.setCurrentIndex(index)
        self._combo.blockSignals(False)
        self._refresh()

    def current(self) -> CommandDefinition | None:
        data = self._combo.currentData()
        return data if isinstance(data, CommandDefinition) else None

    def set_state(self, enabled: bool, busy: bool) -> None:
        self._enabled, self._busy = enabled, busy
        self._refresh()

    def _emit(self, signal: Signal) -> None:
        command = self.current()
        if command is not None and self._enabled and not self._busy:
            signal.emit(command)

    def _refresh(self) -> None:
        command = self.current()
        ready = self._enabled and not self._busy and command is not None
        self._get_btn.setEnabled(ready and command is not None and command.readable)
        self._set_btn.setEnabled(ready and command is not None and command.writable)
        if command is not None:
            read, write = FUNCTIONS[command.read_function], FUNCTIONS[command.write_function]
            self._get_btn.setToolTip(f"Send {read.label} ({read.code:02X}) and parse the response"
                                     if command.readable else "Write Only command: nothing to read")
            self._set_btn.setToolTip(f"Send {write.label} ({write.code:02X}) with a value"
                                     if command.writable else "Read Only command: Set is not allowed")
        self._combo.setEnabled(self._enabled)
        self._status.setText("Waiting for response…" if self._busy else "")


class HistoryLineEdit(QLineEdit):
    """Line edit with shell-style Up/Down command history."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._history: deque[str] = deque(maxlen=config.COMMAND_HISTORY_SIZE)
        self._cursor = 0

    def remember(self, command: str) -> None:
        if command and (not self._history or self._history[-1] != command):
            self._history.append(command)
        self._cursor = len(self._history)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 - Qt override
        if event.key() == Qt.Key.Key_Up and self._history:
            self._cursor = max(0, self._cursor - 1)
            self.setText(self._history[self._cursor])
        elif event.key() == Qt.Key.Key_Down and self._history:
            self._cursor = min(len(self._history), self._cursor + 1)
            self.setText(self._history[self._cursor] if self._cursor < len(self._history) else "")
        else:
            super().keyPressEvent(event)


class TerminalPanel(Card):
    send_requested = Signal(object)  # bytes, raw write; see BleController.tx_sent
    frame_requested = Signal(object)  # bytes, hex command frame (header + function + payload)

    _PLACEHOLDER, _SESSION = 0, 1

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Terminal", parent=parent)
        self._entries: deque[_Entry] = deque(maxlen=config.TERMINAL_MAX_ENTRIES)
        self._rx_buffer = bytearray()
        self._rx_stamp = ""
        self._rx_source = "RX"
        self._tx_bytes = 0
        self._rx_bytes = 0
        self._can_send = False
        self._busy = False
        self.command_bar = CommandBar()

        self._rx_flush = QTimer(self)
        self._rx_flush.setSingleShot(True)
        self._rx_flush.setInterval(config.RX_COALESCE_MS)
        self._rx_flush.timeout.connect(self._flush_rx)

        self._tx_chip = ToneLabel("Chip")
        self._rx_chip = ToneLabel("Chip")
        self._hex_view = QCheckBox("Hex view")
        self._hex_view.toggled.connect(self._rerender)
        self._clear_btn = make_button("Clear", "ghost", "Clear the terminal")
        self._clear_btn.clicked.connect(self.clear)
        for widget in (self._tx_chip, self._rx_chip, self._hex_view, self._clear_btn):
            self.header.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_placeholder())
        self._stack.addWidget(self._build_session())
        self.body.addWidget(self._stack, 1)
        self.set_session(False)

    # ---- layout -------------------------------------------------------------

    def _build_placeholder(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addStretch(1)
        title = QLabel("No device connected")
        title.setObjectName("EmptyTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint = muted_label("Scan, select a device and connect.\nThe TX / RX terminal opens here.")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)
        layout.addWidget(hint)
        layout.addStretch(2)
        return page

    def _build_session(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(self.command_bar)

        self._transcript = QPlainTextEdit()
        self._transcript.setObjectName("Terminal")
        self._transcript.setReadOnly(True)
        self._transcript.setMaximumBlockCount(config.TERMINAL_MAX_ENTRIES * 2)
        layout.addWidget(self._transcript, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        self._format = QComboBox()
        self._format.addItems(["Text", "Hex"])
        self._format.setToolTip("How the command is encoded before it is written to TX")
        self._format.currentTextChanged.connect(self._on_format_changed)
        self._input = HistoryLineEdit()
        self._input.setObjectName("CommandInput")
        self._input.returnPressed.connect(self._send)
        self._input.textChanged.connect(self._clear_input_error)
        self._ending = QComboBox()
        for label, ending in config.LINE_ENDINGS:
            self._ending.addItem(label, ending)
        self._ending.setCurrentText(config.DEFAULT_LINE_ENDING)
        self._ending.setToolTip("Line ending appended to text commands")
        self._send_btn = make_button("Send", "primary", "Write the command to the TX characteristic (Enter)")
        self._send_btn.clicked.connect(self._send)
        row.addWidget(self._format)
        row.addWidget(self._input, 1)
        row.addWidget(self._ending)
        row.addWidget(self._send_btn)
        layout.addLayout(row)

        foot = QHBoxLayout()
        self._input_error = QLabel()
        self._input_error.setObjectName("InputError")
        self._counters = muted_label()
        foot.addWidget(self._input_error, 1)
        foot.addWidget(self._counters)
        layout.addLayout(foot)
        self._format.setCurrentText(config.DEFAULT_INPUT_FORMAT)
        self._on_format_changed(self._format.currentText())
        return page

    # ---- session state ------------------------------------------------------

    def set_session(self, connected: bool, device: str = "") -> None:
        """Show the terminal for a new connection, or the placeholder when disconnected."""
        self._rx_flush.stop()
        self._flush_rx()
        if connected:
            self._stack.setCurrentIndex(self._SESSION)
            self._add(_Entry(self._now(), "SYS", note=f"Connected to {device}. Verifying TX / RX…"))
            self.set_io(False, False, pending=True)
        else:
            if self._stack.currentIndex() == self._SESSION and self._entries:
                self._add(_Entry(self._now(), "SYS", note="Disconnected."))
            self._stack.setCurrentIndex(self._PLACEHOLDER)
            self._tx_chip.hide()
            self._rx_chip.hide()
            self._can_send = False
            self._busy = False
            for widget in (self._input, self._send_btn, self._format, self._ending):
                widget.setEnabled(False)
            self.command_bar.set_state(False, False)
        self._hex_view.setVisible(connected)
        self._clear_btn.setVisible(connected)

    def set_reconnecting(self, attempt: int = 0) -> None:
        """Link lost: keep the transcript, disable sending until the device is back."""
        if attempt == 0:
            self._rx_flush.stop()
            self._flush_rx()
            self._add(_Entry(self._now(), "SYS", note="Connection lost. Reconnecting automatically…"))
        self._can_send = False
        self._busy = False
        for widget in (self._input, self._send_btn, self._format, self._ending):
            widget.setEnabled(False)
        self.command_bar.set_state(False, False)
        label = f"Reconnecting… (attempt {attempt})" if attempt else "Reconnecting…"
        self._tx_chip.set_tone(label, "warning")
        self._tx_chip.show()
        self._rx_chip.hide()

    def set_io(self, can_send: bool, receiving: bool, pending: bool = False) -> None:
        self._can_send = can_send
        self._tx_chip.show()
        self._rx_chip.show()
        if pending:
            self._tx_chip.set_tone("TX …", "info")
            self._rx_chip.set_tone("RX …", "info")
        else:
            self._tx_chip.set_tone("TX ready" if can_send else "TX unavailable",
                                   "success" if can_send else "danger")
            self._rx_chip.set_tone("RX listening" if receiving else "RX unavailable",
                                   "success" if receiving else "danger")
            if can_send:
                self._add(_Entry(self._now(), "SYS",
                                 note="Ready. Pick a command and press Get, or type a hex frame and press Enter."))
            else:
                self._add(_Entry(self._now(), "SYS", note="TX characteristic not usable; sending is disabled."))
        self._input.setEnabled(can_send)
        self._send_btn.setEnabled(can_send and not self._busy)
        self._format.setEnabled(can_send)
        self._ending.setEnabled(can_send and self._format.currentText() == "Text")
        self.command_bar.set_state(can_send, self._busy)
        if can_send:
            self._input.setFocus()

    def set_commands(self, commands: list[CommandDefinition]) -> None:
        self.command_bar.set_commands(commands)

    @Slot(bool)
    def set_command_busy(self, busy: bool, reason: str = "") -> None:
        """While a command awaits its response (here or in the BLE Command Function window),
        further commands are held off. ``reason`` says why, for the tooltip and the input message."""
        self._busy = busy
        self._busy_reason = reason if busy else ""
        self._send_btn.setEnabled(self._can_send and not busy)
        self._send_btn.setToolTip(self._busy_reason)
        self.command_bar.set_state(self._can_send, busy)

    @Slot(object)
    def append_result(self, result: CommandResult) -> None:
        # Show the raw RX line before the result it produced.
        self._rx_flush.stop()
        self._flush_rx()
        self._add(_Entry(self._now(), "RES", note=result.summary(), ok=result.ok))

    @Slot(object)
    def append_tx(self, data: bytes) -> None:
        self._tx_bytes += len(data)
        self._add(_Entry(self._now(), "TX", data))

    @Slot(object, str)
    def append_rx(self, data: bytes, source: str = "RX") -> None:
        if self._rx_buffer and source != self._rx_source:
            self._rx_flush.stop()
            self._flush_rx()
        if not self._rx_buffer:
            self._rx_stamp = self._now()
            self._rx_source = source
        self._rx_buffer.extend(data)
        self._rx_bytes += len(data)
        self._rx_flush.start()

    @Slot(str)
    def append_error(self, message: str) -> None:
        self._add(_Entry(self._now(), "SYS", note=message))

    @Slot()
    def clear(self) -> None:
        self._entries.clear()
        self._transcript.clear()
        self._tx_bytes = self._rx_bytes = 0
        self._update_counters()

    # ---- internals ----------------------------------------------------------

    @Slot()
    def _send(self) -> None:
        if not self._can_send:
            return
        raw = self._input.text()
        hex_mode = self._format.currentText() == "Hex"
        if hex_mode:
            try:
                data = parse_hex(raw)
            except ValueError as exc:
                self._input_error.setText(str(exc))
                return
        else:
            data = raw.encode("utf-8") + self._ending.currentData()
        if not data:
            return
        if self._busy:
            self._input_error.setText(getattr(self, "_busy_reason", "") or "Wait for the current command's response.")
            return
        self._input.remember(raw)
        self._input.clear()
        if hex_mode and len(data) >= PREFIX_BYTES:
            self.frame_requested.emit(data)  # header + function: matched and parsed
        else:
            self.send_requested.emit(data)

    @Slot(str)
    def _on_format_changed(self, fmt: str) -> None:
        hex_mode = fmt == "Hex"
        self._input.setPlaceholderText("Hex bytes, e.g. AA 55 01 0D" if hex_mode
                                       else "Type a command and press Enter")
        self._ending.setEnabled(self._can_send and not hex_mode)
        self._clear_input_error()

    @Slot()
    def _clear_input_error(self) -> None:
        self._input_error.clear()

    @Slot()
    def _flush_rx(self) -> None:
        if self._rx_buffer:
            source = "" if self._rx_source == "RX" else self._rx_source
            self._add(_Entry(self._rx_stamp, "RX", bytes(self._rx_buffer), note=source))
            self._rx_buffer.clear()

    def _add(self, entry: _Entry) -> None:
        self._entries.append(entry)
        self._transcript.appendHtml(self._render(entry))
        self._update_counters()

    @Slot()
    def _rerender(self) -> None:
        self._transcript.setPlainText("")
        for entry in self._entries:
            self._transcript.appendHtml(self._render(entry))

    def _render(self, entry: _Entry) -> str:
        stamp = f'<span style="color:{TOKENS["muted"]}">{entry.stamp}</span>'
        if entry.kind == "SYS":
            return f'{stamp}&nbsp;&nbsp;<span style="color:{TOKENS["muted"]}"><i>{escape(entry.note)}</i></span>'
        if entry.kind == "RES":
            colour = TOKENS["success"] if entry.ok else TOKENS["danger"]
            mark = "✓" if entry.ok else "✕"
            return (f'{stamp}&nbsp;&nbsp;<span style="color:{colour};font-weight:700">'
                    f'{mark}&nbsp;&nbsp;{escape(entry.note)}</span>')
        colour = TOKENS["accent_strong"] if entry.kind == "TX" else TOKENS["success"]
        arrow = "TX&nbsp;→" if entry.kind == "TX" else "RX&nbsp;←"
        if entry.kind == "RX" and entry.note:  # arrived on a characteristic other than RX
            arrow += f'&nbsp;<span style="font-weight:400">[{escape(entry.note)}]</span>'
        # Binary payloads are always shown as hex; text ones follow the Hex view toggle.
        as_hex = self._hex_view.isChecked() or not is_text(entry.data)
        payload = to_hex(entry.data) if as_hex else to_text(entry.data)
        body = escape(payload or " ").replace("\n", "<br>" + "&nbsp;" * 22)
        return (f'{stamp}&nbsp;&nbsp;<span style="color:{colour};font-weight:700">{arrow}</span>'
                f'&nbsp;&nbsp;<span style="color:{TOKENS["text"]}">{body}</span>')

    def _update_counters(self) -> None:
        self._counters.setText(f"TX {self._tx_bytes} B · RX {self._rx_bytes} B")

    @staticmethod
    def _now() -> str:
        return datetime.now().strftime("%H:%M:%S.%f")[:-3]  # display-only
