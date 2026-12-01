"""The command detail panel: registry fields, then GET / SET / Send controls (spec 3.3, 3.4).

Every control builds its frame(s) with the same functions the raw frame editor shows, so the
editor always holds exactly what the last-used control would send.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from PySide6.QtCore import QRegularExpression, Qt
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ...ui.theme import TOKENS, mono_font
from ...ui.widgets import Card, ToneLabel, make_button, muted_label, repolish
from .. import codec, operations
from ..registry import FIELD_KEYS, NOT_SPECIFIED, Command, SubOption
from ..service import Outcome, Result

ECHO_BANNER = "SpinAir LC: Echo only. The reply only confirms reception; no value or action."
UNDEFINED_BANNER = "Access not defined in command sheet. GET is allowed; SET needs Advanced."
SHOWN_FIELDS = ("id", "name", "category", "sheet_group", "access_sheet", "access_class", "d3_raw", "fields",
                "data_type", "unit", "range_default", "valid_values", "description", "dependencies", "notes",
                "errors", "side_effect", "lc_status", "example_frame_sheet", "doc_ref")


class Actions(Protocol):
    def run_get(self, command: Command, sub: int, request_data: bytes) -> str: ...
    def run_send(self, command: Command, op: str, frames: list[bytes], verify: bool = False,
                 preview: bool = False) -> str: ...
    def run_raw(self, frame: bytes) -> str: ...


def _status(text: str, tone: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("SaveStatus")
    label.setWordWrap(True)
    label.setProperty("tone", tone)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


class ByteEdit(QLineEdit):
    """One data byte as two hex digits."""

    def __init__(self, value: int = 0, parent: QWidget | None = None) -> None:
        super().__init__(f"{value:02X}", parent)
        self.setValidator(QRegularExpressionValidator(QRegularExpression("[0-9A-Fa-f]{0,2}"), self))
        self.setMaximumWidth(44)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFont(mono_font(13))

    def value(self) -> int:
        text = self.text().strip()
        if not text:
            raise codec.CodecError("Every byte box needs two hex digits.")
        return int(text, 16)

    def set_value(self, value: int) -> None:
        self.setText(f"{value:02X}")


class ByteRow(QWidget):
    """D4..D7 (or a whole frame) as hex byte boxes, optionally labelled."""

    def __init__(self, values: bytes, labels: tuple[str, ...] = (), parent: QWidget | None = None) -> None:
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(2)
        self.edits = [ByteEdit(v) for v in values]
        for i, edit in enumerate(self.edits):
            if labels:
                tag = muted_label(labels[i])
                tag.setAlignment(Qt.AlignmentFlag.AlignCenter)
                grid.addWidget(tag, 0, i)
            grid.addWidget(edit, 1, i)
        grid.setColumnStretch(len(self.edits), 1)

    def data(self) -> bytes:
        return bytes(e.value() for e in self.edits)

    def set_data(self, data: bytes) -> None:
        for edit, value in zip(self.edits, data):
            edit.set_value(value)

    def changed(self, fn: Callable[[], None]) -> None:
        for edit in self.edits:
            edit.textEdited.connect(lambda _t: fn())


def _sub_combo(options: tuple[SubOption, ...]) -> QComboBox:
    combo = QComboBox()
    for option in options:
        combo.addItem(option.text, option.value)
    return combo


class DetailPanel(QScrollArea):
    def __init__(self, actions: Actions, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._actions = actions
        self.setWidgetResizable(True)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.command: Command | None = None
        self._connected = False
        self._advanced = False
        self._blocked = ""
        self._raw_source = "get"
        self._clear()

    # ---- context ------------------------------------------------------------

    def set_context(self, connected: bool, advanced: bool, blocked: str) -> None:
        self._connected, self._advanced, self._blocked = connected, advanced, blocked
        self._refresh()

    def show_outcome(self, outcome: Outcome) -> None:
        if self.command is None or not outcome.title.endswith(" " + self.command.id):
            return                      # titles are "<operation> <command id>"
        tone = "success" if outcome.result.good else "warning" if outcome.result is Result.ECHO else "danger"
        self._result.setText(f"{outcome.result.value}: {outcome.text}")
        self._result.setProperty("tone", tone)
        self._result.setVisible(True)
        repolish(self._result)
        last = next((e for e in reversed(outcome.entries) if e.details), None)
        self._details.setText("\n".join(last.details) if last else "")
        self._details.setVisible(bool(last))

    # ---- building -------------------------------------------------------------

    def _clear(self) -> None:
        body = QWidget()
        self._layout = QVBoxLayout(body)
        self._layout.setContentsMargins(4, 4, 8, 4)
        self._layout.setSpacing(10)
        self.setWidget(body)
        self._get_btn = self._set_btn = self._verify_btn = self._send_btn = self._raw_btn = None
        # the previous command's raw editor was deleted with its page; the new one is built last
        self._raw: ByteRow | None = None
        self._raw_note: QLabel | None = None
        self._result = _status("", "info")
        self._result.setVisible(False)
        self._details = QLabel()
        self._details.setFont(mono_font(12))
        self._details.setWordWrap(True)
        self._details.setVisible(False)
        self._set_builder: Callable[[], list[bytes]] | None = None
        self._action_builder: Callable[[], bytes] | None = None
        self._get_builder: Callable[[], bytes] | None = None
        self._preview: QLabel | None = None
        self._range_warn: QLabel | None = None

    def show_command(self, command: Command) -> None:
        self.command = command
        self._clear()
        lay = self._layout
        title = QLabel(command.label)
        title.setObjectName("EmptyTitle")
        title.setWordWrap(True)
        title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(title)
        chips = QHBoxLayout()
        chips.addWidget(ToneLabel("Chip", command.access_class, "accent" if command.access_class == "RW" else "neutral"))
        chips.addWidget(ToneLabel("Chip", command.raw.get("lc_status") or command.ui_state,
                                  "warning" if command.echo_only else "danger" if command.other_model else "success"))
        if command.confirm_before_send:
            chips.addWidget(ToneLabel("Chip", "⚠ confirm before send", "warning"))
        chips.addStretch(1)
        lay.addLayout(chips)
        if command.other_model:
            lay.addWidget(_status("Not in SpinAir LC firmware: GET / SET are disabled. Send raw is possible "
                                  "only with Advanced on.", "danger"))
        if command.echo_only:
            lay.addWidget(_status(ECHO_BANNER, "warning"))
        if command.undefined_access:
            lay.addWidget(_status(UNDEFINED_BANNER, "warning"))
        if note := operations.COMMAND_NOTES.get(command.code):
            lay.addWidget(_status(note, "info"))
        if command.side_effect:
            lay.addWidget(_status(f"Side effect: {command.side_effect}", "warning"))

        if command.get_capable or command.get:
            lay.addWidget(self._build_get(command))
        if operations.is_ascii_command(command) and (command.set or command.undefined_access):
            lay.addWidget(self._build_ascii(command))
        elif command.is_action and (command.set or command.undefined_access):
            lay.addWidget(self._build_action(command))
        elif command.set or command.undefined_access:
            lay.addWidget(self._build_set(command))
        lay.addWidget(self._result)
        lay.addWidget(self._details)
        lay.addWidget(self._build_raw(command))
        lay.addWidget(self._build_fields(command))
        lay.addStretch(1)
        self._raw_source = "get" if self._get_builder else "set" if self._set_builder else "action"
        self._sync_raw()
        self._refresh()

    def _build_fields(self, command: Command) -> Card:
        card = Card("Command sheet")
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setHorizontalSpacing(12)
        for key in SHOWN_FIELDS:
            value = QLabel(command.text(key))
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            if value.text() == NOT_SPECIFIED:
                value.setObjectName("Muted")
            key_label = QLabel(key)
            key_label.setObjectName("FieldKey")
            form.addRow(key_label, value)
        card.body.addLayout(form)
        return card

    # ---- GET ------------------------------------------------------------------

    def _build_get(self, command: Command) -> Card:
        card = Card("GET", "Reads the value. Decoded with the command's data type and unit.")
        row = QHBoxLayout()
        self._get_btn = make_button("GET", "primary")
        if not command.get_options:
            card.body.addWidget(muted_label(f"No GET sub-index: {NOT_SPECIFIED.lower()}. Use the raw frame editor."))
            self._get_btn.setEnabled(False)
            return card
        combo = _sub_combo(command.get_options)
        row.addWidget(QLabel("D3"))
        row.addWidget(combo)
        request: ByteRow | None = None
        if command.code in codec.GET_WITH_REQUEST_DATA:
            labels = tuple(f"{k} {command.fields.get(k, '')[:14]}".strip() for k in FIELD_KEYS)
            request = ByteRow(bytes(4), labels)
            request.changed(self._on_get_edited)
        subs = operations.ascii_get_subs(command)
        if subs:
            combo.setEnabled(False)
            card.body.addWidget(muted_label("Reads sub-indices " + ", ".join(f"0x{s:02X}" for s in subs)
                                            + " in turn and joins the characters."))
        row.addStretch(1)
        row.addWidget(self._get_btn)
        card.body.addLayout(row)
        if request is not None:
            card.body.addWidget(request)
        if command.code in operations.READ_ALL_SKIP:
            card.body.addWidget(muted_label(f"Not included in Read all: {operations.READ_ALL_SKIP[command.code]}."))

        def frame() -> bytes:
            return codec.get_frame(command.code, int(combo.currentData()), request.data() if request else bytes(4))

        self._get_builder = frame
        combo.currentIndexChanged.connect(lambda _i: self._on_get_edited())

        def run() -> None:
            try:
                f = frame()
            except codec.CodecError as exc:
                self._say(str(exc), "danger")
                return
            self._raw_source = "get"
            self._sync_raw()
            self._say_result(self._actions.run_get(command, f[3], f[4:8]))

        self._get_btn.clicked.connect(run)
        return card

    def _on_get_edited(self) -> None:
        self._raw_source = "get"
        self._sync_raw()

    # ---- SET (value) -------------------------------------------------------------

    def _build_set(self, command: Command) -> Card:
        card = Card("SET", "Writes the value. SET + Verify reads it back and compares.")
        self._set_btn = make_button("SET", "primary")
        self._verify_btn = make_button("SET + Verify")
        mode = command.set_input
        if not command.set_options or mode is None:
            why = ("no SET sub-index" if not command.set_options else "no SET input type")
            card.body.addWidget(muted_label(f"SET is unavailable: {why} ({NOT_SPECIFIED.lower()}). "
                                            "Use the raw frame editor."))
            self._set_btn.setEnabled(False)
            self._verify_btn.setEnabled(False)
            self._set_builder = None
            return card
        top = QHBoxLayout()
        combo = _sub_combo(command.set_options)
        top.addWidget(QLabel("D3"))
        top.addWidget(combo)
        combo.setEnabled(len(command.set_options) > 1)
        top.addStretch(1)
        card.body.addLayout(top)
        data_fn = self._value_input(command, mode, card)
        self._range_warn = muted_label()
        self._range_warn.setStyleSheet(f"color: {TOKENS['warning']};")
        card.body.addWidget(self._range_warn)
        if command.code in operations.CLAMPED_CODES:
            card.body.addWidget(muted_label("Out-of-range values are replaced by the charger: a GET follows "
                                            "every SET to show the value applied."))

        def frames() -> list[bytes]:
            return [codec.build_frame(command.code, int(combo.currentData()), data_fn())]

        self._set_builder = frames
        combo.currentIndexChanged.connect(lambda _i: self._on_set_edited())
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self._verify_btn)
        buttons.addWidget(self._set_btn)
        card.body.addLayout(buttons)
        self._set_btn.clicked.connect(lambda: self._run_set(command, False))
        self._verify_btn.clicked.connect(lambda: self._run_set(command, True))
        return card

    def _value_input(self, command: Command, mode: str, card: Card) -> Callable[[], bytes]:
        """The SET input widget for ``set_input`` (spec 3.4); returns a D4..D7 builder."""
        if mode in ("float32", "uint32"):
            edit = QLineEdit()
            edit.setPlaceholderText("value" + (" (decimal, or 0x… hex)" if mode == "uint32" else ""))
            row = QHBoxLayout()
            row.addWidget(QLabel("Value"))
            row.addWidget(edit, 1)
            unit = command.raw.get("unit")
            if unit:
                row.addWidget(muted_label(unit[:40]))
            card.body.addLayout(row)
            edit.textEdited.connect(lambda _t: self._on_set_edited())

            def data() -> bytes:
                text = edit.text().strip()
                if not text:
                    raise codec.CodecError("Enter a value.")
                try:
                    number = float(text) if mode == "float32" else int(text, 0)
                except ValueError:
                    raise codec.CodecError(f"{text!r} is not a {'number' if mode == 'float32' else 'whole number'}.") from None
                self._warn_range(command, float(number))
                return codec.encode_float32(number) if mode == "float32" else codec.encode_uint32(int(number))
            return data
        if mode == "uint8_d7":
            edit = QLineEdit()
            edit.setPlaceholderText("0-255 (or 0x…)")
            row = QHBoxLayout()
            row.addWidget(QLabel("D7"))
            row.addWidget(edit, 1)
            sel = operations.selector(command)
            if sel:
                choices = QComboBox()
                choices.addItem("choose…", None)
                for option in sel.choices:
                    choices.addItem(option.text, option.value)
                choices.currentIndexChanged.connect(
                    lambda _i: choices.currentData() is not None and (edit.setText(str(choices.currentData())),
                                                                      self._on_set_edited()))
                row.addWidget(choices)
            card.body.addLayout(row)
            edit.textEdited.connect(lambda _t: self._on_set_edited())

            def data() -> bytes:
                text = edit.text().strip()
                try:
                    value = int(text, 0)
                except ValueError:
                    raise codec.CodecError("Enter D7 as 0-255.") from None
                self._warn_range(command, float(value))
                return codec.encode_uint8_d7(value)
            return data
        if mode == "byte_fields":
            grid = QFormLayout()
            edits: dict[str, QLineEdit] = {}
            default = codec.default_data(command)
            for i, key in enumerate(FIELD_KEYS):
                name = command.fields.get(key)
                if name is None:
                    continue
                edit = QLineEdit(str(default[i]))
                edit.setToolTip("Decimal 0-255, or hex as 0x…")
                edit.textEdited.connect(lambda _t: self._on_set_edited())
                grid.addRow(QLabel(f"{key}  {name}"), edit)
                edits[key] = edit
            card.body.addLayout(grid)

            def data() -> bytes:
                return codec.encode_byte_fields({k: codec.parse_byte(e.text()) for k, e in edits.items()})
            return data
        # raw_hex (and anything else): four hex byte boxes with the sheet text as help
        labels = tuple(f"{k}" for k in FIELD_KEYS)
        row_widget = ByteRow(codec.default_data(command), labels)
        row_widget.changed(self._on_set_edited)
        card.body.addWidget(row_widget)
        help_lines = [f"{k}: {v}" for k, v in command.fields.items()]
        help_lines.append(f"Data type: {command.data_type or NOT_SPECIFIED}")
        card.body.addWidget(muted_label("\n".join(help_lines)))
        sel = operations.selector(command)
        if sel and sel.byte in FIELD_KEYS:
            card.body.addWidget(self._selector_combo(sel, row_widget, self._on_set_edited))
        return row_widget.data

    def _selector_combo(self, sel: operations.Selector, row: ByteRow, changed: Callable[[], None]) -> QWidget:
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(QLabel(f"{sel.byte} value"))
        combo = QComboBox()
        combo.addItem("choose…", None)
        for option in sel.choices:
            combo.addItem(option.text, option.value)
        index = FIELD_KEYS.index(sel.byte)

        def picked(_i: int) -> None:
            if combo.currentData() is not None:
                row.edits[index].set_value(int(combo.currentData()))
                changed()
        combo.currentIndexChanged.connect(picked)
        lay.addWidget(combo, 1)
        lay.addWidget(muted_label(f"(from {sel.source})"))
        return box

    def _warn_range(self, command: Command, value: float) -> None:
        if self._range_warn is not None:
            warning = codec.range_warning(command, value)
            self._range_warn.setText(f"Warning: {warning}. It can still be sent." if warning else "")

    def _on_set_edited(self) -> None:
        self._raw_source = "set"
        self._sync_raw()

    def _run_set(self, command: Command, verify: bool) -> None:
        try:
            frames = self._set_builder() if self._set_builder else []
        except codec.CodecError as exc:
            self._say(str(exc), "danger")
            return
        self._raw_source = "set"
        self._sync_raw()
        preview = operations.is_ascii_command(command)
        self._say_result(self._actions.run_send(command, "SET", frames, verify=verify, preview=preview))

    # ---- SET (ASCII, multi-frame) ---------------------------------------------------

    def _build_ascii(self, command: Command) -> Card:
        card = Card("SET (text)", "Split into frames as the command sheet describes; the frames are shown "
                                  "before anything is sent.")
        self._set_btn = make_button("SET", "primary")
        self._verify_btn = make_button("SET + Verify")
        sub_combo: QComboBox | None = None
        raw_row: ByteRow | None = None
        if command.code == 0xD9:
            sub_combo = _sub_combo(command.set_options)
            top = QHBoxLayout()
            top.addWidget(QLabel("D3"))
            top.addWidget(sub_combo, 1)
            card.body.addLayout(top)
            raw_row = ByteRow(bytes(4), FIELD_KEYS)
            raw_row.changed(self._on_set_edited)
            card.body.addWidget(muted_label("0x01 FOTA link / 0x41 RMS URL take text. 0x51 port / 0x81 enable take "
                                            "the bytes below (D6 port MSB, D7 port LSB / flag)."))
            card.body.addWidget(raw_row)
        text = QPlainTextEdit()
        text.setMaximumHeight(70)
        text.setPlaceholderText("Text to write")
        card.body.addWidget(text)
        as_hex = QCheckBox("Input is hex bytes")
        as_hex.setVisible(command.code == 0xD6)
        card.body.addWidget(as_hex)
        self._preview = QLabel()
        self._preview.setFont(mono_font(12))
        self._preview.setWordWrap(True)
        self._preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card.body.addWidget(self._preview)

        def frames() -> list[bytes]:
            sub = int(sub_combo.currentData()) if sub_combo is not None else None
            if command.code == 0xD9 and sub not in (0x01, 0x41):
                return [codec.build_frame(command.code, sub, raw_row.data())]
            return list(operations.ascii_plan(command, text.toPlainText(), sub, as_hex.isChecked()).frames)

        def update() -> None:
            self._on_set_edited()
            try:
                built = frames()
                sub = int(sub_combo.currentData()) if sub_combo is not None else None
                note = "" if command.code == 0xD9 and sub not in (0x01, 0x41) else \
                    operations.ascii_plan(command, text.toPlainText(), sub, as_hex.isChecked()).note
                lines = [codec.to_hex(f) for f in built[:60]] + ([f"… {len(built) - 60} more"] if len(built) > 60 else [])
                self._preview.setText(f"{len(built)} frame(s). {note}\n" + "\n".join(lines))
            except (codec.CodecError, ValueError) as exc:
                self._preview.setText(f"Cannot build the frames: {exc}")

        self._set_builder = frames
        text.textChanged.connect(update)
        as_hex.toggled.connect(lambda _c: update())
        if sub_combo is not None:
            sub_combo.currentIndexChanged.connect(lambda _i: update())
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self._verify_btn)
        buttons.addWidget(self._set_btn)
        card.body.addLayout(buttons)
        self._set_btn.clicked.connect(lambda: self._run_set(command, False))
        self._verify_btn.clicked.connect(lambda: self._run_set(command, True))
        update()
        return card

    # ---- Send (action / selector) -----------------------------------------------------

    def _build_action(self, command: Command) -> Card:
        card = Card("Send", "Triggers the action. The selector values come from the command sheet text.")
        self._send_btn = make_button("Send", "primary")
        if not command.set_options:
            card.body.addWidget(muted_label(f"No D3 for this action ({NOT_SPECIFIED.lower()}). "
                                            "Use the raw frame editor."))
            self._send_btn.setEnabled(False)
            return card
        sel = operations.selector(command)
        top = QHBoxLayout()
        top.addWidget(QLabel("D3"))
        d3 = _sub_combo(command.set_options)
        d3.setEnabled(len(command.set_options) > 1)
        top.addWidget(d3, 1)
        card.body.addLayout(top)
        labels = tuple(f"{k} {(command.fields.get(k) or '')[:12]}".strip() for k in FIELD_KEYS)
        row = ByteRow(codec.default_data(command), labels)
        row.changed(self._on_action_edited)
        card.body.addWidget(row)
        if sel and sel.byte in FIELD_KEYS:
            card.body.addWidget(self._selector_combo(sel, row, self._on_action_edited))
        details = [f"{k}: {v}" for k, v in command.fields.items()]
        for key in ("data_type", "valid_values"):
            if command.raw.get(key):
                details.append(f"{key}: {command.raw[key]}")
        card.body.addWidget(muted_label("\n".join(details) or NOT_SPECIFIED))
        d3.currentIndexChanged.connect(lambda _i: self._on_action_edited())

        def frame() -> bytes:
            return codec.build_frame(command.code, int(d3.currentData()), row.data())

        self._action_builder = frame
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self._send_btn)
        card.body.addLayout(buttons)

        def run() -> None:
            try:
                f = frame()
            except codec.CodecError as exc:
                self._say(str(exc), "danger")
                return
            self._raw_source = "action"
            self._sync_raw()
            self._say_result(self._actions.run_send(command, "ACTION", [f]))

        self._send_btn.clicked.connect(run)
        return card

    def _on_action_edited(self) -> None:
        self._raw_source = "action"
        self._sync_raw()

    # ---- raw frame ------------------------------------------------------------------

    def _build_raw(self, command: Command) -> Card:
        card = Card("Raw frame", "Pre-filled from the last control you used. Send raw sends exactly these 8 bytes.")
        self._raw = ByteRow(codec.build_frame(command.code, 0), ("D0", "D1", "D2", "D3", "D4", "D5", "D6", "D7"))
        card.body.addWidget(self._raw)
        self._raw_note = muted_label()
        self._raw_btn = make_button("Send raw")
        row = QHBoxLayout()
        row.addWidget(self._raw_note, 1)
        row.addWidget(self._raw_btn)
        card.body.addLayout(row)

        def run() -> None:
            try:
                frame = self._raw.data()
            except codec.CodecError as exc:
                self._say(str(exc), "danger")
                return
            self._say_result(self._actions.run_raw(frame))

        self._raw_btn.clicked.connect(run)
        return card

    def raw_frame(self) -> bytes:
        if self._raw is None:
            raise codec.CodecError("No command is open.")
        return self._raw.data()

    def _sync_raw(self) -> None:
        """Show in the raw editor the frame the chosen control would send (its first frame)."""
        builder = {"get": self._get_builder,
                   "set": (lambda: self._set_builder()[0]) if self._set_builder else None,
                   "action": self._action_builder}.get(self._raw_source)
        if builder is None or getattr(self, "_raw", None) is None:
            return                      # still building the page: show_command syncs once the editor exists
        try:
            frame = builder()
        except (codec.CodecError, ValueError, IndexError):
            self._raw_note.setText(f"{self._raw_source.upper()} input incomplete: raw frame not updated.")
            return
        self._raw.set_data(frame)
        self._raw_note.setText(f"From {self._raw_source.upper()}: {codec.to_hex(frame)}")

    # ---- enabling -------------------------------------------------------------------

    def _refresh(self) -> None:
        command = self.command
        if command is None:
            return
        can_send = self._connected and not self._blocked
        reason = ("Not connected: connect to a charger first." if not self._connected else self._blocked)
        other = command.other_model

        def enable(button, allowed: bool, why: str = "") -> None:
            if button is None:
                return
            button.setEnabled(can_send and allowed)
            button.setToolTip("" if can_send and allowed else (why if can_send else reason))

        enable(self._get_btn, command.get_capable and not other,
               "Not in SpinAir LC firmware" if other else "No GET sub-index in the command sheet")
        set_allowed = (not other and (command.set or (command.undefined_access and self._advanced))
                       and self._set_builder is not None)
        why = ("Not in SpinAir LC firmware" if other else
               "Access not defined in command sheet: turn on Advanced to SET" if command.undefined_access else
               "SET is not available for this command")
        enable(self._set_btn, set_allowed, why)
        enable(self._verify_btn, set_allowed and (bool(command.get_options) or command.echo_only),
               why if not set_allowed else "No GET sub-index to read the value back")
        action_allowed = (not other and (command.set or (command.undefined_access and self._advanced))
                          and self._action_builder is not None)
        enable(self._send_btn, action_allowed, why)
        enable(self._raw_btn, not other or self._advanced, "Other-model command: turn on Advanced to send raw")

    # ---- messages -------------------------------------------------------------------

    def _say(self, text: str, tone: str) -> None:
        self._result.setText(text)
        self._result.setProperty("tone", tone)
        self._result.setVisible(True)
        repolish(self._result)

    def _say_result(self, error: str) -> None:
        if error:
            self._say(error, "danger" if error != "Cancelled." else "info")
        else:
            self._say("Sending…", "info")
