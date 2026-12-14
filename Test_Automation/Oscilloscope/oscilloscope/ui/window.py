"""Oscilloscope window (Test Automation → Oscilloscope).

Every control is wired to real logic; nothing here talks to an instrument on the UI thread:
acquisition runs in the AcquisitionWorker, test sequences in the TestRunner, and their results reach
the UI through Qt signals (queued across threads). The viewer only ever draws acquired samples, and
anything from the simulator carries a SIMULATED label.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable

import pyqtgraph as pg
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from rootline_common import ui as rl_ui
from rootline_common.errors import DataRootNotSet, DataRootUnavailable

from oscilloscope import __version__, paths
from oscilloscope.acquisition.manager import AcquisitionManager
from oscilloscope.communication.connection_manager import ConnectionManager, ConnectionState, ReconnectPolicy
from oscilloscope.communication.discovery import DiscoveredInstrument, DiscoveryResult, discover
from oscilloscope.drivers.errors import OscilloscopeError, UnsupportedFeature
from oscilloscope.drivers.registry import driver_factory
from oscilloscope.drivers.simulated_driver import CP_LEVELS, SimulatedOscilloscopeDriver
from oscilloscope.iec61851 import DISCLAIMER, load_limits
from oscilloscope.measurements import MEASUREMENTS, compare, software_measurements
from oscilloscope.models.instrument import InstrumentInfo
from oscilloscope.models.session import EventCategory, EventLevel, SessionStatus
from oscilloscope.models.settings import ChannelSettings, TimebaseSettings, TriggerSettings
from oscilloscope.models.test_result import TestResult
from oscilloscope.models.waveform import Waveform
from oscilloscope.reports import compare_sessions, generate_reports
from oscilloscope.reports.pdf_report import SAFETY
from oscilloscope.session_logger.session_manager import SessionManager
from oscilloscope.session_logger.store import SessionStore
from oscilloscope.test_cases import TestContext, create, library
from oscilloscope.test_cases.runner import InstrumentSetup, TestRunner, default_cp_setup
from oscilloscope.utils.config import load_config, save_user_overrides
from oscilloscope.utils.error_handler import ErrorHandler
from oscilloscope.utils.validators import normalise_resource
from oscilloscope.waveform.export import export_csv, export_settings
from oscilloscope.waveform.storage import load_waveform, save_waveform

LOGGER = logging.getLogger(__name__)
CHANNELS = ("CH1", "CH2", "CH3", "CH4")
COLOURS = ("#f2c200", "#12b5c9", "#e0457b", "#4caf50")
PROBES = (1.0, 10.0, 100.0)


class Bridge(QObject):
    """Signals emitted from worker threads; Qt delivers them on the UI thread."""

    result = Signal(object)
    progress = Signal(str)
    finished = Signal(object)
    error = Signal(object)
    state = Signal(object)
    event = Signal(str)


def _item(text: object) -> QTableWidgetItem:
    item = QTableWidgetItem("" if text is None else str(text))
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return item


def _fmt(value: float | None, unit: str) -> str:
    if value is None:
        return "—"
    return f"{value:.6g} {unit}"


class OscilloscopeWindow(QMainWindow):
    def __init__(self, *, sessions_dir: Path | None = None, settings_file: Path | None = None,
                 discover_fn: Callable[..., DiscoveryResult] = discover, ask_on_start: bool = True,
                 simulator_factory: Callable[[], SimulatedOscilloscopeDriver] | None = None) -> None:
        super().__init__()
        self.setWindowTitle(f"Oscilloscope · Rootline Test Automation {__version__}")
        # No sessions_dir: sessions are Rootline sessions in {dataRoot}\\SCOPE (tests pass a folder).
        self.settings_file = settings_file or paths.settings_file()
        self.config = load_config(paths.DEFAULTS_FILE, self.settings_file)
        self.limits = load_limits()
        self.store = SessionStore(sessions_dir) if sessions_dir is not None else SessionStore(rootline=True)
        self._last_session_folder: Path | None = None   # exports are offered there
        self.operator = self.config.get("sessions", {}).get("operator", "")
        self.sessions = SessionManager(self.store, operator=self.operator or "unknown")
        self.bridge = Bridge()
        self.errors = ErrorHandler(record_event=self._record_event_safe, notify=self._show_error)
        self._discover_fn = discover_fn
        self._simulator_factory = simulator_factory or (lambda: SimulatedOscilloscopeDriver(realtime=True))
        self.discovered: list[DiscoveredInstrument] = []
        self.connection: ConnectionManager | None = None
        self.acquisition: AcquisitionManager | None = None
        self.info: InstrumentInfo | None = None
        self.runner: TestRunner | None = None
        self.last_frame: dict[str, Waveform] = {}
        self.overlay: Waveform | None = None
        self.frozen = False

        self.bridge.result.connect(self._on_result)
        self.bridge.progress.connect(lambda m: self.progress_label.setText(m))
        self.bridge.finished.connect(self._on_sequence_finished)
        self.bridge.error.connect(lambda exc: self.errors.handle(exc, "Acquisition"))
        self.bridge.state.connect(self._on_state)
        self.bridge.event.connect(self._append_log)

        self._build()
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._poll)
        self._timer.start()
        self._refresh_enabled()
        self.refresh_history()
        if ask_on_start:
            QTimer.singleShot(0, self._startup_checks)

    # ================================================================ layout

    def _build(self) -> None:
        root = QWidget()
        layout = QVBoxLayout(root)
        header = QHBoxLayout()
        title = QLabel("<b>Oscilloscope</b> — universal DSO interface and IEC 61851-1 CP characterisation")
        self.mode_chip = QLabel("NO INSTRUMENT")
        self.state_chip = QLabel("DISCONNECTED")
        for chip in (self.mode_chip, self.state_chip):
            chip.setStyleSheet("padding:2px 8px;border-radius:8px;background:#e6e6e6;font-weight:600")
        header.addWidget(title, 1)
        header.addWidget(self.mode_chip)
        header.addWidget(self.state_chip)
        layout.addLayout(header)
        self.banner = QLabel("")
        self.banner.setWordWrap(True)
        self.banner.setVisible(False)
        self.banner.setStyleSheet("background:#fff4e5;border:1px solid #f0b14a;padding:6px")
        layout.addWidget(self.banner)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(self._left_panel())
        right = QSplitter(Qt.Orientation.Vertical)
        right.addWidget(self._plot_panel())
        right.addWidget(self._tabs())
        right.setSizes([450, 380])
        split.addWidget(right)
        split.setSizes([430, 1100])
        layout.addWidget(split, 1)
        self.setCentralWidget(root)

    def _left_panel(self) -> QScrollArea:
        area = QScrollArea()
        area.setWidgetResizable(True)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.addWidget(self._instrument_group())
        lay.addWidget(self._channel_group())
        lay.addWidget(self._timebase_group())
        lay.addWidget(self._acquisition_group())
        lay.addWidget(self._simulator_group())
        lay.addStretch(1)
        area.setWidget(body)
        area.setMinimumWidth(410)
        return area

    def _instrument_group(self) -> QGroupBox:
        box = QGroupBox("Instrument")
        lay = QVBoxLayout(box)
        row = QHBoxLayout()
        self.scan_btn = QPushButton("Scan Instruments")
        self.scan_btn.clicked.connect(self.scan)
        self.serial_check = QCheckBox("Probe serial ports")
        self.serial_check.setToolTip("Off by default: probing unknown serial devices can have side effects")
        row.addWidget(self.scan_btn)
        row.addWidget(self.serial_check)
        lay.addLayout(row)
        self.instrument_table = QTableWidget(0, 6)
        self.instrument_table.setHorizontalHeaderLabels(["Manufacturer", "Model", "Serial", "Firmware", "Interface",
                                                         "Status"])
        self.instrument_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.instrument_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.instrument_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.instrument_table.setMinimumHeight(120)
        lay.addWidget(self.instrument_table)
        self.manual_edit = QLineEdit()
        self.manual_edit.setPlaceholderText("Manual address, e.g. 192.168.1.50 or TCPIP0::…::INSTR")
        lay.addWidget(self.manual_edit)
        row2 = QHBoxLayout()
        self.connect_btn = QPushButton("Connect")
        self.connect_btn.clicked.connect(self.connect_selected)
        self.disconnect_btn = QPushButton("Disconnect")
        self.disconnect_btn.clicked.connect(self.disconnect_instrument)
        row2.addWidget(self.connect_btn)
        row2.addWidget(self.disconnect_btn)
        lay.addLayout(row2)
        self.caps_table = QTableWidget(0, 3)
        self.caps_table.setHorizontalHeaderLabels(["Capability", "Supported", "Reason"])
        self.caps_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.caps_table.setMinimumHeight(140)
        lay.addWidget(self.caps_table)
        return box

    def _channel_group(self) -> QGroupBox:
        box = QGroupBox("Channels")
        grid = QGridLayout(box)
        for col, text in enumerate(("", "On", "V/div", "Offset V", "Coupling", "Probe")):
            grid.addWidget(QLabel(text), 0, col)
        self.ch_widgets: dict[str, dict[str, Any]] = {}
        for row, ch in enumerate(CHANNELS, start=1):
            w: dict[str, Any] = {"enabled": QCheckBox(), "vdiv": QDoubleSpinBox(), "offset": QDoubleSpinBox(),
                                 "coupling": QComboBox(), "probe": QComboBox()}
            w["enabled"].setChecked(ch in ("CH1", "CH2"))
            w["vdiv"].setRange(0.001, 100.0)
            w["vdiv"].setDecimals(3)
            w["vdiv"].setValue(5.0 if ch == "CH1" else 2.0)
            w["offset"].setRange(-500.0, 500.0)
            w["offset"].setDecimals(3)
            w["coupling"].addItems(["DC", "AC", "GND"])
            for p in PROBES:
                w["probe"].addItem(f"{p:g}×", p)
            w["probe"].setCurrentIndex(1)
            label = QLabel(ch)
            label.setStyleSheet(f"color:{COLOURS[row - 1]};font-weight:700")
            grid.addWidget(label, row, 0)
            for col, key in enumerate(("enabled", "vdiv", "offset", "coupling", "probe"), start=1):
                grid.addWidget(w[key], row, col)
            self.ch_widgets[ch] = w
        self.apply_channels_btn = QPushButton("Apply channels")
        self.apply_channels_btn.clicked.connect(self.apply_channels)
        grid.addWidget(self.apply_channels_btn, len(CHANNELS) + 1, 0, 1, 6)
        return box

    def _timebase_group(self) -> QGroupBox:
        box = QGroupBox("Timebase and trigger")
        form = QFormLayout(box)
        self.tdiv_spin = QDoubleSpinBox()
        self.tdiv_spin.setRange(1e-3, 10_000.0)
        self.tdiv_spin.setDecimals(3)
        self.tdiv_spin.setValue(200.0)
        self.tdiv_spin.setSuffix(" µs/div")
        self.hpos_spin = QDoubleSpinBox()
        self.hpos_spin.setRange(-1e6, 1e6)
        self.hpos_spin.setSuffix(" µs")
        self.trig_source = QComboBox()
        self.trig_source.addItems(list(CHANNELS))
        self.trig_level = QDoubleSpinBox()
        self.trig_level.setRange(-500, 500)
        self.trig_level.setDecimals(3)
        self.trig_level.setSuffix(" V")
        self.trig_slope = QComboBox()
        self.trig_slope.addItems(["RISE", "FALL"])
        self.trig_mode = QComboBox()
        self.trig_mode.addItems(["AUTO", "NORMAL", "SINGLE"])
        form.addRow("Timebase", self.tdiv_spin)
        form.addRow("Position", self.hpos_spin)
        form.addRow("Trigger source", self.trig_source)
        form.addRow("Trigger level", self.trig_level)
        form.addRow("Slope", self.trig_slope)
        form.addRow("Mode", self.trig_mode)
        self.apply_timebase_btn = QPushButton("Apply timebase and trigger")
        self.apply_timebase_btn.clicked.connect(self.apply_timebase_trigger)
        form.addRow(self.apply_timebase_btn)
        return box

    def _acquisition_group(self) -> QGroupBox:
        box = QGroupBox("Acquisition")
        grid = QGridLayout(box)
        self.run_btn = QPushButton("Run")
        self.run_btn.clicked.connect(self.run_live)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop_live)
        self.single_btn = QPushButton("Single")
        self.single_btn.clicked.connect(self.single)
        self.autoscale_btn = QPushButton("Autoscale")
        self.autoscale_btn.clicked.connect(self.autoscale)
        self.freeze_check = QCheckBox("Freeze display")
        self.freeze_check.toggled.connect(lambda on: setattr(self, "frozen", on))
        self.fit_btn = QPushButton("Fit view")
        self.fit_btn.setToolTip("Rescale the plot to the waveform (zooming with the mouse turns automatic scaling off)")
        self.fit_btn.clicked.connect(self.fit_view)
        self.save_wf_btn = QPushButton("Save waveform…")
        # lambdas: clicked sends checked=False, which these would take for their optional path
        self.save_wf_btn.clicked.connect(lambda: self.save_waveforms())
        self.load_wf_btn = QPushButton("Load / compare…")
        self.load_wf_btn.clicked.connect(lambda: self.load_waveform_overlay())
        self.csv_btn = QPushButton("Export CSV…")
        self.csv_btn.clicked.connect(lambda: self.export_csv())
        self.png_btn = QPushButton("Export PNG…")
        self.png_btn.clicked.connect(lambda: self.export_png())
        self.shot_btn = QPushButton("Instrument screenshot…")
        self.shot_btn.clicked.connect(lambda: self.instrument_screenshot())
        self.settings_btn = QPushButton("Save instrument settings…")
        self.settings_btn.clicked.connect(lambda: self.save_instrument_settings())
        buttons = (self.run_btn, self.stop_btn, self.single_btn, self.autoscale_btn, self.save_wf_btn,
                   self.load_wf_btn, self.csv_btn, self.png_btn, self.shot_btn, self.settings_btn)
        for i, b in enumerate(buttons):
            grid.addWidget(b, i // 2, i % 2)
        row = (len(buttons) + 1) // 2
        grid.addWidget(self.freeze_check, row, 0)
        grid.addWidget(self.fit_btn, row, 1)
        return box

    def _simulator_group(self) -> QGroupBox:
        box = QGroupBox("Simulator signal (SIMULATED)")
        form = QFormLayout(box)
        self.sim_state = QComboBox()
        self.sim_state.addItems(list(CP_LEVELS))
        self.sim_state.setCurrentText("B")
        self.sim_pwm = QCheckBox("PWM on")
        self.sim_pwm.setChecked(True)
        self.sim_duty = QDoubleSpinBox()
        self.sim_duty.setRange(1.0, 99.0)
        self.sim_duty.setValue(25.0)
        self.sim_duty.setSuffix(" %")
        self.sim_freq = QDoubleSpinBox()
        self.sim_freq.setRange(1.0, 100_000.0)
        self.sim_freq.setValue(1000.0)
        self.sim_freq.setSuffix(" Hz")
        self.sim_noise = QDoubleSpinBox()
        self.sim_noise.setRange(0.0, 5.0)
        self.sim_noise.setDecimals(3)
        self.sim_noise.setValue(0.02)
        self.sim_noise.setSuffix(" V")
        self.sim_unplug = QCheckBox("Unplug cable (fault injection)")
        for w in (self.sim_state, self.sim_duty, self.sim_freq, self.sim_noise):
            (w.currentTextChanged if isinstance(w, QComboBox) else w.valueChanged).connect(self.apply_simulator)
        self.sim_pwm.toggled.connect(self.apply_simulator)
        self.sim_unplug.toggled.connect(self.apply_simulator)
        form.addRow("CP state (CH1)", self.sim_state)
        form.addRow(self.sim_pwm)
        form.addRow("Duty", self.sim_duty)
        form.addRow("Frequency", self.sim_freq)
        form.addRow("Noise σ", self.sim_noise)
        form.addRow(self.sim_unplug)
        self.sim_group = box
        box.setVisible(False)
        return box

    def _plot_panel(self) -> QWidget:
        self.plot = pg.PlotWidget()
        self.plot.setBackground("#101418")
        self.plot.showGrid(x=True, y=True, alpha=0.25)
        self.plot.setLabel("bottom", "time", units="s")
        self.plot.setLabel("left", "voltage", units="V")
        self.curves = {ch: self.plot.plot(pen=pg.mkPen(COLOURS[i], width=1.2), name=ch)
                       for i, ch in enumerate(CHANNELS)}
        for c in self.curves.values():
            c.setDownsampling(auto=True, method="peak")
            c.setClipToView(True)
        self.overlay_curve = self.plot.plot(pen=pg.mkPen("#bbbbbb", width=1, style=Qt.PenStyle.DashLine))
        self.trigger_line = pg.InfiniteLine(angle=0, pen=pg.mkPen("#ff9800", style=Qt.PenStyle.DotLine))
        self.t0_line = pg.InfiniteLine(pos=0.0, angle=90, pen=pg.mkPen("#ff9800", style=Qt.PenStyle.DotLine))
        self.plot.addItem(self.trigger_line)
        self.plot.addItem(self.t0_line)
        self.sim_text = pg.TextItem("SIMULATED", color="#ff5252", anchor=(0, 0))
        self.sim_text.setVisible(False)
        self.plot.addItem(self.sim_text, ignoreBounds=True)
        return self.plot

    def _tabs(self) -> QTabWidget:
        tabs = QTabWidget()
        tabs.addTab(self._measurement_tab(), "Measurements")
        tabs.addTab(self._iec_tab(), "IEC 61851 CP tests")
        tabs.addTab(self._history_tab(), "Sessions")
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        tabs.addTab(self.log_view, "Log")
        self.tabs = tabs
        return tabs

    def _measurement_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        row = QHBoxLayout()
        self.meas_channel = QComboBox()
        self.meas_channel.addItems(list(CHANNELS))
        self.measure_btn = QPushButton("Measure (software + instrument)")
        self.measure_btn.clicked.connect(self.measure)
        row.addWidget(QLabel("Channel"))
        row.addWidget(self.meas_channel)
        row.addWidget(self.measure_btn)
        row.addStretch(1)
        lay.addLayout(row)
        self.meas_table = QTableWidget(0, 6)
        self.meas_table.setHorizontalHeaderLabels(["Measurement", "Software", "Instrument", "Δ", "Agreement", "Note"])
        self.meas_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.meas_table)
        lay.addWidget(QLabel("Verdicts always use the software value from the stored samples; instrument values "
                             "are a cross-check."))
        return w

    def _iec_tab(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        left = QVBoxLayout()
        form = QFormLayout()
        self.cp_channel = QComboBox()
        self.cp_channel.addItems(list(CHANNELS))
        self.cp_probe = QComboBox()
        for p in PROBES:
            self.cp_probe.addItem(f"{p:g}×", p)
        self.cp_probe.setCurrentIndex(1)
        self.expected_state = QComboBox()
        self.expected_state.addItems(["(not set)"] + list(CP_LEVELS))
        self.duty_setpoint = QDoubleSpinBox()
        self.duty_setpoint.setRange(0.0, 100.0)
        self.duty_setpoint.setSuffix(" %")
        self.duty_setpoint.setSpecialValueText("(not set)")
        self.expected_current = QDoubleSpinBox()
        self.expected_current.setRange(0.0, 100.0)
        self.expected_current.setSuffix(" A")
        self.expected_current.setSpecialValueText("(not set)")
        self.contactor_channel = QComboBox()
        self.contactor_channel.addItems(["(none)"] + list(CHANNELS))
        self.expected_sequence = QLineEdit()
        self.expected_sequence.setPlaceholderText("e.g. A,B,C (CP-012)")
        self.interruption_check = QCheckBox("Controlled interruption during capture (CP-019/020)")
        self.apply_setup_check = QCheckBox("Apply the recommended CP setup (5 V/div, 1 ms/div, 100 k points)")
        self.apply_setup_check.setChecked(True)
        form.addRow("CP channel", self.cp_channel)
        form.addRow("Probe", self.cp_probe)
        form.addRow("Expected state (CP-001)", self.expected_state)
        form.addRow("Duty setpoint", self.duty_setpoint)
        form.addRow("Expected current (CP-014)", self.expected_current)
        form.addRow("Contactor channel (CP-021)", self.contactor_channel)
        form.addRow("Expected sequence", self.expected_sequence)
        form.addRow(self.interruption_check)
        form.addRow(self.apply_setup_check)
        left.addLayout(form)
        self.test_list = QListWidget()
        for test_id, cls in library().items():
            item = QListWidgetItem(f"{test_id}  {cls.definition.name}"
                                   + ("  [extra setup]" if cls.definition.extra_setup_required else ""))
            item.setData(Qt.ItemDataRole.UserRole, test_id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if test_id in ("CP-003", "CP-004", "CP-014")
                               else Qt.CheckState.Unchecked)
            item.setToolTip(f"{cls.definition.description}\nClause: {cls.definition.clause}\n"
                            f"Setup: {cls.definition.setup}\nCriterion: {cls.definition.criterion}")
            self.test_list.addItem(item)
        left.addWidget(self.test_list)
        lay.addLayout(left, 1)
        right = QVBoxLayout()
        buttons = QGridLayout()
        self.new_session_btn = QPushButton("New Test Session")
        self.new_session_btn.clicked.connect(self.new_session)
        self.run_selected_btn = QPushButton("Run Selected Tests")
        self.run_selected_btn.clicked.connect(lambda: self.run_tests(self.selected_tests()))
        self.run_all_btn = QPushButton("Run Complete Test Sequence")
        self.run_all_btn.clicked.connect(lambda: self.run_tests(list(library())))
        self.pause_btn = QPushButton("Pause")
        self.pause_btn.clicked.connect(self.toggle_pause)
        self.stop_seq_btn = QPushButton("Stop")
        self.stop_seq_btn.clicked.connect(self.stop_sequence)
        self.finish_btn = QPushButton("Finish Session (reports)")
        self.finish_btn.clicked.connect(lambda: self.finish_session(SessionStatus.COMPLETED))
        for i, b in enumerate((self.new_session_btn, self.run_selected_btn, self.run_all_btn, self.pause_btn,
                               self.stop_seq_btn, self.finish_btn)):
            buttons.addWidget(b, i // 3, i % 3)
        right.addLayout(buttons)
        self.session_label = QLabel("No session")
        self.progress_label = QLabel("")
        right.addWidget(self.session_label)
        right.addWidget(self.progress_label)
        self.results_table = QTableWidget(0, 7)
        self.results_table.setHorizontalHeaderLabels(["Test", "Name", "Status", "Measured", "Expected", "Limit",
                                                      "Message"])
        self.results_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        right.addWidget(self.results_table)
        note = QLabel(DISCLAIMER)
        note.setWordWrap(True)
        right.addWidget(note)
        lay.addLayout(right, 2)
        return w

    def _history_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        row = QHBoxLayout()
        self.history_refresh_btn = QPushButton("Refresh")
        self.history_refresh_btn.clicked.connect(self.refresh_history)
        self.history_open_btn = QPushButton("Open")
        self.history_open_btn.clicked.connect(self.open_history_session)
        self.history_report_btn = QPushButton("Export PDF/CSV")
        self.history_report_btn.clicked.connect(self.export_history_reports)
        self.history_compare_btn = QPushButton("Compare two sessions")
        self.history_compare_btn.clicked.connect(self.compare_history)
        for b in (self.history_refresh_btn, self.history_open_btn, self.history_report_btn, self.history_compare_btn):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.history_table = QTableWidget(0, 9)
        self.history_table.setHorizontalHeaderLabels(["Session ID", "Start", "Instrument", "Tests", "Passed", "Failed",
                                                      "Status", "Origin", "Incomplete"])
        self.history_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.history_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        lay.addWidget(self.history_table)
        self.history_detail = QTableWidget(0, 6)
        self.history_detail.setHorizontalHeaderLabels(["Test / time", "Name / level", "Status / category", "A / message",
                                                       "B", "Δ"])
        self.history_detail.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.history_detail)
        return w

    # ================================================================ start-up

    def _startup_checks(self) -> None:
        if not self.config.get("ui", {}).get("safety_acknowledged"):
            QMessageBox.information(self, "Electrical safety", "⚠ " + SAFETY + "\n\n" + DISCLAIMER)
            self._save_override(("ui", "safety_acknowledged"), True)
        for sid in self.store.incomplete():
            answer = QMessageBox.question(
                self, "Incomplete session found",
                f"Session {sid} was not closed (the application stopped during it). Recover it (keep all data and "
                "allow reports), or close it as aborted?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes)
            if answer == QMessageBox.StandardButton.Yes:
                self.store.recover(sid)
                self._append_log(f"Session {sid} recovered")
            else:
                self.store.close_as_aborted(sid)
                self._append_log(f"Session {sid} closed as aborted")
        self.refresh_history()

    def _save_override(self, key: tuple[str, str], value: Any) -> None:
        import json
        current: dict[str, Any] = {}
        if self.settings_file.exists():
            try:
                current = json.loads(self.settings_file.read_text(encoding="utf-8"))
            except ValueError as exc:
                LOGGER.warning("Settings file unreadable, rewriting: %s", exc)
        current.setdefault(key[0], {})[key[1]] = value
        try:
            save_user_overrides(current, self.settings_file)
        except OSError as exc:
            self.errors.handle(exc, "Saving settings", notify_user=False)

    # ================================================================ messages

    def _record_event_safe(self, level: EventLevel, category: EventCategory, message: str, data: dict[str, Any]) -> None:
        if self.sessions.active:
            self.sessions.log(level, category, message, data)

    def _show_error(self, title: str, message: str) -> None:
        self.banner.setText(f"<b>{title}:</b> {message}")
        self.banner.setVisible(True)
        self._append_log(f"ERROR {title}: {message}")

    def _append_log(self, text: str) -> None:
        self.log_view.appendPlainText(text)

    def _guard(self, context: str, fn: Callable[[], Any]) -> Any:
        """Run a UI action; every failure is shown and logged, never swallowed."""
        try:
            self.banner.setVisible(False)
            return fn()
        except UnsupportedFeature as exc:
            self._show_error(context, f"{exc.feature} is not supported: {exc.reason}")
        except Exception as exc:  # noqa: BLE001 - reported to the user, the session and the application log
            self.errors.handle(exc, context)
        return None

    # ================================================================ instrument

    def scan(self) -> None:
        def work() -> None:
            comm = self.config.get("communication", {})
            disc = self.config.get("discovery", {})
            result = self._discover_fn(idn_timeout_ms=int(comm.get("idn_timeout_ms", 500)),
                                       probe_serial=self.serial_check.isChecked(),
                                       visa_query=disc.get("visa_query", "?*::INSTR"))
            self.discovered = result.instruments
            self.instrument_table.setRowCount(len(result.instruments))
            for row, inst in enumerate(result.instruments):
                values = (inst.manufacturer or "?", inst.model or inst.resource, inst.serial, inst.firmware,
                          inst.interface, inst.status if not inst.message else f"{inst.status}: {inst.message}")
                for col, value in enumerate(values):
                    self.instrument_table.setItem(row, col, _item(value))
            if result.instruments:                       # a real instrument before the simulator
                self.instrument_table.selectRow(next((i for i, inst in enumerate(result.instruments)
                                                      if inst.connectable and not inst.simulated), 0))
            for warning in result.warnings:
                self._append_log(f"Scan: {warning}")
            if result.warnings:
                self.banner.setText("<br>".join(result.warnings))
                self.banner.setVisible(True)
        self._guard("Scan", work)

    def connect_selected(self) -> None:
        def work() -> None:
            manual = self.manual_edit.text().strip()
            if manual:
                resource, idn = normalise_resource(manual), None
            else:
                rows = self.instrument_table.selectionModel().selectedRows()
                if not rows:
                    raise ValueError("Select an instrument from the list or enter its address")
                inst = self.discovered[rows[0].row()]
                if not inst.connectable:
                    # expected, not a fault of the tool: say what to do, no traceback
                    hint = (" Install the USB driver first (Install_USB_Driver.bat in the Oscilloscope folder), or connect "
                            "the scope by LAN and enter its IP address." if "no driver" in inst.message else
                            " Check that it is switched on and that no other program is using it, then scan again.")
                    self._show_error("Cannot connect", f"{inst.model or inst.resource}: {inst.message or inst.status}.{hint}")
                    return
                resource, idn = inst.resource, inst.idn
            factory = driver_factory(resource, idn, simulator=self._simulator_factory)
            policy = ReconnectPolicy.from_config(self.config)
            self.connection = ConnectionManager(factory, policy,
                                                on_event=lambda l, c, m, d: self.bridge.event.emit(f"{c.value}: {m}"))
            self.connection.add_listener(lambda s: self.bridge.state.emit(s))
            self.info = self.connection.connect(resource)
            acq = self.config.get("acquisition", {})
            self.acquisition = AcquisitionManager(self.connection.comms, lambda e: self.bridge.error.emit(e),
                                                  trigger_timeout_s=float(acq.get("trigger_timeout_s", 1.0)),
                                                  queue_size=int(acq.get("frame_queue_size", 3)))
            self.connection.start_heartbeat()
            self._show_capabilities()
            self.sim_group.setVisible(self.info.simulated)
            self.mode_chip.setText("SIMULATED" if self.info.simulated else "HARDWARE")
            self.mode_chip.setStyleSheet("padding:2px 8px;border-radius:8px;font-weight:600;background:"
                                         + ("#ffd6d6" if self.info.simulated else "#d6f5dd"))
            self._append_log(f"Connected: {self.info.label}")
            self._sync_from_simulator()
            self._sync_from_instrument()
        self._guard("Connect", work)
        self._refresh_enabled()

    def disconnect_instrument(self) -> None:
        def work() -> None:
            if self.runner is not None and self.runner.is_alive():
                raise OscilloscopeError("Stop the test sequence before disconnecting")
            if self.acquisition is not None:
                self.acquisition.stop()
            if self.connection is not None:
                self.connection.disconnect()
        self._guard("Disconnect", work)
        self.connection = self.acquisition = self.info = None
        self.last_frame = {}
        for c in self.curves.values():
            c.clear()            # never leave old (e.g. simulated) data on screen after a disconnect
        self.sim_text.setVisible(False)
        self.sim_group.setVisible(False)
        self.mode_chip.setText("NO INSTRUMENT")
        self.caps_table.setRowCount(0)
        self._refresh_enabled()

    def _on_state(self, state: ConnectionState) -> None:
        self.state_chip.setText(state.value)
        if state is ConnectionState.DISCONNECTED and self.info is not None:
            self._show_error("Connection", "Connection lost. Acquisition stopped; reconnect to continue.")
            if self.acquisition is not None:
                self.acquisition.stop()
        self._refresh_enabled()

    def _show_capabilities(self) -> None:
        assert self.info is not None
        caps = self.info.capabilities
        self.caps_table.setRowCount(len(caps.FEATURES))
        for row, feature in enumerate(caps.FEATURES):
            self.caps_table.setItem(row, 0, _item(feature))
            self.caps_table.setItem(row, 1, _item("yes" if caps.supports(feature) else "no"))
            self.caps_table.setItem(row, 2, _item(caps.reason(feature)))

    def _refresh_enabled(self) -> None:
        connected = self.connection is not None and self.connection.state in (ConnectionState.CONNECTED,
                                                                                ConnectionState.DEGRADED)
        caps = self.info.capabilities if self.info else None
        running = self.acquisition is not None and self.acquisition.running
        sequence = self.runner is not None and self.runner.is_alive()

        def gate(button: QPushButton, ok: bool, feature: str | None = None) -> None:
            supported = caps is not None and (feature is None or caps.supports(feature))
            button.setEnabled(ok and supported)
            button.setToolTip(caps.reason(feature) if (caps is not None and feature and not caps.supports(feature))
                              else "")

        self.connect_btn.setEnabled(not connected)
        self.scan_btn.setEnabled(not connected)
        self.disconnect_btn.setEnabled(connected and not sequence)
        gate(self.run_btn, connected and not running and not sequence, "live_waveform")
        gate(self.stop_btn, connected and running, "live_waveform")
        gate(self.single_btn, connected and not running and not sequence, "single_trigger")
        gate(self.autoscale_btn, connected and not running and not sequence, "autoscale")
        gate(self.shot_btn, connected and not running and not sequence, "screenshot")
        gate(self.apply_channels_btn, connected and not sequence)
        gate(self.apply_timebase_btn, connected and not sequence, "trigger_config")
        gate(self.measure_btn, connected and not sequence)
        gate(self.settings_btn, connected and not running and not sequence)
        has_data = bool(self.last_frame)
        self.save_wf_btn.setEnabled(has_data)
        self.csv_btn.setEnabled(has_data)
        self.png_btn.setEnabled(has_data)
        self.new_session_btn.setEnabled(connected and not self.sessions.active)
        self.run_selected_btn.setEnabled(connected and self.sessions.active and not sequence)
        self.run_all_btn.setEnabled(connected and self.sessions.active and not sequence)
        self.pause_btn.setEnabled(sequence)
        self.stop_seq_btn.setEnabled(sequence)
        self.finish_btn.setEnabled(self.sessions.active and not sequence)

    # ================================================================ settings

    def _channel_settings(self, ch: str) -> ChannelSettings:
        w = self.ch_widgets[ch]
        return ChannelSettings(ch, w["enabled"].isChecked(), w["vdiv"].value(), w["offset"].value(),
                               w["coupling"].currentText(), float(w["probe"].currentData()))

    def apply_channels(self) -> None:
        def work() -> None:
            assert self.connection is not None
            for ch in CHANNELS[: self.info.channels if self.info else 4]:
                s = self._channel_settings(ch)
                self.connection.comms.call("configure_channel", s.channel, s.enabled, s.volts_per_div, s.offset,
                                           s.coupling, s.probe_atten, s.bw_limit)
                self.sessions.record_configuration(channel=s)
            self.sessions.log(EventLevel.INFO, EventCategory.CONFIG_CHANGE, "Channel settings applied")
            self._append_log("Channel settings applied")
            self.fit_view()
        self._guard("Channels", work)

    def apply_timebase_trigger(self) -> None:
        def work() -> None:
            assert self.connection is not None
            tb = TimebaseSettings(self.tdiv_spin.value() * 1e-6, self.hpos_spin.value() * 1e-6)
            tr = TriggerSettings(self.trig_source.currentText(), self.trig_level.value(),
                                 self.trig_slope.currentText(), self.trig_mode.currentText())  # type: ignore[arg-type]
            self.connection.comms.call("configure_timebase", tb.sec_per_div, tb.position)
            self.connection.comms.call("configure_trigger", tr.source, tr.level, tr.slope, tr.mode)
            self.trigger_line.setPos(tr.level)
            self.fit_view()
            self.sessions.record_configuration(timebase=tb, trigger=tr)
            self.sessions.log(EventLevel.INFO, EventCategory.CONFIG_CHANGE, "Timebase and trigger applied",
                              {"timebase": tb.to_dict(), "trigger": tr.to_dict()})
        self._guard("Timebase/trigger", work)

    def apply_simulator(self) -> None:
        driver = self.connection.comms.driver if self.connection else None
        if not isinstance(driver, SimulatedOscilloscopeDriver):
            return
        driver.set_signal("CH1", cp_state=self.sim_state.currentText(), pwm=self.sim_pwm.isChecked(),
                          duty_pct=self.sim_duty.value(), frequency_hz=self.sim_freq.value(),
                          noise_v=self.sim_noise.value())
        if self.sim_unplug.isChecked():
            driver.unplug()
        else:
            driver.replug()

    def _sync_from_simulator(self) -> None:
        driver = self.connection.comms.driver if self.connection else None
        if not isinstance(driver, SimulatedOscilloscopeDriver):
            return
        for ch, s in driver.channels.items():
            w = self.ch_widgets[ch]
            w["enabled"].setChecked(s.enabled)
            w["vdiv"].setValue(s.volts_per_div)
            w["offset"].setValue(s.offset)
        self.tdiv_spin.setValue(driver.timebase.sec_per_div * 1e6)
        self.trig_level.setValue(driver.trigger.level)
        self.trigger_line.setPos(driver.trigger.level)

    def _sync_from_instrument(self) -> None:
        """Show what the scope is really set to, instead of this window's defaults."""
        assert self.connection is not None
        panel = self.connection.comms.call("read_front_panel")
        if panel is None:
            return
        for ch, s in panel.channels.items():
            w = self.ch_widgets.get(ch)
            if w is None:
                continue
            w["enabled"].setChecked(s.enabled)
            w["vdiv"].setValue(s.volts_per_div)
            w["offset"].setValue(s.offset)
            w["coupling"].setCurrentText(s.coupling)
            index = next((i for i in range(w["probe"].count()) if abs(w["probe"].itemData(i) - s.probe_atten) < 1e-6), -1)
            if index < 0:
                w["probe"].addItem(f"{s.probe_atten:g}×", s.probe_atten)
                index = w["probe"].count() - 1
            w["probe"].setCurrentIndex(index)
        self.tdiv_spin.setValue(panel.sec_per_div * 1e6)
        self.hpos_spin.setValue(panel.position * 1e6)
        if panel.trigger_source:
            self.trig_source.setCurrentText(panel.trigger_source)
        self.trig_level.setValue(panel.trigger_level)
        self.trig_slope.setCurrentText(panel.trigger_slope)
        self.trig_mode.setCurrentText(panel.trigger_mode)
        self.trigger_line.setPos(panel.trigger_level)

    # ================================================================ acquisition

    def fit_view(self) -> None:
        """Turn automatic scaling back on. A mouse wheel or drag on the plot turns it off, which can leave
        the trace far outside the view (axes in MV / Ms) until it is reset."""
        self.plot.enableAutoRange()

    def _enabled_channels(self) -> list[str]:
        count = self.info.channels if self.info else 4
        return [ch for ch in CHANNELS[:count] if self.ch_widgets[ch]["enabled"].isChecked()]

    def run_live(self) -> None:
        def work() -> None:
            assert self.acquisition is not None
            channels = self._enabled_channels()
            if not channels:
                raise ValueError("Enable at least one channel")
            self.acquisition.start(channels)
            self.fit_view()
            self.sessions.log(EventLevel.INFO, EventCategory.ACQ_START, f"Live acquisition on {', '.join(channels)}")
        self._guard("Run", work)
        self._refresh_enabled()

    def stop_live(self) -> None:
        def work() -> None:
            if self.acquisition is not None:
                self.acquisition.stop()
                self.sessions.log(EventLevel.INFO, EventCategory.ACQ_STOP, "Live acquisition stopped")
        self._guard("Stop", work)
        self._refresh_enabled()

    def single(self) -> None:
        def work() -> None:
            assert self.acquisition is not None
            frame = self.acquisition.single(self._enabled_channels())
            self.fit_view()
            self._show_frame(frame.waveforms)
            self.sessions.log(EventLevel.INFO, EventCategory.CAPTURE, "Single capture")
        self._guard("Single", work)
        self._refresh_enabled()

    def autoscale(self) -> None:
        def work() -> None:
            assert self.connection is not None
            self.connection.comms.call("autoscale")
            self._sync_from_simulator()
            self._sync_from_instrument()
            self.fit_view()
            self.sessions.log(EventLevel.INFO, EventCategory.CONFIG_CHANGE, "Autoscale")
        self._guard("Autoscale", work)

    def _poll(self) -> None:
        if self.acquisition is None or not self.acquisition.running:
            return
        frame = self.acquisition.latest_frame()
        if frame is not None and not self.frozen:
            self._show_frame(frame.waveforms)

    def _show_frame(self, waveforms: dict[str, Waveform]) -> None:
        self.last_frame = dict(waveforms)
        for ch, curve in self.curves.items():
            wf = waveforms.get(ch)
            if wf is None:
                curve.clear()
            else:
                curve.setData(wf.times(), wf.samples)
        simulated = any(w.simulated for w in waveforms.values())
        self.sim_text.setVisible(simulated)
        if simulated:
            vb = self.plot.getViewBox().viewRange()
            self.sim_text.setPos(vb[0][0], vb[1][1])
        self.save_wf_btn.setEnabled(True)
        self.csv_btn.setEnabled(True)
        self.png_btn.setEnabled(True)

    # ================================================================ measurements

    def measure(self) -> None:
        def work() -> None:
            ch = self.meas_channel.currentText()
            wf = self.last_frame.get(ch)
            if wf is None:
                raise ValueError(f"No waveform for {ch} yet: press Single or Run first")
            software = software_measurements(wf)
            instrument: dict[str, Any] = {}
            caps = self.info.capabilities if self.info else None
            running = self.acquisition is not None and self.acquisition.running
            note_instrument = ""
            if caps is not None and caps.auto_measurements and not running and self.connection is not None:
                for m in software:
                    if m.name in caps.supported_measurements:
                        try:
                            instrument[m.name] = self.connection.comms.call("read_measurement", ch, m.name)
                        except UnsupportedFeature:
                            continue
            elif running:
                note_instrument = "stop the live view to read instrument values"
            self.meas_table.setRowCount(len(software))
            for row, m in enumerate(software):
                cmp = compare(m, instrument.get(m.name))
                self.meas_table.setItem(row, 0, _item(m.name))
                self.meas_table.setItem(row, 1, _item(_fmt(m.value, m.unit) if m.is_valid else "INVALID"))
                inst = cmp.instrument
                self.meas_table.setItem(row, 2, _item(_fmt(inst.value, inst.unit) if inst and inst.is_valid
                                                      else (inst.message if inst else note_instrument or "—")))
                self.meas_table.setItem(row, 3, _item(_fmt(cmp.delta, m.unit) if cmp.delta is not None else "—"))
                self.meas_table.setItem(row, 4, _item({True: "agrees", False: "DIFFERS", None: "—"}[cmp.agrees]))
                self.meas_table.setItem(row, 5, _item(("SIMULATED · " if wf.simulated else "") + m.message))
                if cmp.agrees is False:
                    self.sessions.log(EventLevel.WARNING, EventCategory.WARNING,
                                      f"{ch} {m.name}: instrument and software disagree by {cmp.delta:.4g} {m.unit}")
        self._guard("Measure", work)

    # ================================================================ files

    def _export_dir(self) -> Path:
        """Exports are offered in the open session's folder, else the last one, else the home folder."""
        if self.sessions.active:
            return self.sessions.session.folder  # type: ignore[union-attr]
        if self._last_session_folder is not None and self._last_session_folder.is_dir():
            return self._last_session_folder
        return Path.home()

    def _ask_save(self, title: str, name: str, filt: str) -> Path | None:
        path, _ = QFileDialog.getSaveFileName(self, title, str(self._export_dir() / name), filt)
        return Path(path) if path else None

    def save_waveforms(self, folder: Path | None = None) -> list[Path]:
        def work() -> list[Path]:
            target = folder or (Path(QFileDialog.getExistingDirectory(self, "Save waveforms to folder",
                                                                      str(self._export_dir()))) or None)
            if not target or str(target) == ".":
                return []
            saved = [save_waveform(w, target).path for w in self.last_frame.values()]
            self._append_log("Saved " + ", ".join(p.name for p in saved))
            return saved
        return self._guard("Save waveform", work) or []

    def load_waveform_overlay(self, path: Path | None = None) -> None:
        def work() -> None:
            chosen = path
            if chosen is None:
                p, _ = QFileDialog.getOpenFileName(self, "Load waveform", str(Path.home()), "Waveform (*.npz)")
                chosen = Path(p) if p else None
            if chosen is None:
                return
            self.overlay = load_waveform(chosen)
            self.overlay_curve.setData(self.overlay.times(), self.overlay.samples)
            self._append_log(f"Overlay: {chosen.name} ({self.overlay.channel}, {self.overlay.origin})")
        self._guard("Load waveform", work)

    def export_csv(self, path: Path | None = None) -> None:
        def work() -> None:
            target = path or self._ask_save("Export CSV", "waveforms.csv", "CSV (*.csv)")
            if target:
                export_csv(list(self.last_frame.values()), target)
        self._guard("Export CSV", work)

    def export_png(self, path: Path | None = None) -> None:
        def work() -> None:
            target = path or self._ask_save("Export PNG", "waveforms.png", "PNG (*.png)")
            if target:
                self.plot.grab().save(str(target), "PNG")
        self._guard("Export PNG", work)

    def instrument_screenshot(self, path: Path | None = None) -> None:
        def work() -> None:
            assert self.connection is not None
            data = self.connection.comms.call("screenshot")
            target = path or self._ask_save("Instrument screenshot", "screenshot.png", "Image (*.png *.bmp)")
            if target:
                target.write_bytes(data)
                if self.sessions.active:
                    shot = self.sessions.session.screenshots_dir / target.name  # type: ignore[union-attr]
                    shot.write_bytes(data)
        self._guard("Screenshot", work)

    def save_instrument_settings(self, path: Path | None = None) -> None:
        def work() -> None:
            assert self.connection is not None
            settings = self.connection.comms.call("get_settings")
            target = path or self._ask_save("Save instrument settings", "instrument_settings.json", "JSON (*.json)")
            if target:
                export_settings(settings, target)
        self._guard("Save settings", work)

    # ================================================================ sessions and tests

    def new_session(self) -> None:
        if self.store.rootline:
            try:
                rl_ui.require_data_root(parent=self)     # a session needs the Rootline data folder (D6)
            except DataRootNotSet:
                return                                   # cancelled: nothing written
            except DataRootUnavailable as exc:
                QMessageBox.warning(self, "Rootline data folder", str(exc))
                return

        def work() -> None:
            if self.info is None:
                raise ValueError("Connect an instrument first")
            if not self.operator:
                from PySide6.QtWidgets import QInputDialog
                name, ok = QInputDialog.getText(self, "Operator", "Operator name for the report:")
                if not ok or not name.strip():
                    raise ValueError("An operator name is required for the session record")
                self.operator = name.strip()
                self._save_override(("sessions", "operator"), self.operator)
            self.sessions.operator = self.operator
            session = self.sessions.start(self.info)
            self.results_table.setRowCount(0)
            self.session_label.setText(f"Session {session.session_id} ({session.origin.value})")
            self._append_log(f"Session {session.session_id} started")
        self._guard("New session", work)
        self._refresh_enabled()

    def selected_tests(self) -> list[str]:
        out = []
        for i in range(self.test_list.count()):
            item = self.test_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                out.append(item.data(Qt.ItemDataRole.UserRole))
        return out

    def _context(self) -> TestContext:
        state = self.expected_state.currentText()
        sequence = tuple(s.strip().upper() for s in self.expected_sequence.text().split(",") if s.strip())
        bad = [s for s in sequence if s not in CP_LEVELS]
        if bad:
            raise ValueError(f"Unknown state(s) in the expected sequence: {', '.join(bad)}")
        contactor = self.contactor_channel.currentText()
        return TestContext(self.limits, cp_channel=self.cp_channel.currentText(),
                           contactor_channel=None if contactor == "(none)" else contactor,
                           expected_state=None if state == "(not set)" else state,
                           duty_setpoint_pct=self.duty_setpoint.value() or None,
                           expected_current_a=self.expected_current.value() or None,
                           expected_sequence=sequence, interruption_expected=self.interruption_check.isChecked())

    def _setup(self, ctx: TestContext) -> InstrumentSetup | None:
        if not self.apply_setup_check.isChecked():
            return None
        return default_cp_setup(ctx.cp_channel, float(self.cp_probe.currentData()), ctx.contactor_channel)

    def run_tests(self, test_ids: list[str]) -> None:
        def work() -> None:
            if not test_ids:
                raise ValueError("Select at least one test")
            if self.connection is None:
                raise ValueError("Connect an instrument first")
            ctx = self._context()
            self.runner = TestRunner(self.connection.comms, self.sessions, create(test_ids), ctx, self._setup(ctx),
                                     acquisition=self.acquisition,
                                     on_result=lambda r: self.bridge.result.emit(r),
                                     on_progress=lambda m: self.bridge.progress.emit(m),
                                     on_finished=lambda rs: self.bridge.finished.emit(rs))
            self.runner.start()
            self.pause_btn.setText("Pause")
        self._guard("Run tests", work)
        self._refresh_enabled()

    def toggle_pause(self) -> None:
        if self.runner is None:
            return
        if self.runner.paused:
            self.runner.resume_sequence()
            self.pause_btn.setText("Pause")
        else:
            self.runner.pause_sequence()
            self.pause_btn.setText("Resume")

    def stop_sequence(self) -> None:
        if self.runner is not None:
            self.runner.stop_sequence()

    def _on_result(self, r: TestResult) -> None:
        row = self.results_table.rowCount()
        self.results_table.insertRow(row)
        values = (r.test_id, r.name, r.status.value, _fmt(r.measured, r.unit), r.expected,
                  "verified" if r.limit_verified else "UNVERIFIED LIMIT",
                  ("SIMULATED · " if r.simulated else "") + r.message)
        for col, v in enumerate(values):
            self.results_table.setItem(row, col, _item(v))

    def _on_sequence_finished(self, results: list[TestResult]) -> None:
        self.progress_label.setText(f"Sequence finished: {len(results)} result(s)")
        self._refresh_enabled()

    def finish_session(self, status: SessionStatus = SessionStatus.COMPLETED) -> dict[str, Path] | None:
        def work() -> dict[str, Path]:
            sid = self.sessions.session.session_id if self.sessions.session else ""
            self._last_session_folder = self.sessions.session.folder if self.sessions.session else None
            reports = self.sessions.finish(status)
            self.session_label.setText(f"Session {sid} finished; reports in {reports['pdf'].parent}")
            self._append_log(f"Reports: {reports['pdf']}")
            self.refresh_history()
            return reports
        result = self._guard("Finish session", work)
        self._refresh_enabled()
        return result

    # ================================================================ history

    def refresh_history(self) -> None:
        rows = self.store.summaries()
        self.history_table.setRowCount(len(rows))
        for r, s in enumerate(rows):
            for c, v in enumerate((s.session_id, s.start, s.instrument, s.tests, s.passed, s.failed, s.status, s.origin,
                                   "YES" if s.incomplete else "")):
                self.history_table.setItem(r, c, _item(v))

    def _selected_history(self) -> list[str]:
        return [self.history_table.item(i.row(), 0).text() for i in self.history_table.selectionModel().selectedRows()]

    def open_history_session(self) -> None:
        def work() -> None:
            ids = self._selected_history()
            if len(ids) != 1:
                raise ValueError("Select one session")
            with self.store.open_readonly(ids[0]) as reader:
                results, events = reader.results(), reader.events()
            rows = [(r["test_id"], r["name"], r["status"], f"{r['measured']} {r['unit']}", "", "") for r in results]
            rows += [(e["timestamp"], e["level"], e["category"], e["message"], "", "") for e in events]
            self.history_detail.setRowCount(len(rows))
            for i, row in enumerate(rows):
                for c, v in enumerate(row):
                    self.history_detail.setItem(i, c, _item(v))
        self._guard("Open session", work)

    def export_history_reports(self) -> None:
        def work() -> None:
            for sid in self._selected_history():
                reports = generate_reports(self.store, sid)
                self._append_log(f"{sid}: {reports['pdf']}")
        self._guard("Export reports", work)

    def compare_history(self) -> None:
        def work() -> None:
            ids = self._selected_history()
            if len(ids) != 2:
                raise ValueError("Select exactly two sessions (Ctrl+click)")
            rows = compare_sessions(self.store, ids[1], ids[0])
            self.history_detail.setRowCount(len(rows))
            for i, r in enumerate(rows):
                for c, v in enumerate((r.test_id, r.name, f"{r.a_status} → {r.b_status}", _fmt(r.a_value, r.unit),
                                       _fmt(r.b_value, r.unit), _fmt(r.delta, r.unit) if r.delta is not None else "—")):
                    self.history_detail.setItem(i, c, _item(v))
        self._guard("Compare", work)

    # ================================================================ shutdown

    def shutdown(self) -> None:
        """Stop workers, close the session (as STOPPED) and the instrument. Safe to call twice."""
        self._timer.stop()
        if self.runner is not None and self.runner.is_alive():
            self.runner.stop_sequence()
            self.runner.join(10)
        if self.sessions.active:
            try:
                self.sessions.finish(SessionStatus.STOPPED)
            except Exception:  # noqa: BLE001 - at exit; logged with traceback
                LOGGER.exception("Closing the session at exit failed")
        if self.acquisition is not None:
            self.acquisition.stop()
        if self.connection is not None:
            self.connection.disconnect()

    def emergency_stop(self) -> None:
        """Logoff, shutdown or the console closed (another thread, ~5 s): close the open session as
        ABORTED without reports (they can be made later from Sessions). No Qt calls here."""
        session = self.sessions.session
        if session is not None and session.is_open:
            session.close(SessionStatus.ABORTED)

    def closeEvent(self, event: Any) -> None:  # noqa: N802 - Qt API
        self.shutdown()
        super().closeEvent(event)


__all__ = ["OscilloscopeWindow"]
