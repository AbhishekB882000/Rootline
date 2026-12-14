"""BLE_APP dialogs: SET a field (with the exact frames shown before sending) and the alarm mask editor."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ...command_function.codec import ALARM_BITS
from ...ui.theme import mono_font
from ...ui.widgets import muted_label
from .. import encode
from ..catalog import Field

_HINTS = {
    "float": "Number (sent as an IEEE-754 float, big-endian)", "int32": "Whole number (signed int32)",
    "duty": "Percent, e.g. 50.5",
    "uint32": "Whole number (uint32, big-endian)", "port": "Port 1-65535", "ipv4": "IPv4 address, e.g. 192.168.1.50",
    "seq_ascii": "Text (4 characters per frame, seq 00..10)", "bank_string": "The whole string (4 characters per bank)",
    "rms": "Text", "time3": "hh:mm:ss", "date3": "yy-MM-dd", "hex": "Payload D4..D7 in hex, e.g. 00000001",
    "password": "Password: digits (1234567) or 0x + hex",
}
#: SETs that need an extra yes: irreversible or disruptive.
DANGEROUS = {0x5D: "Public mode is irreversible (md: 'Public mode irreversible').",
             0x3B: "The charger resets and the BLE link drops.",
             0x41: "Arms OTA / certificate transfer mode."}


def current_value_text(text: str) -> str:
    return text if text else "not read yet"


class SetDialog(QDialog):
    """Pick or type the value; the frames that will be sent are shown live. ``frames`` holds them on accept."""

    def __init__(self, field: Field, current: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"SET · {field.name}")
        self.setMinimumWidth(560)
        self.field = field
        self.frames: list[bytes] = []
        plan = field.set_plan
        lay = QVBoxLayout(self)
        head = QLabel(f"<b>{field.name}</b> &nbsp; <code>{field.code_text}</code>")
        lay.addWidget(head)
        lay.addWidget(muted_label(f"CSV pattern: {field.csv_set}"))
        lay.addWidget(muted_label(f"Current value: {current_value_text(current)}"))
        if plan.note:
            note = muted_label(plan.note)
            note.setWordWrap(True)
            lay.addWidget(note)
        self.choice = QComboBox()
        for label, _frame in plan.choices:
            self.choice.addItem(label)
        self.choice.setVisible(bool(plan.choices))
        lay.addWidget(self.choice)
        self.value = QLineEdit()
        self.value.setPlaceholderText(_HINTS.get(plan.kind, "Value"))
        self.value.setVisible(plan.kind not in ("fixed", "choice"))
        lay.addWidget(self.value)
        self.raw = QCheckBox("Send a raw payload instead (D4..D7 hex)")
        self.raw.setVisible(plan.kind not in ("fixed", "choice", "password", "hex", "seq_ascii", "rms"))
        lay.addWidget(self.raw)
        self.verify = QCheckBox("Read the value back after writing")
        self.verify.setChecked(field.readable and field.sub is not None)
        self.verify.setEnabled(field.readable and field.sub is not None)
        lay.addWidget(self.verify)
        if field.code in DANGEROUS:
            warn = QLabel(f"⚠ {DANGEROUS[field.code]}")
            warn.setWordWrap(True)
            lay.addWidget(warn)
        lay.addWidget(QLabel("Frames to send"))
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setFont(mono_font(12))
        self.preview.setFixedHeight(110)
        lay.addWidget(self.preview)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.send = self.buttons.addButton("Send", QDialogButtonBox.ButtonRole.AcceptRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self.value.textChanged.connect(self._update)
        self.choice.currentIndexChanged.connect(self._update)
        self.raw.toggled.connect(self._update)
        self._update()

    def build(self) -> list[bytes]:
        if self.raw.isChecked():
            return encode.raw_payload(self.field, self.value.text())
        return encode.frames_for(self.field, self.value.text(), self.choice.currentIndex())

    def _update(self) -> None:
        try:
            self.frames = self.build()
            self.preview.setPlainText("\n".join(f.hex(" ").upper() for f in self.frames))
            self.send.setEnabled(True)
        except encode.EncodeError as exc:
            self.frames = []
            self.preview.setPlainText(str(exc))
            self.send.setEnabled(False)


class MaskDialog(QDialog):
    """Alarm notification masks 50/00 (bits 0-31) and 50/10 (bits 32-63)."""

    def __init__(self, masks: tuple[int, int], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Alarm notification mask")
        self.resize(760, 640)
        lay = QVBoxLayout(self)
        lay.addWidget(muted_label("Ticked = bit set. SET 10AC5001{mask} for bits 0-31, 10AC5011{mask8} for 32-63 "
                                  "(md section 7)."))
        area = QScrollArea()
        area.setWidgetResizable(True)
        body = QWidget()
        cols = QHBoxLayout(body)
        self.boxes: dict[int, QCheckBox] = {}
        for bank, (lo, hi) in enumerate(((0, 32), (32, 64))):
            group = QGroupBox(f"50/{'10' if bank else '00'} · bits {lo}-{hi - 1}")
            grid = QGridLayout(group)
            for bit in range(lo, hi):
                name, kind = ALARM_BITS[bit]
                box = QCheckBox(f"{bit:2d}  {name}" + ("" if kind == "Alarm" else f"  ({kind})"))
                box.setChecked(bool(masks[bank] >> (bit - lo) & 1))
                grid.addWidget(box, bit - lo, 0)
                self.boxes[bit] = box
            cols.addWidget(group)
        area.setWidget(body)
        lay.addWidget(area, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.addButton("Write both masks", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def masks(self) -> tuple[int, int]:
        low = sum(1 << b for b in range(32) if self.boxes[b].isChecked())
        high = sum(1 << (b - 32) for b in range(32, 64) if self.boxes[b].isChecked())
        return low, high
