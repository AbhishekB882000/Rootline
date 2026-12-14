"""Command library editor and the Set-value prompt."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QRegularExpression, Qt, Signal, Slot
from PySide6.QtGui import QCloseEvent, QDoubleValidator, QRegularExpressionValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .. import config
from ..codec import parse_hex, to_hex
from ..commands.model import (
    BYTE_ORDERS,
    CARDINALITIES,
    DATA_TYPES,
    FUNCTIONS,
    STRING_FORMATS,
    CommandDefinition,
    format_labels,
    normalize_header,
    parse_labels,
)
from ..commands.sheet_import import command_key, import_sheet, merge
from ..commands.parser import (
    Match,
    ParseError,
    decode_payload,
    encode_value,
    match_prefix,
    payload_of,
    value_hint,
)
from ..commands.store import CommandStore
from .widgets import fit_to_screen, make_button, muted_label, repolish

_HEX_INPUT = QRegularExpressionValidator(QRegularExpression(r"[0-9A-Fa-fxX\s]*"))

# Which option fields each data type uses.
_OPTIONS_BY_TYPE: dict[str, set[str]] = {
    "string": {"string_format", "payload_length", "unit"},
    "boolean": {"payload_length", "unit"},
    "float": {"byte_order", "decimals", "payload_length", "unit"},
    "decimal": {"byte_order", "signed", "scale", "decimals", "payload_length", "unit"},
    "enum": {"byte_order", "payload_length", "unit", "labels"},
    "bitmask": {"byte_order", "payload_length", "labels"},
}


def _combo(options: dict[str, str]) -> QComboBox:
    combo = QComboBox()
    for key, label in options.items():
        combo.addItem(label, key)
    return combo


def _select(combo: QComboBox, key: str) -> None:
    index = combo.findData(key)
    combo.setCurrentIndex(max(0, index))


class CommandsDialog(QDialog):
    """Add, edit, delete and save command definitions."""

    saved = Signal(object)  # list[CommandDefinition]

    def __init__(self, commands: list[CommandDefinition], store: CommandStore,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Commands")
        fit_to_screen(self, 1000, 720)
        self._store = store
        self._original = [c.to_dict() for c in commands]
        self._commands = [replace(c, extra=dict(c.extra)) for c in commands]
        self._loading = False

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)
        body = QHBoxLayout()
        body.setSpacing(16)
        body.addWidget(self._build_list(), 0)
        body.addWidget(self._build_form(), 1)
        root.addLayout(body, 1)

        foot = QHBoxLayout()
        self._status = QLabel()  # saved / added / deleted / unsaved / error feedback
        self._status.setObjectName("SaveStatus")
        self._status.setWordWrap(True)
        self._status.hide()
        cancel = make_button("Close")
        cancel.clicked.connect(self.close)
        self._save_btn = make_button("Save", "primary", "Save all commands to disk")
        self._save_btn.clicked.connect(self._save)
        foot.addWidget(self._status, 1, Qt.AlignmentFlag.AlignVCenter)
        foot.addWidget(cancel)
        foot.addWidget(self._save_btn)
        root.addLayout(foot)

        self._reload_list()
        self._list.setCurrentRow(0 if self._commands else -1)
        self._load_form()

    # ---- layout -------------------------------------------------------------

    def _build_list(self) -> QWidget:
        box = QWidget()
        box.setFixedWidth(300)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        self._search = QLineEdit()
        self._search.setPlaceholderText("Search name, header, category…")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._apply_filter)
        self._count = muted_label()
        self._list = QListWidget()
        self._list.setObjectName("CommandList")
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._list.currentRowChanged.connect(lambda _row: self._load_form())
        add = make_button("+ Add", tooltip="Add a new command")
        add.clicked.connect(self._add)
        self._delete_btn = make_button("Delete", "danger", "Delete the selected command")
        self._delete_btn.clicked.connect(self._delete)
        import_btn = make_button("Import sheet…", tooltip="Add commands from the Charger Technical Sheet (.xlsx)")
        import_btn.clicked.connect(self._import)
        buttons = QHBoxLayout()
        buttons.addWidget(add)
        buttons.addWidget(self._delete_btn)
        buttons.addStretch(1)
        buttons.addWidget(import_btn)
        layout.addWidget(self._search)
        layout.addWidget(self._count)
        layout.addWidget(self._list, 1)
        layout.addLayout(buttons)
        return box

    def _build_form(self) -> QWidget:
        self._form = QFrame()
        self._form.setObjectName("CharRow")
        grid = QGridLayout(self._form)
        grid.setContentsMargins(16, 14, 16, 14)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(6)

        self._name = QLineEdit()
        self._name.setPlaceholderText("e.g. Software Version")
        self._category = QLineEdit()
        self._category.setPlaceholderText("e.g. Energy Metering")
        self._description = QPlainTextEdit()
        self._description.setPlaceholderText("What the command does")
        self._description.setFixedHeight(58)
        self._header = QLineEdit()
        self._header.setObjectName("CommandInput")
        self._header.setValidator(_HEX_INPUT)
        self._header.setPlaceholderText("3 bytes, e.g. 10AC52")
        self._function = QComboBox()
        for key, function in FUNCTIONS.items():
            self._function.addItem(f"{function.code:02X} — {function.label}", key)
        self._cardinality = _combo(CARDINALITIES)
        self._data_type = _combo(DATA_TYPES)
        self._string_format = _combo(STRING_FORMATS)
        self._byte_order = _combo(BYTE_ORDERS)
        self._signed = QCheckBox("Signed")
        self._scale = QLineEdit()
        self._scale.setValidator(QDoubleValidator())
        self._scale.setToolTip("Displayed value = raw integer × scale")
        self._decimals = QSpinBox()
        self._decimals.setRange(0, 9)
        self._unit = QLineEdit()
        self._unit.setPlaceholderText("e.g. V")
        self._payload_length = QSpinBox()
        self._payload_length.setRange(0, 64)
        self._payload_length.setSpecialValueText("Any")
        self._payload_length.setSuffix(" bytes")
        self._labels = QPlainTextEdit()
        self._labels.setObjectName("CommandInput")
        self._labels.setFixedHeight(84)
        self._labels.setPlaceholderText("One per line: value = label, e.g.\n0 = Idle\n2 = Charging")
        self._labels_error = QLabel()
        self._labels_error.setObjectName("InputError")

        self._grid = grid
        self._fields: dict[str, tuple[QLabel, QWidget]] = {}
        fixed: list[tuple[str, str, QWidget, int, int]] = [
            ("name", "Name", self._name, 0, 0),
            ("category", "Category", self._category, 0, 1),
            ("description", "Description", self._description, 2, 0),
            ("header", "Header", self._header, 4, 0),
            ("function", "Default function", self._function, 4, 1),
            ("cardinality", "Cardinality", self._cardinality, 6, 0),
            ("data_type", "Data type", self._data_type, 6, 1),
        ]
        for key, label, widget, row, column in fixed:
            caption = self._caption(key, label, widget)
            span = 2 if key == "description" else 1
            grid.addWidget(caption, row, column, 1, span)
            grid.addWidget(widget, row + 1, column, 1, span)
        # Parsing options are laid out by _sync_visibility (only those the type uses).
        self._option_keys = ["string_format", "byte_order", "scale", "signed",
                             "decimals", "unit", "payload_length"]
        for key, label, widget in (
            ("string_format", "String format", self._string_format),
            ("byte_order", "Byte order", self._byte_order),
            ("scale", "Scale", self._scale),
            ("signed", "Sign", self._signed),
            ("decimals", "Decimals", self._decimals),
            ("unit", "Unit", self._unit),
            ("payload_length", "Payload length", self._payload_length),
        ):
            self._caption(key, label, widget)

        section = QLabel("Parsing")
        section.setObjectName("RowTitle")
        grid.addWidget(section, 8, 0)
        labels_caption = self._caption("labels", "Labels", self._labels)
        grid.addWidget(labels_caption, 17, 0, 1, 2)
        grid.addWidget(self._labels, 18, 0, 1, 2)
        grid.addWidget(self._labels_error, 19, 0, 1, 2)
        test = QLabel("Test")
        test.setObjectName("RowTitle")
        grid.addWidget(test, 20, 0)
        self._preview = muted_label()
        self._preview.setWordWrap(True)
        self._preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._sample = QLineEdit()
        self._sample.setObjectName("CommandInput")
        self._sample.setValidator(_HEX_INPUT)
        self._sample.setPlaceholderText("Paste a sample response, e.g. 10 AC 52 00 23 27 04 04")
        self._sample_result = QLabel()
        self._sample_result.setWordWrap(True)
        grid.addWidget(self._preview, 21, 0, 1, 2)
        grid.addWidget(self._sample, 22, 0, 1, 2)
        grid.addWidget(self._sample_result, 23, 0, 1, 2)
        grid.setRowStretch(24, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)

        for edit in (self._name, self._category, self._header, self._scale, self._unit):
            edit.textEdited.connect(self._store_form)
        self._description.textChanged.connect(self._store_form)
        self._labels.textChanged.connect(self._store_form)
        for combo in (self._function, self._cardinality, self._data_type,
                      self._string_format, self._byte_order):
            combo.currentIndexChanged.connect(self._store_form)
        self._signed.toggled.connect(self._store_form)
        for spin in (self._decimals, self._payload_length):
            spin.valueChanged.connect(self._store_form)
        self._sample.textChanged.connect(self._update_test)
        return self._form

    def _caption(self, key: str, label: str, widget: QWidget) -> QLabel:
        caption = QLabel(label.upper())
        caption.setObjectName("FieldKey")
        self._fields[key] = (caption, widget)
        return caption

    # ---- list ---------------------------------------------------------------

    def _reload_list(self) -> None:
        row = self._list.currentRow()
        self._list.blockSignals(True)
        self._list.clear()
        for command in self._commands:
            item = QListWidgetItem(command.name or "(unnamed)")
            item.setToolTip(f"{command.header} · {command.category or 'No category'} · "
                            f"{DATA_TYPES.get(command.data_type, command.data_type)}")
            self._list.addItem(item)
        self._list.blockSignals(False)
        if 0 <= row < self._list.count():
            self._list.setCurrentRow(row)
        self._apply_filter()

    @Slot()
    def _apply_filter(self) -> None:
        needle = self._search.text().strip().lower()
        shown = 0
        for row, command in enumerate(self._commands):
            haystack = f"{command.name} {command.header} {command.category} {command.description}".lower()
            hidden = bool(needle) and needle not in haystack
            self._list.item(row).setHidden(hidden)
            shown += not hidden
        total = len(self._commands)
        self._count.setText(f"{total} commands" if shown == total else f"{shown} of {total} commands")

    @Slot()
    def _import(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, "Import Charger Technical Sheet", str(config.APP_DIR), "Excel workbook (*.xlsx)")
        if not path:
            return
        try:
            result = import_sheet(Path(path))
        except ImportError:
            self._show_status("✕  Import needs openpyxl: run  .venv\\Scripts\\pip install openpyxl", "danger")
            return
        except Exception as exc:  # noqa: BLE001 - any unreadable workbook
            self._show_status(f"✕  Could not read {Path(path).name}: {exc}", "danger")
            return
        self._commands, added, skipped = merge(self._commands, result.commands)
        self._reload_list()
        if added:
            self._list.setCurrentRow(len(self._commands) - added)
        message = f"＋  Imported {added} new command{'s' if added != 1 else ''} from {Path(path).name}"
        if skipped:
            message += f"; {skipped} already in the list were kept unchanged"
        if result.notes:
            message += f" ({len(result.notes)} warning(s): {result.notes[0]})"
        self._show_status(message + ". Click Save to keep them.", "info" if added else "warning")

    def _current(self) -> CommandDefinition | None:
        row = self._list.currentRow()
        return self._commands[row] if 0 <= row < len(self._commands) else None

    @Slot()
    def _add(self) -> None:
        self._search.clear()
        self._commands.append(CommandDefinition(name="New command", header=""))
        self._reload_list()
        self._list.setCurrentRow(len(self._commands) - 1)
        self._name.setFocus()
        self._name.selectAll()
        self._show_status("＋  Added “New command”. Fill in the name and header, then click Save.", "info")

    @Slot()
    def _delete(self) -> None:
        command = self._current()
        if command is None:
            return
        answer = QMessageBox.question(self, "Delete command",
                                      f"Delete “{command.name or '(unnamed)'}”? It is removed when you Save.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        row = self._list.currentRow()
        del self._commands[row]
        self._reload_list()
        self._list.setCurrentRow(min(row, len(self._commands) - 1))
        self._load_form()
        self._show_status(f"Deleted “{command.name or '(unnamed)'}”. Click Save to apply.", "warning")

    # ---- form <-> model -----------------------------------------------------

    def _load_form(self) -> None:
        command = self._current()
        self._form.setEnabled(command is not None)
        self._delete_btn.setEnabled(command is not None)
        if command is None:
            self._preview.setText("No command selected. Click + Add.")
            return
        self._loading = True
        self._name.setText(command.name)
        self._category.setText(command.category)
        self._description.setPlainText(command.description)
        self._labels.setPlainText(format_labels(command.labels))
        self._labels_error.clear()
        self._header.setText(command.header)
        _select(self._function, command.function)
        _select(self._cardinality, command.cardinality)
        _select(self._data_type, command.data_type)
        _select(self._string_format, command.string_format)
        _select(self._byte_order, command.byte_order)
        self._signed.setChecked(command.signed)
        self._scale.setText(f"{command.scale:g}")
        self._decimals.setValue(command.decimals)
        self._unit.setText(command.unit)
        self._payload_length.setValue(command.payload_length)
        self._loading = False
        self._sync_visibility(command)
        self._update_test()

    @Slot()
    def _store_form(self) -> None:
        command = self._current()
        if command is None or self._loading:
            return
        command.name = self._name.text().strip()
        command.category = self._category.text().strip()
        command.description = self._description.toPlainText().strip()
        try:
            command.labels = parse_labels(self._labels.toPlainText())
            self._labels_error.clear()
        except ValueError as exc:
            self._labels_error.setText(str(exc))  # keep the last valid labels
        command.header = normalize_header(self._header.text())
        command.function = self._function.currentData()
        command.cardinality = self._cardinality.currentData()
        command.data_type = self._data_type.currentData()
        command.string_format = self._string_format.currentData()
        command.byte_order = self._byte_order.currentData()
        command.signed = self._signed.isChecked()
        try:
            command.scale = float(self._scale.text() or 1)
        except ValueError:
            command.scale = 1.0
        command.decimals = self._decimals.value()
        command.unit = self._unit.text().strip()
        command.payload_length = self._payload_length.value()
        item = self._list.currentItem()
        if item is not None:
            item.setText(command.name or "(unnamed)")
        if self._dirty():
            self._show_status("●  Unsaved changes", "warning")
        else:
            self._show_status("", "")
        self._sync_visibility(command)
        self._update_test()

    def _sync_visibility(self, command: CommandDefinition) -> None:
        used = _OPTIONS_BY_TYPE.get(command.data_type, set())
        visible = [key for key in self._option_keys if key in used]
        for key in self._option_keys:  # rows 9-16: two options per row, no gaps
            caption, widget = self._fields[key]
            self._grid.removeWidget(caption)
            self._grid.removeWidget(widget)
            caption.setVisible(key in used)
            widget.setVisible(key in used)
        for index, key in enumerate(visible):
            caption, widget = self._fields[key]
            row, column = 9 + (index // 2) * 2, index % 2
            self._grid.addWidget(caption, row, column)
            self._grid.addWidget(widget, row + 1, column)
        caption, widget = self._fields["labels"]
        caption.setVisible("labels" in used)
        widget.setVisible("labels" in used)
        self._labels_error.setVisible("labels" in used)
        caption.setText("BIT LABELS (BIT = LABEL)" if command.data_type == "bitmask"
                        else "VALUE LABELS (VALUE = LABEL)")

    @Slot()
    def _update_test(self) -> None:
        command = self._current()
        if command is None:
            return
        problems = command.validate()
        if problems:
            self._preview.setText("⚠  " + "  ".join(problems))
        else:
            frames = []
            if command.readable:
                frames.append(f"{FUNCTIONS[command.read_function].label}: {to_hex(command.frame(command.read_function))}")
            if command.writable:
                frames.append(f"{FUNCTIONS[command.write_function].label}: "
                              f"{to_hex(command.frame(command.write_function))} + value")
            self._preview.setText("TX frame  " + "   ·   ".join(frames))
        self._sample_result.setText(self._test_sample(command, problems))

    def _test_sample(self, command: CommandDefinition, problems: list[str]) -> str:
        text = self._sample.text().strip()
        if not text:
            return ""
        if problems:
            return "Fix the command first."
        if not command.readable:
            return "Write Only command: there is no response value to parse."
        try:
            response = parse_hex(text)
        except ValueError as exc:
            return f"✕  {exc}"
        frame = command.frame(command.read_function)
        match = match_prefix(frame, response)
        if match is not Match.OK:
            label = FUNCTIONS[command.read_function].label
            return f"✕  Does not match {to_hex(frame)} (header + {label})."
        try:
            return f"✓  {command.name}: {decode_payload(command, payload_of(response))}"
        except (ParseError, ValueError) as exc:
            return f"✕  {exc}"

    # ---- save / close -------------------------------------------------------

    def _validate_all(self) -> tuple[int, str] | None:
        seen: dict[tuple[str, str], str] = {}
        for index, command in enumerate(self._commands):
            problems = command.validate()
            if problems:
                return index, f"{command.name or '(unnamed)'}: {problems[0]}"
            key = command_key(command)
            other = seen.get(key)
            if other is not None:
                return index, (f"{command.name}: header {command.header} with {FUNCTIONS[key[1]].label} "
                               f"is already used by {other}.")
            seen[key] = command.name
        return None

    @Slot()
    def _save(self) -> bool:
        invalid = self._validate_all()
        if invalid is not None:
            row, message = invalid
            self._list.setCurrentRow(row)
            self._show_status(f"✕  Not saved: {message}", "danger")
            return False
        try:
            self._store.save(self._commands)
        except OSError as exc:
            self._show_status(f"✕  Not saved: could not write {self._store.path.name} ({exc})", "danger")
            QMessageBox.critical(self, "Save failed", f"Could not write {self._store.path}:\n{exc}")
            return False
        self._original = [c.to_dict() for c in self._commands]
        count = len(self._commands)
        self._show_status(f"✓  Saved {count} command{'s' if count != 1 else ''} "
                          f"at {datetime.now():%H:%M:%S}.", "success")  # display-only
        self.saved.emit([replace(c, extra=dict(c.extra)) for c in self._commands])
        return True

    def _show_status(self, text: str, tone: str) -> None:
        self._status.setText(text)
        self._status.setVisible(bool(text))
        if self._status.property("tone") != tone:
            self._status.setProperty("tone", tone)
            repolish(self._status)

    def _dirty(self) -> bool:
        return [c.to_dict() for c in self._commands] != self._original

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt override
        if self._dirty():
            answer = QMessageBox.question(
                self, "Unsaved changes", "Save changes to the command list?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel,
            )
            if answer == QMessageBox.StandardButton.Cancel or (
                answer == QMessageBox.StandardButton.Save and not self._save()
            ):
                event.ignore()
                return
        super().closeEvent(event)

    def reject(self) -> None:  # Esc key: route through closeEvent's unsaved-changes check
        self.close()


class SetValueDialog(QDialog):
    """Asks for a Set value; encodes it with the command's data type, or takes raw hex."""

    def __init__(self, command: CommandDefinition, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Set · {command.name}")
        self.setMinimumWidth(460)
        self._command = command
        self.payload: bytes | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        title = QLabel(command.name)
        title.setObjectName("CardTitle")
        layout.addWidget(title)
        if command.description:
            layout.addWidget(muted_label(command.description))
        self._value = QLineEdit()
        self._value.setObjectName("CommandInput")
        self._raw = QCheckBox("Raw hex payload")
        self._raw.setToolTip("Send these bytes as the payload, without data-type encoding")
        self._preview = muted_label()
        self._error = QLabel()
        self._error.setObjectName("InputError")
        self._error.setWordWrap(True)
        layout.addWidget(self._value)
        layout.addWidget(self._raw)
        layout.addWidget(self._preview)
        layout.addWidget(self._error)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = make_button("Cancel")
        cancel.clicked.connect(self.reject)
        self._send = make_button("Send Set", "primary")
        self._send.clicked.connect(self._accept)
        buttons.addWidget(cancel)
        buttons.addWidget(self._send)
        layout.addLayout(buttons)

        self._value.textChanged.connect(self._update)
        self._value.returnPressed.connect(self._accept)
        self._raw.toggled.connect(self._update)
        self._update()

    def _encode(self) -> bytes:
        text = self._value.text().strip()
        if not text:
            raise ParseError("Enter a value.")
        if self._raw.isChecked():
            try:
                return parse_hex(text)
            except ValueError as exc:
                raise ParseError(str(exc)) from None
        return encode_value(self._command, text)

    @Slot()
    def _update(self) -> None:
        raw = self._raw.isChecked()
        self._value.setPlaceholderText("Payload hex, e.g. 01 02" if raw else
                                       f"{DATA_TYPES[self._command.data_type]} value, {value_hint(self._command)}")
        try:
            payload = self._encode()
        except ParseError as exc:
            self._error.setText(str(exc) if self._value.text().strip() else "")
            self._preview.setText(f"TX frame  {to_hex(self._command.frame(self._command.write_function))} + payload")
            self._send.setEnabled(False)
            return
        self._error.clear()
        self._preview.setText(f"TX frame  {to_hex(self._command.frame(self._command.write_function, payload))}")
        self._send.setEnabled(True)

    @Slot()
    def _accept(self) -> None:
        try:
            self.payload = self._encode()
        except ParseError as exc:
            self._error.setText(str(exc))
            return
        if not self.payload:
            self._error.setText("Payload is empty.")
            return
        self.accept()
