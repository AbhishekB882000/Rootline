"""Firmware Brownout window: firmware sequence + cycles on the left, event log on the right.

Non-modal and kept alive so a running automation (several hours) keeps its log
while the window is hidden. The sequence and cycle count are remembered in
``data/brownout.json``. A PDF report is saved to ``reports/`` when the run ends.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QBrush, QCloseEvent, QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import config, rootline
from ..brownout.model import BrownoutReport, BrownoutState, EventEntry, EventType, FirmwareStep, format_duration
from ..brownout.runner import BrownoutRunner
from ..firmware import FirmwareError, FirmwareImage, format_size, load_image
from ..models import ConnectionState, DeviceInfo
from ..ota.protocol import BLOCK_SIZE
from .info_dialog import STATE_TONES
from .packet_trace import PacketTraceView
from .theme import TOKENS, mono_font
from .widgets import Card, ToneLabel, fit_to_screen, gap_card, make_button, muted_label, repolish

logger = logging.getLogger(__name__)

STATE_CHIP_TONES = {
    BrownoutState.IDLE: "neutral",
    BrownoutState.COMPLETED: "success",
    BrownoutState.STOPPED: "warning",
    BrownoutState.FAILED: "danger",
    BrownoutState.RETRY_FIRMWARE: "warning",
    BrownoutState.WAITING_CONNECTION: "warning",
}
EVENT_STYLE = {  # icon, colour token, bold
    EventType.INFO: ("ℹ", "info", False),
    EventType.SUCCESS: ("✔", "success", True),
    EventType.WARNING: ("⚠", "warning", True),
    EventType.ERROR: ("✖", "danger", True),
}
RESULT_TONES = {"PASS": "success", "FAIL": "danger", "STOPPED": "warning"}


def _stored_path(path: Path) -> str:
    """Firmware inside the tool folder is saved relative to it, so it survives copying the folder."""
    try:
        return str(path.resolve().relative_to(config.APP_DIR))
    except ValueError:
        return str(path)


class FirmwareRow(QFrame):
    """One firmware in the sequence: a .bin file and the version it must report."""

    remove_requested = Signal(object)  # FirmwareRow
    changed = Signal()

    def __init__(self, browse_dir: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("CharRow")
        self._image: FirmwareImage | None = None
        self.browse_dir = browse_dir

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 8, 10)
        layout.setSpacing(6)
        top = QHBoxLayout()
        self._title = QLabel()
        self._title.setObjectName("FieldKey")
        self._remove = make_button("✕", "ghost", "Remove this firmware")
        self._remove.clicked.connect(lambda: self.remove_requested.emit(self))
        top.addWidget(self._title, 1)
        top.addWidget(self._remove)
        layout.addLayout(top)

        layout.addWidget(self._caption("Firmware file (.bin)"))
        file_row = QHBoxLayout()
        self._path = QLineEdit()
        self._path.setReadOnly(True)
        self._path.setPlaceholderText("No file selected")
        self._browse = make_button("Browse…", tooltip="Choose the firmware image")
        self._browse.clicked.connect(self._choose)
        file_row.addWidget(self._path, 1)
        file_row.addWidget(self._browse)
        layout.addLayout(file_row)
        self._info = muted_label()
        self._info.setWordWrap(True)
        layout.addWidget(self._info)

        layout.addWidget(self._caption("Expected version"))
        self._version = QLineEdit()
        self._version.setPlaceholderText("e.g. 35.39.4.4")
        self._version.textChanged.connect(self.changed)
        layout.addWidget(self._version)

    @staticmethod
    def _caption(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("RowTitle")
        return label

    def set_number(self, number: int, removable: bool) -> None:
        self._title.setText(f"FIRMWARE {number}")
        self._remove.setVisible(removable)

    def set_locked(self, locked: bool) -> None:
        for widget in (self._browse, self._version, self._remove):
            widget.setEnabled(not locked)

    @property
    def image(self) -> FirmwareImage | None:
        return self._image

    @property
    def expected_version(self) -> str:
        return self._version.text().strip()

    def load(self, path: str, version: str) -> None:
        self._version.setText(version)
        if path:
            self._set_file(path, quiet=True)

    def load_settings(self, saved: dict, path: str) -> None:
        """One saved row; ``path``: its file resolved on this PC ('' when missing)."""
        self.load(path, str(saved.get("version", "")))

    def to_settings(self) -> dict:
        return {"path": _stored_path(self._image.path) if self._image else "", "version": self.expected_version}

    def step(self) -> FirmwareStep | None:
        return FirmwareStep(self._image, self.expected_version) if self._image else None

    def _choose(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, "Select firmware file", str(self.browse_dir), config.FIRMWARE_FILE_FILTER)
        if path:
            self.browse_dir = Path(path).parent
            self._set_file(path, quiet=False)

    def _set_file(self, path: str, quiet: bool) -> None:
        self._path.setText(path)
        try:
            self._image = load_image(path)
        except FirmwareError as exc:
            self._image = None
            self._info.setText(f"⚠ {exc}")
            if not quiet:
                QMessageBox.warning(self, "Firmware file", str(exc))
        else:
            image = self._image
            note = "" if image.path.suffix.lower() in config.FIRMWARE_SENDABLE else "  ·  ⚠ only .bin can be sent"
            self._info.setText(f"{format_size(image.size)}  ·  CRC32 0x{image.crc32:08X}{note}")
        self.changed.emit()

    def problem(self) -> str | None:
        if self._image is None:
            return "choose a firmware file"
        if self._image.path.suffix.lower() not in config.FIRMWARE_SENDABLE:
            return "only raw binary (.bin) images can be sent"
        if not self.expected_version:
            return "enter the expected version"
        return None


class BrownoutDialog(QDialog):
    TITLE = "Firmware Brownout"
    SETTINGS_KEY = "brownout"            # config.json tools.BLE-ATE.<key>
    DEFAULTS_FILE: Path | None = None    # shipped starting values for a PC with nothing saved
    ROW_CLASS: type[FirmwareRow] = FirmwareRow
    SEQUENCE_SUBTITLE = ("Flashed in this order every cycle; each must report its expected version before "
                         "the next one is sent.")
    CYCLES_TITLE = "Brownout cycle count"
    ACK_KB_PER_S = 4.0  # mode 1: waiting for the ACKs limits the rate to about this
    GAP_DEFAULT_MS = config.OTA_PACKET_GAP_MS  # when nothing is saved

    def __init__(self, runner: BrownoutRunner, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{config.APP_NAME} — {self.TITLE}")
        fit_to_screen(self, 1180, 760)
        self.setModal(False)
        self._runner = runner
        self._device: DeviceInfo | None = None
        self._connected = False
        self._locked: str | None = None  # another update or brownout owns the charger
        self._rows: list[FirmwareRow] = []
        self._browse_dir = config.FIRMWARE_DIR if config.FIRMWARE_DIR.is_dir() else config.APP_DIR
        self._last_report_path: Path | None = None
        self._shutting_down = False

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 16)
        root.setSpacing(12)
        root.addLayout(self._build_title())

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(12)
        split.addWidget(self._build_config())
        split.addWidget(self._build_log())
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 7)
        split.setSizes([420, 740])
        root.addWidget(split, 1)

        runner.state_changed.connect(self._on_state)
        runner.event_logged.connect(self._append_event)
        runner.progress_changed.connect(self._update_progress)
        runner.transfer_progress.connect(self._on_transfer)
        runner.finished.connect(self._on_finished)

        self._loading = True
        self._load_settings()
        self._loading = False
        self._on_state(runner.state)
        self.set_connection(ConnectionState.DISCONNECTED, None)

    def open_window(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    # ---- layout -------------------------------------------------------------

    def _build_title(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)
        title = QLabel(self.TITLE)
        title.setObjectName("EmptyTitle")
        self._charger = ToneLabel("Chip")
        self._state_chip = ToneLabel("Chip")
        row.addWidget(title)
        row.addStretch(1)
        row.addWidget(self._charger)
        row.addWidget(self._state_chip)
        return row

    def _build_config(self) -> QWidget:
        panel = QWidget()
        outer = QVBoxLayout(panel)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("Body")
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 6, 0)
        body.setSpacing(12)

        sequence = Card("Firmware sequence", self.SEQUENCE_SUBTITLE)
        self._rows_box = QVBoxLayout()
        self._rows_box.setSpacing(8)
        sequence.body.addLayout(self._rows_box)
        self._add_btn = make_button("+  Add another firmware", tooltip="Append a firmware to the sequence")
        self._add_btn.clicked.connect(lambda: self._add_row())
        sequence.body.addWidget(self._add_btn)
        body.addWidget(sequence)

        cycles = Card(self.CYCLES_TITLE)
        row = QHBoxLayout()
        self._cycles = QSpinBox()
        self._cycles.setRange(1, 10000)
        self._cycles.setValue(1)
        self._cycles.setMinimumWidth(90)
        self._cycles.valueChanged.connect(self._on_rows_changed)
        self._estimate = muted_label()
        row.addWidget(self._cycles)
        row.addWidget(QLabel("cycles"))
        row.addStretch(1)
        cycles.body.addLayout(row)
        cycles.body.addWidget(self._estimate)
        body.addWidget(cycles)
        gap_settings, self._gap = self._gap_card()
        self._gap.valueChanged.connect(self._on_rows_changed)
        body.addWidget(gap_settings)
        self._build_extra_settings(body)
        body.addStretch(1)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        progress = Card("Progress")
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        self._counters: dict[str, QLabel] = {}
        for i, (key, caption) in enumerate((("cycle", "Current cycle"), ("firmware", "Current firmware"),
                                           ("results", "Verified"), ("retries", "Firmware retries"),
                                           ("packets", "Packet retries"))):
            label = QLabel(caption)
            label.setObjectName("Muted")
            value = QLabel("—")
            value.setObjectName("FieldValue")
            value.setAlignment(Qt.AlignmentFlag.AlignRight)
            grid.addWidget(label, i, 0)
            grid.addWidget(value, i, 1)
            self._counters[key] = value
        progress.body.addLayout(grid)
        self._bar = QProgressBar()
        self._bar.setObjectName("UpdateProgress")
        self._bar.setRange(0, 100)
        self._bar.setValue(0)
        self._bar.setFormat("Transfer %p%")
        progress.body.addWidget(self._bar)
        self._status = QLabel()
        self._status.setObjectName("SaveStatus")
        self._status.setWordWrap(True)
        self._status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        progress.body.addWidget(self._status)
        outer.addWidget(progress)

        buttons = QHBoxLayout()
        self._start_btn = make_button("▷  Start automation", "primary")
        self._start_btn.clicked.connect(self._start)
        self._stop_btn = make_button("■  Stop automation", "danger", "Stop after cancelling the current step")
        self._stop_btn.clicked.connect(self._stop)
        buttons.addWidget(self._start_btn, 1)
        buttons.addWidget(self._stop_btn, 1)
        outer.addLayout(buttons)
        foot = QHBoxLayout()
        self._report_btn = make_button("Generate report", tooltip="Write the PDF report of the last run again, "
                                                                  "into its session folder")
        self._report_btn.clicked.connect(self._save_report_as)
        self._open_btn = make_button("Open session folder", tooltip="The last run's folder: report, trace, "
                                                                    "session.json")
        self._open_btn.clicked.connect(self._open_last_report)
        close = make_button("Close", tooltip="Hide this window; a running automation continues")
        close.clicked.connect(self.close)
        foot.addWidget(self._report_btn)
        foot.addWidget(self._open_btn)
        foot.addStretch(1)
        foot.addWidget(close)
        outer.addLayout(foot)
        return panel

    def _gap_card(self) -> tuple[Card, QSpinBox]:
        return gap_card()

    def _build_extra_settings(self, body: QVBoxLayout) -> None:
        """More settings cards under the gap (none here)."""

    def _build_log(self) -> QWidget:
        tabs = QTabWidget()
        tabs.addTab(self._build_events(), "Automation event log")
        self._trace = PacketTraceView()
        self._runner.packet_logged.connect(self._trace.add_event)
        self._runner.transfer_marker.connect(self._trace.add_marker)
        trace_tab = QWidget()
        trace_layout = QVBoxLayout(trace_tab)
        trace_layout.setContentsMargins(4, 4, 4, 4)
        trace_layout.addWidget(muted_label(
            "Every BLE packet of the transfers: step, packet number, image address (@0x…) and attempt. "
            "Retries and failures show their cause. The full trace is saved next to the report."))
        trace_layout.addWidget(self._trace, 1)
        tabs.addTab(trace_tab, "Packet trace (TX / RX)")
        return tabs

    def _build_events(self) -> QWidget:
        card = QWidget()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(4, 4, 4, 4)
        top = QHBoxLayout()
        top.addWidget(muted_label("Steps, results, and every retry or failure with its reason."), 1)
        clear = make_button("Clear", "ghost", "Clear the log view (the report keeps every event)")
        clear.clicked.connect(lambda: self._log.setRowCount(0))
        top.addWidget(clear)
        layout.addLayout(top)
        self._log = QTableWidget(0, 3)
        self._log.setHorizontalHeaderLabels(["TIME", "", "EVENT"])
        self._log.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._log.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._log.setShowGrid(False)
        self._log.setWordWrap(True)
        self._log.setFont(mono_font(12))
        self._log.verticalHeader().setVisible(False)
        header = self._log.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(1, 28)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self._log.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self._log, 1)
        return card

    # ---- sequence rows ------------------------------------------------------

    def _add_row(self, saved: dict | None = None, path: str = "") -> FirmwareRow:
        row = self.ROW_CLASS(self._browse_dir)
        row.remove_requested.connect(self._remove_row)
        row.changed.connect(self._on_rows_changed)
        self._rows.append(row)
        self._rows_box.addWidget(row)
        row.load_settings(saved or {}, path)
        self._renumber()
        return row

    @Slot(object)
    def _remove_row(self, row: FirmwareRow) -> None:
        if len(self._rows) <= 1:
            return
        self._rows.remove(row)
        row.deleteLater()
        self._renumber()
        self._on_rows_changed()

    def _renumber(self) -> None:
        for number, row in enumerate(self._rows, 1):
            row.set_number(number, len(self._rows) > 1)
        self._refresh_controls()

    @Slot()
    def _on_rows_changed(self) -> None:
        chosen = [row.browse_dir for row in self._rows if row.image]
        if chosen:
            self._browse_dir = chosen[-1]  # new rows open where the last file was picked
        self._save_settings()
        self._refresh_controls()

    # ---- settings -----------------------------------------------------------

    def _load_settings(self) -> None:
        """config.json tools.BLE-ATE.<SETTINGS_KEY>; nothing saved yet: the shipped defaults file."""
        rows: list[dict[str, str]] = []
        data = rootline.load_settings(self.SETTINGS_KEY)
        if data is None and self.DEFAULTS_FILE is not None and self.DEFAULTS_FILE.exists():
            try:
                data = json.loads(self.DEFAULTS_FILE.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                logger.warning("Could not read %s: %s", self.DEFAULTS_FILE, exc)
        try:
            if data:
                rows = [r for r in data.get("firmware", []) if isinstance(r, dict)]
                self._cycles.setValue(int(data.get("cycles", 1)))
                self._gap.setValue(int(data.get("gap_ms", self.GAP_DEFAULT_MS)))
                self._load_extra(data)
        except (ValueError, TypeError, AttributeError) as exc:
            logger.warning("The saved %s settings are not valid: %s", self.SETTINGS_KEY, exc)
        for r in rows or [{}, {}]:
            saved = str(r.get("path", ""))
            # A file missing here (settings from another PC) leaves the row empty, not an error.
            path = config.APP_DIR / saved if saved else None
            self._add_row(r, str(path) if path and path.is_file() else "")

    def _save_settings(self) -> None:
        if self._loading:
            return
        data = {
            "version": 1,
            "cycles": self._cycles.value(),
            "firmware": [row.to_settings() for row in self._rows],
            "gap_ms": self._gap.value(),
        }
        self._save_extra(data)
        if not rootline.save_settings(self.SETTINGS_KEY, data):
            logger.warning("The %s settings were not saved (see above)", self.SETTINGS_KEY)

    def _load_extra(self, data: dict) -> None:
        """Settings a subclass adds to the saved section."""

    def _save_extra(self, data: dict) -> None:
        """Add a subclass's settings to the section being saved."""

    # ---- actions ------------------------------------------------------------

    def set_locked(self, reason: str | None) -> None:
        """Disable Start while ``reason`` is set."""
        self._locked = reason
        self._refresh_controls()

    def _start_blocker(self) -> str | None:
        if self._runner.running:
            return "The automation is running."
        if self._locked:
            return self._locked
        for number, row in enumerate(self._rows, 1):
            problem = row.problem()
            if problem:
                return f"Firmware {number}: {problem}."
        if not self._connected:
            return "Connect to the charger first."
        return None

    @Slot()
    def _start(self) -> None:
        if self._start_blocker() is not None:
            return
        steps = [step for step in (row.step() for row in self._rows) if step is not None]
        cycles = self._cycles.value()
        device = self._device.display_name if self._device else "the charger"
        answer = QMessageBox.warning(
            self, f"Start {self.TITLE}",
            f"Flash {len(steps)} firmware file(s) × {cycles} cycle(s) = {len(steps) * cycles} update(s) "
            f"on {device}?\n\n{self._estimate.text()}\n\n"
            "Each image is sent over BLE, the charger reboots to install it, and the reported "
            "Software Version must match the expected version before the next one is sent. "
            "Keep the charger powered and in range. Terminal commands are paused during transfers.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._save_settings()
        if not self._runner.can_start(steps, cycles):
            self._set_status("Could not start: check the connection and the sequence.", "danger")
            return
        address = self._device.address if self._device else ""
        name = f"{self._device.display_name} ({address})" if self._device else address
        # The run is a Rootline session from here: no data folder, no run [D6].
        session = rootline.start_session(self, rootline.device_label(address, name), {
            "automation": self.TITLE, "cycles": cycles, "gapMs": self._gap.value(),
            "firmware": [{"file": s.image.name, "name": s.name, "expected": s.expected_version,
                          "ack": s.ack} for s in steps], **self._session_extra()})
        if session is None:
            self._set_status("Not started: no Rootline data folder (every run is saved there).", "danger")
            return
        self._configure_runner()
        self._log.setRowCount(0)
        self._trace.clear()
        self._last_report_path = None
        if not self._runner.start(steps, cycles, address, name, session):
            rootline.end_session(session, "failed", reason="the automation could not start")
            self._set_status("Could not start: check the connection and the sequence.", "danger")

    def _session_extra(self) -> dict:
        """More session.json fields of a run."""
        return {}

    def _configure_runner(self) -> None:
        self._runner.gap_ms = self._gap.value()

    @Slot()
    def _stop(self) -> None:
        if not self._runner.running:
            return
        answer = QMessageBox.question(
            self, f"Stop {self.TITLE}",
            "Stop the automation? A transfer in progress is cancelled; the charger discards the "
            "partial file and keeps its current firmware. The report is saved with the results so far.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._runner.stop()

    @Slot()
    def _save_report_as(self) -> None:
        if not self._runner.has_results:
            return
        from ..brownout.report import write_report

        report = self._runner.report()
        session = self._runner.session
        if session is None:
            return
        try:
            self._last_report_path = write_report(report, rootline.session_file(session, "report", ".pdf"))
        except Exception as exc:  # noqa: BLE001 - report errors must not break the window
            logger.exception("Report generation failed")
            QMessageBox.critical(self, "Report", f"Could not write the report:\n{exc}")
            return
        self._set_status(f"Report saved: {self._last_report_path}", "success")
        self._refresh_controls()

    @Slot()
    def _open_last_report(self) -> None:
        folder = self._last_report_path or (self._runner.session.dir if self._runner.session else None)
        if folder is None:
            return
        try:
            rootline.open_folder(folder)
        except OSError as exc:
            self._set_status(f"Could not open the folder: {exc}", "danger")

    def _auto_save(self, report: BrownoutReport) -> str:
        """The runner wrote the report into the session folder when the run ended."""
        self._last_report_path = self._runner.report_path
        if self._last_report_path is None:
            return "The report could not be saved automatically (see the log). Use Generate report."
        return f"Report saved to {self._last_report_path}"

    # ---- runner events ------------------------------------------------------

    @Slot(object)
    def _on_state(self, state: BrownoutState) -> None:
        tone = STATE_CHIP_TONES.get(state, "info")
        if state is BrownoutState.COMPLETED:
            result = self._runner.report().overall_result
            tone = RESULT_TONES.get(result, "success")
            self._state_chip.set_tone(result, tone)
        else:
            self._state_chip.set_tone(state.value.upper(), tone)
        if state.running:
            self._set_status(f"{state.value}…", tone if tone != "neutral" else "info")
        elif state is BrownoutState.IDLE:
            self._set_status("Configure the sequence and press Start.", "info")
        if state is not BrownoutState.SENDING_FIRMWARE and state.running:
            self._bar.setValue(0)
        self._update_progress()
        self._refresh_controls()

    @Slot(object)
    def _append_event(self, event: EventEntry) -> None:
        icon, token, bold = EVENT_STYLE[event.type]
        colour = QBrush(QColor(TOKENS[token]))
        row = self._log.rowCount()
        self._log.insertRow(row)
        cells = [event.timestamp.strftime("%H:%M:%S"), icon, event.message]
        for column, text in enumerate(cells):
            item = QTableWidgetItem(text)
            if column == 0:
                item.setForeground(QBrush(QColor(TOKENS["muted"])))
            else:
                item.setForeground(colour)
            if bold and column == 2:
                font = QFont(self._log.font())
                font.setBold(True)
                item.setFont(font)
            item.setTextAlignment(Qt.AlignmentFlag.AlignTop | (
                Qt.AlignmentFlag.AlignHCenter if column == 1 else Qt.AlignmentFlag.AlignLeft))
            self._log.setItem(row, column, item)
        bar = self._log.verticalScrollBar()
        if bar.value() >= bar.maximum() - 40:
            self._log.scrollToBottom()

    @Slot()
    def _update_progress(self) -> None:
        r = self._runner
        started = r.state is not BrownoutState.IDLE
        self._counters["cycle"].setText(f"{r.cycle} / {r.cycle_count}" if started else "—")
        self._counters["firmware"].setText(f"{r.firmware_position} / {r.firmware_total}" if started else "—")
        report = r.report() if started else None
        self._counters["results"].setText(
            f"{report.passed} passed · {report.failed} failed" if report else "—")
        self._counters["retries"].setText(str(r.total_retries) if started else "—")
        self._counters["packets"].setText(str(r.total_packet_retries) if started else "—")

    @Slot(int, int)
    def _on_transfer(self, sent: int, total: int) -> None:
        self._bar.setRange(0, max(1, total))
        self._bar.setValue(sent)

    @Slot(object)
    def _on_finished(self, report: BrownoutReport) -> None:
        self._update_progress()
        result = report.overall_result
        tone = RESULT_TONES.get(result, "danger")
        self._state_chip.set_tone(result, tone)
        summary = {
            "PASS": "Completed — all cycles passed",
            "STOPPED": "Stopped by the operator",
        }.get(result, f"Completed with failures — {report.failed} failed" if report.failed else "Failed")
        self._set_status(summary, tone)
        saved = self._auto_save(report)
        self._refresh_controls()
        if self._shutting_down:
            return
        box = QMessageBox(QMessageBox.Icon.Information if result == "PASS" else QMessageBox.Icon.Warning,
                          f"{self.TITLE} Completed",
                          f"{result}\n\n{report.passed} of {len(report.history)} verification(s) passed, "
                          f"{report.retries} retries, {report.current_cycle} / {report.cycle_count} cycle(s) "
                          f"in {format_duration(report.duration_s)}.\n\n{saved}",
                          QMessageBox.StandardButton.Close, self)
        open_btn = box.addButton("Open report", QMessageBox.ButtonRole.AcceptRole) \
            if self._last_report_path else None
        self.open_window()
        box.exec()
        if open_btn is not None and box.clickedButton() is open_btn:
            self._open_last_report()

    # ---- view updates -------------------------------------------------------

    def set_connection(self, state: ConnectionState, device: DeviceInfo | None) -> None:
        self._connected = state is ConnectionState.CONNECTED
        if device is not None:
            self._device = device
        label = f"{state.value.upper()}  ·  {device.display_name}" if device else state.value.upper()
        self._charger.set_tone(label, STATE_TONES[state])
        self._refresh_controls()

    def _refresh_controls(self) -> None:
        running = self._runner.running
        blocker = self._start_blocker()
        self._start_btn.setEnabled(blocker is None)
        self._start_btn.setToolTip(blocker or f"Start the {self.TITLE} automation")
        self._stop_btn.setEnabled(running)
        self._add_btn.setEnabled(not running)
        self._cycles.setEnabled(not running)
        self._gap.setEnabled(not running)
        for row in self._rows:
            row.set_locked(running)
            row.set_number(self._rows.index(row) + 1, len(self._rows) > 1 and not running)
        self._report_btn.setEnabled(self._runner.has_results)
        self._open_btn.setEnabled(self._last_report_path is not None)
        updates = len(self._rows) * self._cycles.value()
        # The transfer rate plus ~45 s to reboot, reconnect and read the version per update.
        seconds = self._transfer_seconds() * self._cycles.value() + updates * 45
        # The gap is remembered between runs, so it's shown here and in the Start confirmation.
        self._estimate.setText(f"{updates} update(s) · estimated {format_duration(seconds)} · "
                               f"{self._rate_text()}")
        if not running and self._runner.state is BrownoutState.IDLE and blocker:
            self._set_status(blocker, "warning" if blocker != "The automation is running." else "info")
        elif not running and self._runner.state is BrownoutState.IDLE:
            self._set_status("Ready. Press Start automation.", "info")

    def _transfer_seconds(self) -> float:
        """Sending every file of one cycle."""
        return sum(row.image.size for row in self._rows if row.image) / (self._estimated_kb_per_s() * 1024)

    def _rate_text(self) -> str:
        return f"at ~{self._estimated_kb_per_s():g} KB/s · {self._gap.value()} ms gap"

    def _gap_kb_per_s(self) -> float:
        return BLOCK_SIZE / self._gap.value() * 1000 / 1024

    def _estimated_kb_per_s(self) -> float:
        """Waiting for the ACKs limits the rate to about 4 KB/s; a long gap can limit it further."""
        rate = self.ACK_KB_PER_S
        return round(min(rate, self._gap_kb_per_s()), 1) if self._gap.value() else rate

    def _set_status(self, text: str, tone: str) -> None:
        self._status.setText(text)
        self._status.setProperty("tone", tone)
        repolish(self._status)

    def shutdown(self) -> None:
        """App is quitting: stop a running automation and save its report without prompts."""
        self._shutting_down = True
        self._runner.stop()
        self.close()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt override
        self._save_settings()
        super().closeEvent(event)
