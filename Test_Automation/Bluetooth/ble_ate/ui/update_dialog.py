"""Software update window: pick a firmware file and send it to the charger.

Non-modal and kept alive (like the Info window) so the selected file, the
connection status and a running update stay current while it is hidden.
The transfer runs in the BLE controller; this window only shows its progress.
"""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .. import config
from ..firmware import FirmwareError, FirmwareImage, format_size, load_image
from ..models import ConnectionState, DeviceInfo
from ..ota.trace import PacketEvent
from .info_dialog import STATE_TONES
from .packet_trace import PacketTraceView
from .widgets import Card, ToneLabel, fit_to_screen, gap_card, make_button, muted_label, repolish


def _duration(seconds: float) -> str:
    seconds = max(0, round(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


class UpdateDialog(QDialog):
    NO_ACK = False
    # Start / Cancel prompts: what the charger does after the transfer, and with a partial file.
    INSTALL_NOTE = "the charger reboots and installs it (about 20–40 s)"
    CANCEL_NOTE = ("The charger discards the partial file after 10 s without data (60 s on firmware "
                   "before 35.32.10.1) and keeps its current firmware.")

    image_selected = Signal(object)  # FirmwareImage
    selection_failed = Signal(str)  # reason
    start_requested = Signal(object)  # FirmwareImage
    cancel_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{config.APP_NAME} — Software Update")
        fit_to_screen(self, 820, 860)
        self.setModal(False)
        self._image: FirmwareImage | None = None
        self._device: DeviceInfo | None = None
        self._connected = False
        self._running = False
        self._locked: str | None = None  # another feature (Firmware Brownout) owns updates
        self._started_at = 0.0
        self._browse_dir = config.FIRMWARE_DIR if config.FIRMWARE_DIR.is_dir() else config.APP_DIR

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(12)

        # The cards scroll when the screen is short; the footer (Start / Cancel) never does.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("Body")
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 6, 0)
        body.setSpacing(12)
        body.addWidget(self._build_target())
        body.addWidget(self._build_file())
        gap_settings, self._gap = gap_card(self.NO_ACK)
        body.addWidget(gap_settings)
        body.addWidget(self._build_progress())
        trace_card = Card("Packet trace (TX / RX)", "Every BLE packet with its image address (@0x…); "
                                                    "retries and failures show their cause.")
        self._trace = PacketTraceView()
        self._trace.setMinimumHeight(220)
        trace_card.body.addWidget(self._trace, 1)
        body.addWidget(trace_card, 1)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        foot = QHBoxLayout()
        self._status = QLabel()
        self._status.setObjectName("SaveStatus")
        self._status.setWordWrap(True)
        self._status.hide()
        close = make_button("Close", tooltip="Hide this window; a running update continues")
        close.clicked.connect(self.close)
        self._cancel_btn = make_button("Cancel update", "danger", "Stop sending; the charger discards "
                                       "the partial file and keeps its current firmware")
        self._cancel_btn.clicked.connect(self._cancel)
        self._start_btn = make_button("Start update", "primary")
        self._start_btn.clicked.connect(self._start)
        foot.addWidget(self._status, 1, Qt.AlignmentFlag.AlignVCenter)
        foot.addWidget(close)
        foot.addWidget(self._cancel_btn)
        foot.addWidget(self._start_btn)
        root.addLayout(foot)

        self.set_connection(ConnectionState.DISCONNECTED, None)
        self._show_image()
        self._refresh_controls()

    def open_window(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    @property
    def image(self) -> FirmwareImage | None:
        return self._image

    @property
    def running(self) -> bool:
        return self._running

    @property
    def gap_s(self) -> float:
        return self._gap.value() / 1000

    # ---- layout -------------------------------------------------------------

    def _build_target(self) -> QWidget:
        card = Card("Charger")
        self._state = ToneLabel("Chip")
        card.header.addWidget(self._state, 0, Qt.AlignmentFlag.AlignVCenter)
        self._device_label = QLabel()
        self._device_label.setObjectName("FieldValue")
        self._device_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card.body.addWidget(self._device_label)
        return card

    def _build_file(self) -> QWidget:
        card = Card("Firmware file", "Choose the image to send to the charger.")
        self._browse_btn = make_button("Browse…", "primary", "Open a firmware file from disk")
        self._browse_btn.clicked.connect(self._browse)
        self._clear_btn = make_button("Clear", tooltip="Forget the selected file")
        self._clear_btn.clicked.connect(self._clear)
        card.header.addWidget(self._clear_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        card.header.addWidget(self._browse_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self._empty = muted_label("No file selected. Click Browse… to choose a firmware image.")
        self._empty.setWordWrap(True)
        card.body.addWidget(self._empty)

        self._details = QFrame()
        self._details.setObjectName("CharRow")
        grid = QGridLayout(self._details)
        grid.setContentsMargins(12, 10, 12, 10)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        self._fields: dict[str, QLabel] = {}
        for row, (key, label, mono) in enumerate((
            ("name", "FILE", False),
            ("type", "TYPE", False),
            ("size", "SIZE", False),
            ("modified", "MODIFIED", False),
            ("crc32", "CRC32", True),
            ("sha256", "SHA-256", True),
            ("path", "LOCATION", True),
        )):
            caption = QLabel(label)
            caption.setObjectName("FieldKey")
            value = QLabel()
            value.setObjectName("Mono" if mono else "FieldValue")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(caption, row, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(value, row, 1)
            self._fields[key] = value
        card.body.addWidget(self._details)
        return card

    def _build_progress(self) -> QWidget:
        card = Card("Progress")
        self._result = ToneLabel("Chip", "IDLE", "neutral")
        card.header.addWidget(self._result, 0, Qt.AlignmentFlag.AlignVCenter)
        self._stage = QLabel("Not started.")
        self._stage.setObjectName("FieldValue")
        self._stage.setWordWrap(True)
        self._bar = QProgressBar()
        self._bar.setObjectName("UpdateProgress")
        self._bar.setRange(0, 100)
        self._bar.setValue(0)
        self._bar.setFormat("%p%")
        self._rate = muted_label()
        self._verify = muted_label()
        self._verify.setWordWrap(True)
        self._verify.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card.body.addWidget(self._stage)
        card.body.addWidget(self._bar)
        card.body.addWidget(self._rate)
        card.body.addWidget(self._verify)
        card.body.addStretch(1)
        return card

    # ---- actions ------------------------------------------------------------

    @Slot()
    def _browse(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, "Select firmware file", str(self._browse_dir), config.FIRMWARE_FILE_FILTER)
        if not path:
            return
        self._browse_dir = Path(path).parent
        try:
            image = load_image(path)
        except FirmwareError as exc:
            self._set_status(str(exc), "danger")
            self.selection_failed.emit(str(exc))
            return
        self._image = image
        self._show_image()
        self.image_selected.emit(image)

    @Slot()
    def _clear(self) -> None:
        self._image = None
        self._show_image()

    @Slot()
    def _start(self) -> None:
        image = self._image
        if image is None or self._start_blocker() is not None:
            return
        device = self._device.display_name if self._device else "the charger"
        answer = QMessageBox.warning(
            self, "Start firmware update",
            f"Send {image.name} ({format_size(image.size)}, CRC32 0x{image.crc32:08X}) "
            f"to {device}?\n\n"
            "The image is stored on the charger and checked against its CRC. If it "
            f"matches, {self.INSTALL_NOTE}. Keep it powered "
            "and in range until the new version is reported. If the update is interrupted, "
            "the charger discards the partial file and keeps its current firmware.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.start_requested.emit(image)

    @Slot()
    def _cancel(self) -> None:
        if not self._running:
            return
        answer = QMessageBox.question(
            self, "Cancel firmware update",
            f"Stop the update? {self.CANCEL_NOTE}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._cancel_btn.setEnabled(False)
            self.cancel_requested.emit()

    # ---- update events (from the controller) --------------------------------

    def on_started(self, total: int, chunk: int) -> None:
        self._running = True
        self._started_at = time.monotonic()
        self._result.set_tone("RUNNING", "info")
        self._stage.setText("Starting…")
        self._bar.setRange(0, max(1, total))
        self._bar.setValue(0)
        self._rate.setText(f"{format_size(total)} in {chunk}-byte packets.")
        self._verify.clear()
        self._status.hide()
        self._trace.add_marker(f"{time.strftime('%H:%M:%S')}  transfer started · {total:,} bytes")  # display-only
        self._refresh_controls()

    def on_packet(self, event: PacketEvent) -> None:
        self._trace.add_event(event)

    def on_stage(self, stage: str) -> None:
        self._stage.setText(stage)

    def on_progress(self, sent: int, total: int) -> None:
        self._bar.setRange(0, max(1, total))
        self._bar.setValue(sent)
        elapsed = time.monotonic() - self._started_at
        rate = sent / elapsed if elapsed > 0 else 0.0
        left = (total - sent) / rate if rate > 0 else 0.0
        self._rate.setText(f"{sent:,} / {total:,} bytes  ·  {rate / 1024:.1f} KB/s  ·  "
                           f"elapsed {_duration(elapsed)}  ·  left {_duration(left)}")

    def on_finished(self, ok: bool, message: str) -> None:
        self._running = False
        self._result.set_tone("DONE" if ok else "FAILED", "success" if ok else "danger")
        self._stage.setText(message)
        if ok:
            self._bar.setValue(self._bar.maximum())
        self._set_status(message, "success" if ok else "danger")
        self._refresh_controls()

    def set_verification(self, text: str) -> None:
        self._verify.setText(text)

    def set_locked(self, reason: str | None) -> None:
        """Disable Start (and Cancel) while ``reason`` is set."""
        self._locked = reason
        self._refresh_controls()

    # ---- view updates -------------------------------------------------------

    def set_connection(self, state: ConnectionState, device: DeviceInfo | None) -> None:
        self._connected = state is ConnectionState.CONNECTED
        self._device = device
        self._state.set_tone(state.value.upper(), STATE_TONES[state])
        self._device_label.setText(
            f"{device.display_name}  ·  {device.address}" if device else "No device connected")
        self._refresh_controls()

    def _show_image(self) -> None:
        image = self._image
        self._empty.setVisible(image is None)
        self._details.setVisible(image is not None)
        if image is not None:
            self._fields["name"].setText(image.name)
            self._fields["type"].setText(image.kind)
            self._fields["size"].setText(format_size(image.size))
            self._fields["modified"].setText(image.modified.strftime("%Y-%m-%d %H:%M:%S"))
            self._fields["crc32"].setText(f"0x{image.crc32:08X}")
            self._fields["sha256"].setText(image.sha256)
            self._fields["path"].setText(str(image.path))
            self._set_status(f"Loaded {image.name}: {format_size(image.size)}.", "success")
        else:
            self._status.hide()
        self._refresh_controls()

    def _start_blocker(self) -> str | None:
        """Why Start is unavailable, or None when it can run."""
        if self._locked:
            return self._locked
        if self._running:
            return "An update is running."
        if self._image is None:
            return "Select a firmware file first."
        if self._image.path.suffix.lower() not in config.FIRMWARE_SENDABLE:
            return "Only raw binary (.bin) images can be sent. Convert this file to .bin first."
        if not self._connected:
            return "Connect to the charger first."
        return None

    def _refresh_controls(self) -> None:
        blocker = self._start_blocker()
        self._start_btn.setEnabled(blocker is None)
        self._start_btn.setToolTip(blocker or "Send the selected image to the charger")
        self._start_btn.setVisible(not self._running)
        self._cancel_btn.setVisible(self._running)
        self._cancel_btn.setEnabled(self._running and not self._locked)
        self._browse_btn.setEnabled(not self._running)
        self._gap.setEnabled(not self._running)
        self._clear_btn.setEnabled(self._image is not None and not self._running)

    def _set_status(self, text: str, tone: str) -> None:
        self._status.setText(text)
        self._status.setProperty("tone", tone)
        repolish(self._status)
        self._status.show()
