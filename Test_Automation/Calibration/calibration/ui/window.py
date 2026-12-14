"""The Calibration window: connections, settings, live table, progress, log and history."""
from __future__ import annotations

import datetime as _dt
import json
import logging
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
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

from ble_ate.ble_controller import BleController
from ble_ate.command_function import registry as registry_module
from ble_ate.command_function import settings as link_settings_module
from ble_ate.command_function.bridge import QtScheduler, ServiceBridge
from ble_ate.command_function.service import CommandService, LogEntry, Outcome
from ble_ate.models import ConnectionState, DeviceInfo
from ble_ate.ui.theme import TOKENS, mono_font
from ble_ate.ui.widgets import Banner, Card, ToneLabel, make_button, muted_label

from rootline_common import config as rl_config
from rootline_common import migrate, timeutil
from rootline_common import platform as rl_platform
from rootline_common import ui as rl_ui
from rootline_common.errors import ConfigError, DataRootNotSet, DataRootUnavailable
from rootline_common.session import Session as RootlineSession

from .. import mapping, session as session_module
from .. import paths as cal_paths
from ..engine import ACCURACY_PRESETS, Engine, RunState, Settings, Status, from_default_pct
from ..paths import CODE, METER_DIR
from ..reference import SIMULATOR_PORT, ReferenceMeter
from ..simulation import FAULTS, SimulatedCharger, meter_values

logger = logging.getLogger("calibration")

TITLE = "Calibration"
RUN_TITLE, CHECK_TITLE, RESTORE_TITLE = "Calibration", "Accuracy check", "Restore original gains"
DEFAULTS_TITLE = "Factory default gains"
JOB_TITLES = (RUN_TITLE, CHECK_TITLE, RESTORE_TITLE, DEFAULTS_TITLE)
COLUMNS = ("Parameter", "Reference meter", "Charger", "Difference", "Error %", "Target", "Writes", "Original gain",
           "New gain", "Status")
_ORIGINAL_COL, _NEW_COL = COLUMNS.index("Original gain"), COLUMNS.index("New gain")
STATUS_TONES = {Status.PASS: "success", Status.FAIL: "danger", Status.ERROR: "danger", Status.CALIBRATING: "info",
                Status.MEASURING: "info", Status.NOT_VALID: "warning", Status.PENDING: "muted",
                Status.NOT_APPLICABLE: "muted", Status.SKIPPED: "muted"}
LINK_TONES = {ConnectionState.CONNECTED: "success", ConnectionState.CONNECTING: "info",
              ConnectionState.RECONNECTING: "warning", ConnectionState.DISCONNECTING: "info",
              ConnectionState.DISCONNECTED: "neutral"}
_REFRESH_MS = 300
SCAN_S = 8.0


def _load_prefs() -> dict[str, Any]:
    """config.json tools.CAL (an old calibration_settings.json is moved there once)."""
    try:
        return migrate.migrate_settings(CODE, cal_paths.OLD_SETTINGS_FILE)
    except (OSError, ConfigError) as exc:
        logger.warning("Settings not loaded, defaults used: %s", exc)
        return {}


def _save_prefs(data: dict[str, Any]) -> None:
    """Preferences only: a failure is logged and never blocks a run."""
    try:
        rl_config.save_tool_settings(CODE, data)
    except (OSError, ConfigError) as exc:
        logger.warning("Settings not saved: %s", exc)


def meter_tool_prefs() -> dict[str, Any]:
    """The Energy Meter tool's saved settings (last port and model, settings per model), read only:
    config.json tools.EMETER, or its old settings file while the Energy Meter hasn't moved it yet."""
    try:
        data = rl_config.tool_settings("EMETER")
        if data:
            return data
    except ConfigError as exc:
        logger.warning("Energy Meter settings not read: %s", exc)
        return {}
    try:
        data = json.loads((METER_DIR / "energy_meter_settings.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        logger.warning("Old Energy Meter settings not read: %s", exc)
        return {}


class SimBridge(QObject):
    """The simulated charger behind a CommandService, with ServiceBridge's signals."""
    logged = Signal(object)
    finished = Signal(object)
    state_changed = Signal(str)
    link_changed = Signal(bool)

    def __init__(self, registry: Any, cmap: mapping.ChargerMap, link: Any, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.charger = SimulatedCharger(cmap)
        self._scheduler = QtScheduler(self)
        self.service = CommandService(registry, self._write, self._scheduler, link, on_log=self.logged.emit,
                                      on_finished=self.finished.emit, on_state=self.state_changed.emit)
        self.charger.on_disconnect = lambda: self.set_connected(False)

    def _write(self, frame: bytes) -> None:
        reply = self.charger.respond(frame)
        if reply is not None:
            self._scheduler.call_later(0.02, lambda: self.service.on_rx(reply))

    def set_connected(self, connected: bool) -> None:
        if connected != self.service.connected:
            self.service.on_link(connected)
            self.link_changed.emit(connected)


class CalibrationWindow(QMainWindow):
    def __init__(self, controller: BleController | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{TITLE} · Rootline Test Automation")
        self.resize(1560, 940)
        self.prefs = _load_prefs()
        self.registry = registry_module.load()
        self.cmap = mapping.load(registry=self.registry)
        self.link_settings, warnings = link_settings_module.load()
        self.controller = controller or BleController()
        self._own_controller = controller is None
        self.hw_bridge = ServiceBridge(self.controller, self.registry, self.link_settings, lambda: "", self)
        self.sim_bridge = SimBridge(self.registry, self.cmap, self.link_settings, self)
        for bridge in (self.hw_bridge, self.sim_bridge):
            bridge.finished.connect(self._on_finished)
            bridge.logged.connect(self._on_frame)
        self.meter = ReferenceMeter()
        self.store = session_module.SessionStore()
        self.engine: Engine | None = None
        self.session_id = ""
        self.rsession: RootlineSession | None = None   # the job's Rootline session (start .. finished)
        self._last_folder: Path | None = None
        self._save_failure = ""                        # LOGGING FAILED while set
        self._log_seen = 0
        self._devices: dict[str, DeviceInfo] = {}
        self._device: DeviceInfo | None = None
        self._ble_state = ConnectionState.DISCONNECTED
        self._scanning = False

        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(10)
        root.addLayout(self._build_header())
        self.banner = Banner()
        root.addWidget(self.banner)
        if warnings:
            self.banner.show_message(" ".join(warnings), "warning")
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(self._build_left())
        split.addWidget(self._build_right())
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setSizes([540, 1020])
        root.addWidget(split, 1)
        self.setCentralWidget(central)

        c = self.controller
        c.device_discovered.connect(self._on_device)
        c.scan_state_changed.connect(self._on_scan_state)
        c.connection_state_changed.connect(self._on_ble_state)
        c.connection_error.connect(lambda m: self._log_line("ERROR", f"BLE: {m}"))
        c.scan_error.connect(lambda m: self._log_line("ERROR", f"BLE scan: {m}"))
        self._ticker = QTimer(self)
        self._ticker.setInterval(_REFRESH_MS)
        self._ticker.timeout.connect(self._refresh)
        self._ticker.start()
        self._apply_mode()
        self._load_history()
        self._refresh()

    # ---- properties -------------------------------------------------------------------

    @property
    def simulation(self) -> bool:
        return self._sim.isChecked()

    @property
    def bridge(self) -> ServiceBridge | SimBridge:
        return self.sim_bridge if self.simulation else self.hw_bridge

    @property
    def service(self) -> CommandService:
        return self.bridge.service

    @property
    def busy(self) -> bool:
        return self.service.state != "idle"

    # ---- layout --------------------------------------------------------------------------

    def _build_header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        title = QLabel(TITLE)
        title.setObjectName("EmptyTitle")
        sub = muted_label("Calibrate the charger's voltage, current and active power against a reference energy meter.")
        self._mode_chip = ToneLabel("Chip", "HARDWARE", "accent")
        self._run_chip = ToneLabel("Chip", "IDLE", "neutral")
        row.addWidget(title)
        row.addWidget(sub, 1)
        row.addWidget(self._mode_chip)
        row.addWidget(self._run_chip)
        return row

    def _build_left(self) -> QScrollArea:
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setMinimumWidth(530)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 12, 0)
        lay.setSpacing(10)
        lay.addWidget(self._mode_card())
        lay.addWidget(self._charger_card())
        lay.addWidget(self._meter_card())
        lay.addWidget(self._settings_card())
        lay.addWidget(self._actions_card())
        lay.addStretch(1)
        for combo in body.findChildren(QComboBox):          # long model / port names must not widen the column
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(10)
        area.setWidget(body)
        return area

    def _mode_card(self) -> Card:
        card = Card("Mode", "Simulation uses a simulated charger and meter: nothing reaches real hardware, and "
                            "reports are marked SIMULATED.")
        self._sim = QCheckBox("Simulation mode (no hardware)")
        self._sim.setChecked(bool(self.prefs.get("simulation", False)))
        self._sim.toggled.connect(lambda _c: self._apply_mode())
        row = QHBoxLayout()
        self._sim_phase = QComboBox()
        self._sim_phase.addItems(["Three-phase charger", "Single-phase charger"])
        self._sim_fault = QComboBox()
        for fault in FAULTS:
            self._sim_fault.addItem(fault or "no fault", fault)
        self._sim_fault.setToolTip("Simulated fault, to see how each one is handled")
        row.addWidget(self._sim_phase)
        row.addWidget(self._sim_fault)
        card.body.addWidget(self._sim)
        self._sim_row = QWidget()
        self._sim_row.setLayout(row)
        card.body.addWidget(self._sim_row)
        return card

    def _charger_card(self) -> Card:
        card = Card("Charger (BLE)", "Close the Bluetooth ATE first: a charger accepts one BLE connection.")
        self._scan_btn = make_button("Scan", tooltip=f"Look for BLE devices for {SCAN_S:.0f} s")
        self._scan_btn.clicked.connect(self._scan)
        self._device_box = QComboBox()
        self._device_box.setMinimumWidth(200)
        row = QHBoxLayout()
        row.addWidget(self._device_box, 1)
        row.addWidget(self._scan_btn)
        self._ble_connect = make_button("Connect", "primary")
        self._ble_connect.clicked.connect(self._connect_charger)
        self._ble_disconnect = make_button("Disconnect")
        self._ble_disconnect.clicked.connect(self._disconnect_charger)
        self._ble_chip = ToneLabel("Chip", "DISCONNECTED", "neutral")
        buttons = QHBoxLayout()
        buttons.addWidget(self._ble_connect)
        buttons.addWidget(self._ble_disconnect)
        buttons.addStretch(1)
        buttons.addWidget(self._ble_chip)
        card.body.addLayout(row)
        card.body.addLayout(buttons)
        return card

    def _meter_card(self) -> Card:
        card = Card("Energy meter (RS485)", "Modbus RTU with the Energy Meter tool's register maps. Unverified maps "
                                            "need 'Allow unverified map' and a check against the meter's display.")
        form = QFormLayout()
        self._unverified = QCheckBox("Allow unverified map")
        self._unverified.setToolTip("Connect a meter whose register map is not verified against the manufacturer's "
                                    "document (hardware check): compare its readings with the meter's display first")
        self._unverified.setChecked(bool(self.prefs.get("allow_unverified", False)))
        self._unverified.toggled.connect(lambda _c: self._fill_models())
        self._model_box = QComboBox()
        self._model_box.currentIndexChanged.connect(lambda _i: self._model_defaults())
        self._port_box = QComboBox()
        refresh = make_button("Refresh", tooltip="Look for COM ports again")
        refresh.clicked.connect(self._fill_ports)
        ports = QHBoxLayout()
        ports.addWidget(self._port_box, 1)
        ports.addWidget(refresh)
        self._baud = QComboBox()
        self._baud.addItems(["2400", "4800", "9600", "19200", "38400", "57600", "115200"])
        self._parity = QComboBox()
        for label, value in (("None", "N"), ("Even", "E"), ("Odd", "O")):
            self._parity.addItem(label, value)
        self._stopbits = QComboBox()
        self._stopbits.addItems(["1", "2"])
        self._slave = QSpinBox()
        self._slave.setRange(1, 247)
        self._polling = QSpinBox()
        self._polling.setRange(200, 10000)
        self._polling.setSingleStep(100)
        self._polling.setSuffix(" ms")
        form.addRow("Model", self._model_box)
        form.addRow("COM port", ports)
        form.addRow("Baud rate", self._baud)
        form.addRow("Parity", self._parity)
        form.addRow("Stop bits", self._stopbits)
        form.addRow("Slave ID", self._slave)
        form.addRow("Polling", self._polling)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        card.body.addWidget(self._unverified)
        card.body.addLayout(form)
        self._meter_connect = make_button("Connect", "primary")
        self._meter_connect.clicked.connect(self._connect_meter)
        self._meter_disconnect = make_button("Disconnect")
        self._meter_disconnect.clicked.connect(self._disconnect_meter)
        self._meter_chip = ToneLabel("Chip", "DISCONNECTED", "neutral")
        row = QHBoxLayout()
        row.addWidget(self._meter_connect)
        row.addWidget(self._meter_disconnect)
        row.addStretch(1)
        row.addWidget(self._meter_chip)
        card.body.addLayout(row)
        self._fill_models()
        self._fill_ports()
        return card

    def _settings_card(self) -> Card:
        card = Card("Calibration settings", "")
        p = self.prefs.get("settings", {})
        d = Settings()
        form = QFormLayout()
        self._phases = QComboBox()
        self._phases.setToolTip("Auto reads the charger's NUMBER_OF_PHASE (0x56)")
        for label, value in (("Auto (from charger)", "auto"), ("Single phase", "single"), ("Three phase", "three")):
            self._phases.addItem(label, value)
        self._phases.setCurrentIndex(max(0, self._phases.findData(p.get("phases", "auto"))))
        self._accuracy = QComboBox()
        for value in ACCURACY_PRESETS:
            self._accuracy.addItem(f"±{value:g} %", value)
        self._accuracy.addItem("Custom", None)
        self._custom = QDoubleSpinBox()
        self._custom.setRange(0.01, 20)
        self._custom.setDecimals(2)
        self._custom.setSuffix(" %")
        self._custom.setValue(float(p.get("custom_accuracy", 1.0)))
        accuracy = float(p.get("accuracy_pct", d.accuracy_pct))
        index = self._accuracy.findData(accuracy) if accuracy in ACCURACY_PRESETS else self._accuracy.count() - 1
        self._accuracy.setCurrentIndex(index)
        if accuracy not in ACCURACY_PRESETS:
            self._custom.setValue(accuracy)
        self._accuracy.currentIndexChanged.connect(lambda _i: self._custom.setEnabled(self._accuracy.currentData() is None))
        self._custom.setEnabled(self._accuracy.currentData() is None)
        acc_row = QHBoxLayout()
        acc_row.addWidget(self._accuracy, 1)
        acc_row.addWidget(self._custom)
        kinds = QHBoxLayout()
        self._kinds = {}
        for kind in self.cmap.kinds:
            box = QCheckBox(kind.title)
            box.setChecked(kind.kind in p.get("kinds", [k.kind for k in self.cmap.kinds]))
            self._kinds[kind.kind] = box
            kinds.addWidget(box)
        form.addRow("Phases", self._phases)
        form.addRow("Accuracy type", acc_row)
        form.addRow("Calibrate", kinds)

        def spin(value: float, low: float, high: float, step: float, suffix: str, decimals: int = 0):
            box = QDoubleSpinBox() if decimals else QSpinBox()
            if decimals:
                box.setDecimals(decimals)
            box.setRange(low, high)
            box.setSingleStep(step)
            box.setSuffix(suffix)
            box.setValue(value)
            return box
        self._max_rounds = spin(p.get("max_rounds", d.max_rounds), 1, 100, 1, " rounds")
        self._max_param = spin(p.get("max_param_iterations", d.max_param_iterations), 1, 50, 1, " writes")
        self._samples = spin(p.get("samples", d.samples), 1, 50, 1, " samples")
        self._interval = spin(p.get("sample_interval_s", d.sample_interval_s), 0.1, 60, 0.5, " s", 1)
        self._settle = spin(p.get("settle_s", d.settle_s), 0, 600, 1, " s", 1)
        self._stability = spin(p.get("stability_pct", d.stability_pct), 0.01, 50, 0.1, " %", 2)
        self._max_step = spin(p.get("max_step_pct", d.max_step_pct), 0.1, 50, 1, " %", 1)
        self._max_total = spin(p.get("max_total_pct", d.max_total_pct), 0.1, 90, 1, " %", 1)
        self._max_default = spin(p.get("max_default_pct", d.max_default_pct), 0.1, 90, 1, " %", 1)
        self._max_default.setToolTip("No gain is ever written further than this from the charger's factory default")
        self._max_default.setMaximumWidth(150)
        mins = dict(p.get("min_reference", {}))
        self._min_ref = {k.kind: spin(mins.get(k.kind, k.min_reference), 0.01, 10000, 1, f" {k.unit}", 2)
                         for k in self.cmap.kinds}
        for box in (self._max_rounds, self._max_param, self._samples, self._interval, self._settle, self._stability,
                    self._max_step, self._max_total, *self._min_ref.values(), self._custom):
            box.setMaximumWidth(150)
        form.addRow("Max iterations", self._max_rounds)
        form.addRow("Max per parameter", self._max_param)
        form.addRow("Averaging", self._samples)
        form.addRow("Sample interval", self._interval)
        form.addRow("Settle after write", self._settle)
        form.addRow("Stability", self._stability)
        form.addRow("Max step per write", self._max_step)
        form.addRow("Max total change", self._max_total)
        form.addRow("Max from default", self._max_default)
        self._stability.setToolTip("Largest allowed spread of the averaged samples, % of their mean")
        self._max_step.setToolTip("Largest gain change in one write")
        self._max_total.setToolTip("Largest gain change from the original gain read at the start")
        for kind in self.cmap.kinds:
            form.addRow(f"Min. {kind.title.lower()}", self._min_ref[kind.kind])
            self._min_ref[kind.kind].setToolTip(f"Below this reference {kind.title.lower()} the error % is not "
                                                f"meaningful: the parameter is NOT VALID instead of calibrated")
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        card.body.addLayout(form)
        self._setting_widgets = [self._phases, self._accuracy, self._custom, *self._kinds.values(), self._max_rounds,
                                 self._max_param, self._samples, self._interval, self._settle, self._stability,
                                 self._max_step, self._max_total, self._max_default, *self._min_ref.values()]
        return card

    def _actions_card(self) -> Card:
        card = Card("Run", "")
        self._start = make_button("Start calibration", "primary",
                                  "Read the original gains, then measure, correct and verify until every parameter "
                                  "is within the accuracy")
        self._start.clicked.connect(lambda: self._start_run(verify_only=False))
        self._check = make_button("Check only", tooltip="Measure and compare; no gain is written")
        self._check.clicked.connect(lambda: self._start_run(verify_only=True))
        self._pause = make_button("Pause", tooltip="Pause between requests (never inside a write and its read-back)")
        self._pause.clicked.connect(self._toggle_pause)
        self._stop = make_button("Stop", "danger", "Stop after the frame in flight; no further gain is written")
        self._stop.clicked.connect(self._stop_run)
        self._restore = make_button("Restore originals",
                                    tooltip="Write back the gains read at the start of the selected session")
        self._restore.clicked.connect(self._restore_originals)
        self._defaults = make_button("Factory defaults",
                                     tooltip="Write the charger's factory default gains (each read back); the current "
                                             "gains are saved in the session first")
        self._defaults.clicked.connect(self._factory_defaults)
        self._reset = make_button("Reset", tooltip="Clear the table for a new session")
        self._reset.clicked.connect(self._reset_view)
        grid = QGridLayout()
        for i, button in enumerate((self._start, self._check, self._pause, self._stop, self._restore, self._defaults,
                                    self._reset)):
            grid.addWidget(button, i // 2, i % 2)
        card.body.addLayout(grid)
        self._why = muted_label()
        self._why.setWordWrap(True)
        card.body.addWidget(self._why)
        return card

    def _build_right(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 0, 0, 0)
        lay.setSpacing(10)
        top_w = QWidget()
        top = QHBoxLayout(top_w)
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(self._dashboard_card(), 1)
        top.addWidget(self._progress_card(), 1)
        table_card = Card("Live calibration", "Reference = energy meter; error = |charger − reference| / |reference| × "
                                              "100. Every applicable parameter must pass for an overall PASS.")
        self._table = QTableWidget(len(self.cmap.parameters), len(COLUMNS))
        self._table.setHorizontalHeaderLabels(list(COLUMNS))
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._table.verticalHeader().setDefaultSectionSize(26)
        # small minimum so the Log / History tabs below always fit on screen; it scrolls when squeezed
        self._table.setMinimumHeight(26 * 4 + 12)
        self._table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        for row, p in enumerate(self.cmap.parameters):
            for col in range(len(COLUMNS)):
                item = QTableWidgetItem(p.label if col == 0 else "—")
                if col:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self._table.setItem(row, col, item)
        table_card.body.addWidget(self._table)
        tabs = QTabWidget()
        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setFont(mono_font(11))
        self._log.setMaximumBlockCount(5000)
        self._frames = QCheckBox("Show BLE frames")
        log_tab = QWidget()
        log_lay = QVBoxLayout(log_tab)
        log_lay.setContentsMargins(0, 6, 0, 0)
        log_lay.addWidget(self._frames, 0, Qt.AlignmentFlag.AlignRight)
        log_lay.addWidget(self._log, 1)
        tabs.addTab(log_tab, "Log")
        tabs.addTab(self._history_tab(), "History")
        tabs.setMinimumHeight(170)
        self._log.setMinimumHeight(90)
        # one vertical splitter for the whole column: drag the handles to give the log more room
        split = QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(top_w)
        split.addWidget(table_card)
        split.addWidget(tabs)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 3)
        split.setStretchFactor(2, 2)
        split.setSizes([320, 380, 260])
        lay.addWidget(split, 1)
        self._right_split = split
        return w

    def _dashboard_card(self) -> Card:
        card = Card("Connections", "")
        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        self._dash: dict[str, tuple[QLabel, ToneLabel]] = {}
        for row, (key, name) in enumerate((("ble", "BLE"), ("rs485", "RS485"), ("charger", "Charger"),
                                           ("config", "Configuration"), ("meter", "Energy meter"),
                                           ("port", "Serial port"), ("modbus", "Modbus"))):
            info, chip = muted_label("—"), ToneLabel("Chip", "—", "neutral")
            info.setWordWrap(True)
            grid.addWidget(QLabel(name), row, 0)
            grid.addWidget(info, row, 1)
            grid.addWidget(chip, row, 2)
            self._dash[key] = (info, chip)
        grid.setColumnStretch(1, 1)
        card.body.addLayout(grid)
        return card

    def _progress_card(self) -> Card:
        card = Card("Progress", "")
        self._progress = QProgressBar()
        self._progress.setTextVisible(True)
        self._progress.setFormat("%p %")
        card.body.addWidget(self._progress)
        grid = QGridLayout()
        self._facts: dict[str, QLabel] = {}
        for i, (key, name) in enumerate((("round", "Round"), ("stage", "Stage"), ("current", "Now"),
                                         ("done", "Passed"), ("pending", "Pending"), ("worst", "Largest error"),
                                         ("target", "Target"), ("elapsed", "Elapsed"))):
            value = QLabel("—")
            value.setWordWrap(True)
            grid.addWidget(muted_label(name), i // 2, (i % 2) * 2)
            grid.addWidget(value, i // 2, (i % 2) * 2 + 1)
            self._facts[key] = value
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        card.body.addLayout(grid)
        self._message = QLabel("")
        self._message.setObjectName("SaveStatus")
        self._message.setWordWrap(True)
        self._message.setProperty("tone", "info")
        self._message.setVisible(False)
        self._message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card.body.addWidget(self._message)
        return card

    def _history_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 6, 0, 0)
        self._history = QTableWidget(0, 7)
        self._history.setHorizontalHeaderLabels(["Started", "Mode", "Type", "Result", "Accuracy", "Charger", "Message"])
        self._history.verticalHeader().setVisible(False)
        self._history.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._history.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._history.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._history.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self._history, 1)
        row = QHBoxLayout()
        refresh = make_button("Refresh")
        refresh.clicked.connect(self._load_history)
        export = make_button("Export CSV + PDF", tooltip="Write the selected session's report again, into its folder")
        export.clicked.connect(self._export_selected)
        folder = make_button("Open session folder", tooltip="The selected session's folder, else the last one")
        folder.clicked.connect(self._open_session_folder)
        row.addWidget(refresh)
        row.addWidget(export)
        row.addWidget(folder)
        row.addStretch(1)
        lay.addLayout(row)
        self._history_docs: list[dict[str, Any]] = []
        return w

    # ---- mode ------------------------------------------------------------------------------

    def _apply_mode(self) -> None:
        sim = self.simulation
        self._mode_chip.set_tone("SIMULATION" if sim else "HARDWARE", "warning" if sim else "accent")
        self._sim_row.setVisible(sim)
        self.prefs["simulation"] = sim
        _save_prefs(self.prefs)
        self._fill_ports()
        self._refresh()

    # ---- charger (BLE) -----------------------------------------------------------------------

    def _scan(self) -> None:
        self._devices.clear()
        self._device_box.clear()
        self.controller.start_scan(SCAN_S)

    @Slot(object)
    def _on_device(self, device: DeviceInfo) -> None:
        if device.address in self._devices:
            self._devices[device.address] = device
            return
        self._devices[device.address] = device
        self._device_box.addItem(f"{device.display_name}  ({device.address})", device.address)

    @Slot(bool)
    def _on_scan_state(self, scanning: bool) -> None:
        self._scanning = scanning
        self._refresh()

    @Slot(object, str)
    def _on_ble_state(self, state: ConnectionState, address: str) -> None:
        self._ble_state = state
        self._log_line("INFO", f"BLE {state.value.lower()}{f' ({address})' if address else ''}.")
        self._refresh()

    def _connect_charger(self) -> None:
        if self.simulation:
            self.sim_bridge.charger = SimulatedCharger(self.cmap, single_phase=self._sim_phase.currentIndex() == 1,
                                                       fault=self._sim_fault.currentData() or "")
            self.sim_bridge.charger.on_disconnect = lambda: self.sim_bridge.set_connected(False)
            self.sim_bridge.set_connected(True)
            self._log_line("INFO", "Simulated charger connected.")
            self._refresh()
            return
        address = self._device_box.currentData()
        if not address:
            self.banner.show_message("Scan and choose the charger first.", "warning")
            return
        self._device = self._devices.get(address)
        self.controller.connect_device(address)

    def _disconnect_charger(self) -> None:
        if self.busy and not self._confirm("Disconnect the charger while a run is active? The run stops; no "
                                           "further gain is written."):
            return
        if self.busy:
            self.service.cancel()
        if self.simulation:
            self.sim_bridge.set_connected(False)
            self._refresh()
        else:
            self.controller.disconnect_device()

    # ---- energy meter ----------------------------------------------------------------------------

    def _fill_models(self) -> None:
        want = (self._model_box.currentData() or self.prefs.get("meter_key", "")
                or meter_tool_prefs().get("last_model", ""))
        self._model_box.blockSignals(True)
        self._model_box.clear()
        for cfg in self.meter.models(self._unverified.isChecked()):
            label = f"{cfg.manufacturer} {cfg.model}" + ("" if cfg.verified else "  (unverified map)")
            self._model_box.addItem(label, cfg.key)
        index = self._model_box.findData(want)
        self._model_box.setCurrentIndex(max(0, index))
        self._model_box.blockSignals(False)
        self._model_defaults(use_saved=True)

    def _model_defaults(self, use_saved: bool = False) -> None:
        cfg = self.meter.config(self._model_box.currentData() or "")
        if cfg is None:
            return
        comm = cfg.communication
        saved = {}
        if use_saved:       # this tool's last settings, else the ones the Energy Meter tool last used
            saved = (self.prefs.get("meter_comm", {}).get(cfg.key)
                     or meter_tool_prefs().get("comm", {}).get(cfg.key) or {})
        self._baud.setCurrentText(str(saved.get("baudrate", comm.baudrate)))
        self._parity.setCurrentIndex(max(0, self._parity.findData(saved.get("parity", comm.parity))))
        self._stopbits.setCurrentText(str(saved.get("stopbits", comm.stopbits)))
        self._slave.setValue(int(saved.get("slave_id", comm.slave_id)))
        self._polling.setValue(int(saved.get("polling_interval_ms", comm.polling_interval_ms)))

    def _fill_ports(self) -> None:
        current = self._port_box.currentData() or self.prefs.get("meter_port", "")
        tool_port = meter_tool_prefs().get("last_port", "")
        self._port_box.clear()
        if self.simulation:
            self._port_box.addItem("SIM (simulated meter)", SIMULATOR_PORT)
            return
        for device, description in self.meter.ports():
            if device == SIMULATOR_PORT:
                continue
            mark = "  (Energy Meter tool's port)" if device == tool_port else ""
            self._port_box.addItem(f"{device} — {description}{mark}", device)
        index = self._port_box.findData(current)
        if index < 0:
            index = self._port_box.findData(tool_port)
        if index >= 0:
            self._port_box.setCurrentIndex(index)
        if self._port_box.count() == 0 and self.meter.serial_error():
            self.banner.show_message(self.meter.serial_error(), "danger")

    def _comm(self) -> dict[str, Any]:
        cfg = self.meter.config(self._model_box.currentData() or "")
        timeout = cfg.communication.timeout if cfg else 1.0
        return {"baudrate": self._baud.currentText(), "slave_id": self._slave.value(), "databits": 8,
                "parity": self._parity.currentData(), "stopbits": self._stopbits.currentText(), "timeout": timeout,
                "polling_interval_ms": self._polling.value()}

    def _connect_meter(self) -> None:
        key, port = self._model_box.currentData(), self._port_box.currentData()
        if not key or not port:
            self.banner.show_message("Choose the meter model and COM port.", "warning")
            return
        sim_values = None
        if self.simulation:
            sim_values = meter_values(self.sim_bridge.charger.single_phase if self.sim_bridge.service.connected
                                      else self._sim_phase.currentIndex() == 1,
                                      no_load=(self._sim_fault.currentData() == "no_load"))
        error = self.meter.connect(key, port, self._comm(), self._unverified.isChecked(), sim_values)
        if error:
            self.banner.show_message(f"Energy meter: {error}", "danger")
            self._log_line("ERROR", f"Energy meter: {error}")
            return
        self.prefs.update(meter_key=key, meter_port=port if port != SIMULATOR_PORT else self.prefs.get("meter_port", ""),
                          allow_unverified=self._unverified.isChecked())
        self.prefs.setdefault("meter_comm", {})[key] = {k: v for k, v in self._comm().items() if k != "timeout"}
        _save_prefs(self.prefs)
        status = self.meter.status()
        self._log_line("INFO", f"Energy meter {status['model']} connected on {port} ({status['comm']})"
                               f"{'' if status['verified'] else ' — UNVERIFIED register map'}.")
        self._refresh()

    def _disconnect_meter(self) -> None:
        if self.busy and not self._confirm("Disconnect the energy meter while a run is active? The run stops at its "
                                           "next measurement; no further gain is written."):
            return
        self.meter.disconnect()
        self._log_line("INFO", "Energy meter disconnected.")
        self._refresh()

    # ---- runs -------------------------------------------------------------------------------------

    def settings(self) -> Settings:
        accuracy = self._accuracy.currentData()
        return Settings(
            accuracy_pct=float(accuracy if accuracy is not None else self._custom.value()),
            kinds=tuple(k for k, box in self._kinds.items() if box.isChecked()), phases=self._phases.currentData(),
            max_rounds=int(self._max_rounds.value()), max_param_iterations=int(self._max_param.value()),
            samples=int(self._samples.value()), sample_interval_s=float(self._interval.value()),
            settle_s=float(self._settle.value()), stability_pct=float(self._stability.value()),
            max_step_pct=float(self._max_step.value()), max_total_pct=float(self._max_total.value()),
            max_default_pct=float(self._max_default.value()),
            min_reference=tuple((k, float(box.value())) for k, box in self._min_ref.items()))

    def start_blocker(self) -> str:
        if self.busy:
            return f"Busy: {self.service.title}."
        if not self.service.connected:
            return "Connect the charger (BLE) first."
        status = self.meter.status()
        if not status["connected"]:
            return "Connect the energy meter (RS485) first."
        if status["status"] != "connected":
            return f"The energy meter is not answering ({status['status']}): {status['message']}"
        if self.simulation != bool(status["simulated"]):
            return "Simulation mode needs the simulated meter, hardware mode a real one: reconnect the meter."
        if problems := self.settings().problems():
            return " ".join(problems)
        return ""

    def _start_run(self, verify_only: bool) -> None:
        if why := self.start_blocker():
            self.banner.show_message(why, "warning")
            return
        settings = self.settings()
        if not verify_only and not self._confirm(
                f"Calibrate {', '.join(settings.kinds)} to ±{settings.accuracy_pct:g} %?\n\n"
                f"The charger's original gains are read and saved first. Gains are then written (each read back) "
                f"until every parameter is within the accuracy, or a limit is reached."
                + ("" if self.simulation else "\n\nThis changes the real charger's calibration."),
                warning=not self.simulation):
            return
        self._save_settings(settings)
        self._reset_view()
        if not self._begin_session("check" if verify_only else "calibration"):
            return
        status = self.meter.status()
        charger = ({"name": "Simulated charger", "address": "SIM"} if self.simulation else
                   {"name": self._device.display_name if self._device else "", "address": self.hw_bridge.address})
        meter = {"model": status["model"], "key": status.get("key", ""), "port": status["port"],
                 "comm": status.get("comm", ""), "verified": status["verified"]}
        self.engine = Engine(self.service, self.registry, self.cmap, self.meter.values, self.meter.supported(), settings,
                             mode="simulation" if self.simulation else "hardware", charger=charger,
                             meter={k: v for k, v in meter.items()}, on_change=self._on_change)
        error = self.service.run(CHECK_TITLE if verify_only else RUN_TITLE, self.engine.job(verify_only))
        if error:
            self.banner.show_message(error, "danger")
            self.engine = None
            self._end_session_failed(error)
            return
        self.banner.show_message("Accuracy check running: nothing is written." if verify_only else
                                 "Calibration running.", "info")
        self._refresh()

    def _toggle_pause(self) -> None:
        if self.engine is None or not self.busy:
            return
        self.engine.paused = not self.engine.paused
        self._pause.setText("Resume" if self.engine.paused else "Pause")
        self._log_line("INFO", "Pause requested: it takes effect between requests." if self.engine.paused
                       else "Resume requested.")

    def _stop_run(self) -> None:
        if self.busy:
            if self.engine is not None:
                self.engine.paused = False
            self.service.cancel()

    def _restore_originals(self) -> None:
        doc = self._selected_history()
        gains: dict[str, int] = {}
        source = ""
        if doc is not None:
            gains = {k: int(v) for k, v in (doc.get("original_gains") or {}).items()}
            source = f"session {doc.get('id', '')}"
            if (doc.get("mode") == "simulation") != self.simulation:
                self.banner.show_message("That session was recorded in the other mode (simulation / hardware).",
                                         "warning")
                return
        elif self.engine is not None:
            gains = {pid: ps.original_gain for pid, ps in self.engine.state.params.items()
                     if ps.original_gain is not None}
            source = "the current session"
        if not gains:
            self.banner.show_message("No original gains to restore: select a session in History.", "warning")
            return
        if self.busy or not self.service.connected:
            self.banner.show_message("Connect the charger and wait until nothing is running.", "warning")
            return
        lines = "\n".join(f"{self.cmap.by_id(pid).label}: 0x{g:08X}" for pid, g in gains.items())
        if not self._confirm(f"Write the original gains of {source} back to the charger?\n\n{lines}",
                             warning=not self.simulation):
            return
        if not self._begin_session("restore", {"restoredFrom": source}):
            return
        self.engine = Engine(self.service, self.registry, self.cmap, self.meter.values, self.meter.supported(),
                             self.settings(), mode="simulation" if self.simulation else "hardware",
                             on_change=self._on_change)
        self._log_seen = 0
        error = self.service.run(RESTORE_TITLE, self.engine.restore_job(gains))
        if error:
            self.banner.show_message(error, "danger")
            self._end_session_failed(error)

    def _factory_defaults(self) -> None:
        if self.busy or not self.service.connected:
            self.banner.show_message("Connect the charger and wait until nothing is running.", "warning")
            return
        phases = self._phases.currentData()
        single = phases == "single"
        defaults = self.cmap.defaults(single if phases != "auto" else False)
        lines = "\n".join(f"{self.cmap.by_id(pid).label}: 0x{g:08X}" for pid, g in defaults.items())
        which = ("the phases the charger reports (0x56); on a single-phase charger only R"
                 if phases == "auto" else f"{phases} phase")
        if not self._confirm(f"Write the factory default gains to the charger ({which})?\n\n{lines}\n\nThe current "
                             f"gains are read and saved in the session first, so they can be restored.",
                             warning=not self.simulation):
            return
        self._reset_view()
        if not self._begin_session("defaults"):
            return
        self.engine = Engine(self.service, self.registry, self.cmap, self.meter.values, self.meter.supported(),
                             self.settings(), mode="simulation" if self.simulation else "hardware",
                             on_change=self._on_change)
        error = self.service.run(DEFAULTS_TITLE, self.engine.defaults_job())
        if error:
            self.banner.show_message(error, "danger")
            self._end_session_failed(error)

    @Slot(object)
    def _on_finished(self, outcome: Outcome) -> None:
        if outcome.title not in JOB_TITLES or self.engine is None:
            return
        st = self.engine.state
        if st.status in ("running", "paused"):          # an unexpected error inside the job
            st.status, st.result, st.message = "error", "ERROR", outcome.text
            st.finished = timeutil.now()
        self._pause.setText("Pause")
        path = self._save_session()
        rs = self.rsession
        if rs is not None:
            if outcome.title in (RUN_TITLE, CHECK_TITLE) and path is not None:
                doc = json.loads(path.read_text(encoding="utf-8"))
                doc["_folder"] = str(rs.dir)
                self._write_reports(doc)
            self.rsession, self._last_folder = None, rs.dir
            try:
                self.store.finish(rs, st, failure=self._save_failure and f"record not saved: {self._save_failure}")
            except OSError as exc:
                self._log_line("ERROR", f"Could not record the end of the session: {exc}")
        tone = {"PASS": "success", "RESTORED": "success", "FAIL": "danger", "ERROR": "danger"}.get(st.result, "warning")
        self.banner.show_message(f"{outcome.title}: {st.result}. {st.message}", tone)
        self._load_history()
        self._refresh()

    def _on_change(self, _state: RunState) -> None:
        self._save_session()

    # ---- Rootline session (one per job) -------------------------------------------------------

    def _begin_session(self, job: str, meta: dict[str, Any] | None = None) -> bool:
        """Ask for the data folder if none is set, then start the job's session. False: nothing
        is written and the job doesn't start."""
        try:
            rl_ui.require_data_root(parent=self)
        except DataRootNotSet:
            self.banner.show_message("No data folder chosen: nothing was started.", "warning")
            return False
        except DataRootUnavailable as exc:
            self.banner.show_message(str(exc), "danger")
            return False
        mode = "simulation" if self.simulation else "hardware"
        device = "SIM" if self.simulation else (self.hw_bridge.address or "NA")
        try:
            self.rsession, self.session_id = self.store.start(mode, job, device, meta)
        except (DataRootNotSet, DataRootUnavailable, OSError) as exc:
            self.banner.show_message(f"Could not create the session: {exc}", "danger")
            return False
        self._save_failure = ""
        self._log_line("INFO", f"Session folder: {self.rsession.dir}")
        return True

    def _end_session_failed(self, reason: str) -> None:
        rs, self.rsession = self.rsession, None
        if rs is None:
            return
        self._last_folder = rs.dir
        try:
            rs.finish("failed", {"reason": reason})
        except OSError as exc:
            self._log_line("ERROR", f"Could not record the end of the session: {exc}")

    def _abort_session(self, reason: str) -> None:
        """Window closed, logoff or shutdown during a job: save the record, session 'aborted'."""
        self._save_session()
        rs, self.rsession = self.rsession, None
        if rs is not None:
            try:
                rs.abort(reason)
            except OSError as exc:
                logger.error("Could not record the end of the session: %s", exc)

    def emergency_stop(self, reason: str = "closed (logoff, shutdown or console window)") -> None:
        """lifecycle.install_shutdown: save the record and mark the session 'aborted'. Windows runs
        this on another thread (console X, logoff, shutdown) just before ending the process, so no
        widget or Qt timer is touched. Gains written so far stay on the charger and in the record."""
        rs, self.rsession = self.rsession, None
        if rs is None:
            return
        if self.engine is not None and self.session_id:
            try:
                self.store.save(self.engine.state, self.session_id, rs)
            except OSError as exc:
                logger.error("Session record not saved at exit: %s", exc)
        try:
            rs.abort(reason)
        except OSError as exc:
            logger.error("Could not record the end of the session: %s", exc)

    def _save_session(self) -> Path | None:
        if self.engine is None or not self.session_id or self.rsession is None:
            return None
        try:
            path = self.store.save(self.engine.state, self.session_id, self.rsession)
        except OSError as exc:
            if not self._save_failure:                 # the first failure: tell, and fail the session
                self._save_failure = str(exc)
                self.banner.show_message(f"LOGGING FAILED: the session record can't be saved ({exc}). "
                                         f"Every change retries; the session is marked failed.", "danger")
                logger.error("Session record not saved: %s", exc)
                try:
                    self.rsession.mark_failed(f"record write error: {exc}")
                except OSError as exc2:
                    logger.error("Could not mark the session failed: %s", exc2)
            return None
        if self._save_failure:
            self._log_line("WARNING", f"Session record saved again after: {self._save_failure}")
        return path

    def _write_reports(self, doc: dict[str, Any]) -> Path | None:
        """The CSV and PDF report in the record's session folder. Returns the folder, None on error."""
        csv_path = pdf_path = None
        try:
            csv_path, pdf_path = session_module.report_paths(doc)
            session_module.export_csv(doc, csv_path)
            session_module.export_pdf(doc, pdf_path)
            self._log_line("INFO", f"Report saved: {csv_path.name}, {pdf_path.name} in {csv_path.parent}")
            return csv_path.parent
        except Exception as exc:  # noqa: BLE001 - the session JSON is already saved
            self._log_line("ERROR", f"Report not written: {exc}")
            for p in (csv_path, pdf_path):              # don't leave an empty reserved file behind
                if p is not None and p.exists() and p.stat().st_size == 0:
                    p.unlink()
            return None

    def _save_settings(self, s: Settings) -> None:
        self.prefs["settings"] = {
            "phases": s.phases, "accuracy_pct": s.accuracy_pct, "custom_accuracy": self._custom.value(),
            "kinds": list(s.kinds), "max_rounds": s.max_rounds, "max_param_iterations": s.max_param_iterations,
            "samples": s.samples, "sample_interval_s": s.sample_interval_s, "settle_s": s.settle_s,
            "stability_pct": s.stability_pct, "max_step_pct": s.max_step_pct, "max_total_pct": s.max_total_pct,
            "max_default_pct": s.max_default_pct, "min_reference": dict(s.min_reference)}
        _save_prefs(self.prefs)

    def _reset_view(self) -> None:
        if self.busy:
            return
        self.engine = None
        self.session_id = ""
        self._log_seen = 0
        self._message.setVisible(False)
        for row in range(self._table.rowCount()):
            for col in range(1, len(COLUMNS)):
                item = self._table.item(row, col)
                item.setText("—")
                item.setForeground(QColor(TOKENS["text"]))
        self._refresh()

    # ---- history --------------------------------------------------------------------------

    def _load_history(self) -> None:
        self._history_docs = self.store.history()
        self._history.setRowCount(len(self._history_docs))
        for row, doc in enumerate(self._history_docs):
            sid = doc.get("id", "")
            kind = ("restore" if sid.endswith("_restore") else "factory defaults" if sid.endswith("_defaults")
                    else "check" if doc.get("verify_only") else "calibration")
            ch = doc.get("charger", {})
            values = (doc.get("started") or "", doc.get("mode", ""), kind, doc.get("result") or doc.get("status", ""),
                      f"±{doc.get('settings', {}).get('accuracy_pct', 0):g} %",
                      f"{ch.get('name', '')} {ch.get('serial', '')}".strip(), doc.get("message", ""))
            for col, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                if col == 3:
                    tone = {"PASS": "success", "RESTORED": "success", "FAIL": "danger", "ERROR": "danger"}.get(value, "muted")
                    item.setForeground(QColor(TOKENS[tone]))
                self._history.setItem(row, col, item)

    def _selected_history(self) -> dict[str, Any] | None:
        rows = self._history.selectionModel().selectedRows() if self._history.selectionModel() else []
        return self._history_docs[rows[0].row()] if rows and rows[0].row() < len(self._history_docs) else None

    def _export_selected(self) -> None:
        doc = self._selected_history()
        if doc is None:
            self.banner.show_message("Select a session in History first.", "warning")
            return
        folder = self._write_reports(doc)
        if folder is None:
            self.banner.show_message("Report not written: see the log.", "danger")
        else:
            self.banner.show_message(f"Report written to {folder}.", "success")

    def _open_session_folder(self) -> None:
        doc = self._selected_history()
        folder = Path(doc["_folder"]) if doc and doc.get("_folder") else self._last_folder
        if folder is None or not folder.is_dir():
            folder = self.store.root()
        if folder is None or not folder.is_dir():
            self.banner.show_message("No session yet.", "warning")
            return
        try:
            rl_platform.open_folder(folder)
        except OSError as exc:
            self.banner.show_message(f"Could not open {folder}: {exc}", "danger")

    # ---- log --------------------------------------------------------------------------------

    def _log_line(self, level: str, text: str) -> None:
        self._log.appendPlainText(f"{_dt.datetime.now():%H:%M:%S}  {level:<7} {text}")  # display-only
        logger.log(logging.ERROR if level == "ERROR" else logging.WARNING if level == "WARNING" else logging.INFO, text)

    @Slot(object)
    def _on_frame(self, entry: LogEntry) -> None:
        if self._frames.isChecked():
            rx = entry.rx.hex(" ").upper() if entry.rx else "-"
            self._log.appendPlainText(f"{entry.time:%H:%M:%S}  FRAME   {entry.op} {entry.command_id}  TX "
                                      f"{entry.tx.hex(' ').upper()}  RX {rx}  {entry.result.value}")

    # ---- refresh ------------------------------------------------------------------------------

    def _refresh(self) -> None:
        sim, busy = self.simulation, self.busy
        ble_up = self.service.connected
        meter = self.meter.status()
        if self.engine is not None:
            log = self.engine.state.log
            for when, level, text in log[self._log_seen:]:
                self._log.appendPlainText(f"{when:%H:%M:%S}  {level:<7} {text}")
                logger.info("%s %s", level, text)
            self._log_seen = len(log)
        # connections
        if sim:
            ble_text, ble_tone = ("CONNECTED", "success") if ble_up else ("DISCONNECTED", "neutral")
        else:
            ble_text, ble_tone = self._ble_state.value.upper(), LINK_TONES[self._ble_state]
        self._ble_chip.set_tone(ble_text, ble_tone)
        self._sim.setEnabled(not busy and not ble_up and not meter["connected"])
        self._scan_btn.setEnabled(not sim and not self._scanning and self._ble_state is ConnectionState.DISCONNECTED)
        self._scan_btn.setText("Scanning…" if self._scanning else "Scan")
        self._device_box.setEnabled(not sim)
        self._ble_connect.setEnabled(not ble_up and (sim or (self._ble_state is ConnectionState.DISCONNECTED
                                                            and self._device_box.count() > 0)))
        self._ble_disconnect.setEnabled(ble_up or (not sim and self._ble_state is not ConnectionState.DISCONNECTED))
        self._sim_phase.setEnabled(not ble_up)
        self._sim_fault.setEnabled(not ble_up)
        m_status = meter["status"]
        m_tone = {"connected": "success", "connecting": "info", "recovering": "warning", "comm_error": "danger",
                  "stopped": "danger"}.get(m_status, "neutral")
        self._meter_chip.set_tone(m_status.replace("_", " ").upper(), m_tone)
        for w in (self._model_box, self._port_box, self._baud, self._parity, self._stopbits, self._slave,
                  self._polling, self._unverified):
            w.setEnabled(not meter["connected"])
        self._meter_connect.setEnabled(not meter["connected"])
        self._meter_disconnect.setEnabled(meter["connected"])
        st = self.engine.state if self.engine else None
        charger_name = ("Simulated charger" if sim else (self._device.display_name if self._device else "—"))
        if st and st.charger.get("serial"):
            charger_name += f"  ·  serial {st.charger['serial']}"
        if st and st.charger.get("firmware"):
            charger_name += f"  ·  FW {st.charger['firmware']}"
        phases = ("single phase" if st.single_phase else "three phase") if st and st.single_phase is not None else "—"
        self._dash_set("ble", "Charger link" + (" (simulated)" if sim else ""), ble_text, ble_tone)
        self._dash_set("rs485", "Energy meter link" + (" (simulated)" if meter["simulated"] else ""),
                       "CONNECTED" if meter["connected"] else "DISCONNECTED", "success" if meter["connected"] else "neutral")
        self._dash_set("charger", charger_name, "DETECTED" if st and st.detected_phases else "—",
                       "success" if st and st.detected_phases else "neutral")
        self._dash_set("config", f"{phases}" + (f" (charger reports {st.detected_phases})" if st and st.detected_phases
                                                 else ""), phases.upper() if st and st.single_phase is not None else "—",
                       "accent" if st and st.single_phase is not None else "neutral")
        self._dash_set("meter", meter["model"] or "—", "VERIFIED MAP" if meter["verified"] else
                       "UNVERIFIED MAP" if meter["verified"] is False else "—",
                       "success" if meter["verified"] else "warning" if meter["verified"] is False else "neutral")
        self._dash_set("port", f"{meter['port']}  {meter.get('comm', '')}".strip() or "—", "—", "neutral")
        hint = ""
        if meter["connected"] and m_status in ("comm_error", "recovering", "stopped") and not meter["simulated"]:
            tool = meter_tool_prefs()
            if tool.get("last_port") and tool["last_port"] != meter["port"]:
                hint = (f" The Energy Meter tool last read a meter on {tool['last_port']}, not {meter['port']}: is the "
                        f"RS485 converter on {meter['port']}? Disconnect, plug it in, Refresh and choose its port.")
        self._dash_set("modbus", (meter["message"] or "—") + hint, "ACTIVE" if m_status == "connected" else
                       "ERROR" if m_status in ("comm_error", "stopped", "recovering") else "—", m_tone)
        # actions
        why = self.start_blocker()
        for button in (self._start, self._check):
            button.setEnabled(not why)
        self._why.setText(why)
        self._pause.setEnabled(busy and self.engine is not None and self.service.title in (RUN_TITLE, CHECK_TITLE))
        self._stop.setEnabled(busy)
        self._restore.setEnabled(not busy and ble_up)
        self._defaults.setEnabled(not busy and ble_up)
        self._reset.setEnabled(not busy)
        for w in self._setting_widgets:
            w.setEnabled(not busy)
        self._custom.setEnabled(not busy and self._accuracy.currentData() is None)
        run = st.status if st else "idle"
        chip = {"running": ("RUNNING", "info"), "paused": ("PAUSED", "warning"), "done": (st.result if st else "", "success"
                if st and st.result in ("PASS", "RESTORED") else "danger"), "error": ("ERROR", "danger"),
                "stopped": ("STOPPED", "warning")}.get(run, ("IDLE", "neutral"))
        self._run_chip.set_tone(chip[0], chip[1])
        self._update_table(st)
        self._update_progress(st)

    def _dash_set(self, key: str, info: str, chip: str, tone: str) -> None:
        label, tone_label = self._dash[key]
        label.setText(info)
        tone_label.set_tone(chip, tone)

    @staticmethod
    def _new_gain_text(ps: Any) -> str:
        """The gain now in the charger; "no change" when nothing was written to this parameter."""
        if ps is None or not ps.applicable or ps.gain is None:
            return "—"
        if ps.iterations == 0 and ps.gain == ps.original_gain:
            return "no change"
        return f"0x{ps.gain:08X}"

    def _update_table(self, st: RunState | None) -> None:
        live = self.meter.values()
        accuracy = st.settings.accuracy_pct if st else self.settings().accuracy_pct
        for row, p in enumerate(self.cmap.parameters):
            unit = self.cmap.kind(p.kind).unit
            ps = st.params[p.id] if st else None
            reading = ps.last if ps else None
            if reading is not None:
                ref, chg = reading.reference, reading.charger
            else:
                meter_param = (ps.meter_param if ps and ps.meter_param else
                               next((m for m in p.meter_choices(True) if m in live), None))
                ref = live[meter_param] * p.meter_factor if meter_param in live else None
                chg = None
            err = (abs(chg - ref) / abs(ref) * 100) if ref and chg is not None else None
            status = ps.status if ps else None
            values = (f"{ref:.3f} {unit}" if ref is not None else "—", f"{chg:.3f} {unit}" if chg is not None else "—",
                      f"{chg - ref:+.3f}" if ref is not None and chg is not None else "—",
                      f"{err:.3f} %" if err is not None else "—", f"±{accuracy:g} %",
                      str(ps.iterations) if ps and ps.applicable else "—",
                      f"0x{ps.original_gain:08X}" if ps and ps.original_gain is not None else "—",
                      self._new_gain_text(ps),
                      status.value if status else "—")
            for col, value in enumerate(values, start=1):
                item = self._table.item(row, col)
                item.setText(value)
                if col == len(COLUMNS) - 1:
                    tone = STATUS_TONES.get(status, "muted") if status else "muted"
                    item.setForeground(QColor(TOKENS[tone]))
                    item.setToolTip(ps.note if ps and ps.note else "")
                elif col in (_ORIGINAL_COL, _NEW_COL):
                    shown = (ps.original_gain if col == _ORIGINAL_COL else ps.gain) if ps else None
                    dev = from_default_pct(shown, p.default_gain)
                    item.setToolTip(f"Factory default 0x{p.default_gain:08X}" + (f"; this gain is {dev:+.2f} % from it"
                                                                                  if dev is not None else "")
                                    if p.default_gain is not None else "No factory default in the map")
                    written = col == _NEW_COL and ps is not None and ps.iterations > 0
                    item.setForeground(QColor(TOKENS["accent_strong" if written else "text"]))
                    font = item.font()
                    font.setBold(written)
                    item.setFont(font)
                elif col == 4 and err is not None:
                    item.setForeground(QColor(TOKENS["success" if err <= accuracy else "danger"]))
                else:
                    item.setForeground(QColor(TOKENS["muted" if status in (Status.NOT_APPLICABLE, Status.SKIPPED)
                                                     else "text"]))

    def _update_progress(self, st: RunState | None) -> None:
        if st is None:
            for value in self._facts.values():
                value.setText("—")
            self._progress.setValue(0)
            return
        active = st.active()
        passed = [ps for ps in active if ps.status is Status.PASS]
        pending = [ps for ps in active if ps.status is not Status.PASS]
        errors = [ps.last.error_pct for ps in active if ps.last and ps.last.reference]
        self._progress.setRange(0, max(1, len(active)))
        self._progress.setValue(len(passed))
        end = st.finished or timeutil.now()
        elapsed = int((end - st.started).total_seconds()) if st.started else 0
        self._facts["done"].setToolTip(", ".join(ps.param.label for ps in passed))
        self._facts["pending"].setToolTip(", ".join(f"{ps.param.label} ({ps.status.value})" for ps in pending))
        facts = {"round": f"{st.round} of {st.settings.max_rounds}", "stage": st.stage or "—",
                 "current": st.current or "—", "done": f"{len(passed)} of {len(active)}",
                 "pending": f"{len(pending)}" + (f" ({pending[0].param.label}…)" if pending else ""),
                 "worst": f"{max(errors):.3f} %" if errors else "—", "target": f"±{st.settings.accuracy_pct:g} %",
                 "elapsed": f"{elapsed // 60}:{elapsed % 60:02d}"}
        for key, value in facts.items():
            self._facts[key].setText(value)
        if st.message:
            self._message.setText(f"{st.result + ': ' if st.result else ''}{st.message}")
            tone = "success" if st.result in ("PASS", "RESTORED") else "danger" if st.result in ("FAIL", "ERROR") else "warning"
            self._message.setProperty("tone", tone)
            self._message.style().unpolish(self._message)
            self._message.style().polish(self._message)
            self._message.setVisible(True)

    # ---- dialogs / close ------------------------------------------------------------------------

    def _confirm(self, text: str, warning: bool = False) -> bool:
        box = QMessageBox(self)
        box.setWindowTitle(TITLE)
        box.setIcon(QMessageBox.Icon.Warning if warning else QMessageBox.Icon.Question)
        box.setText(text)
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        return box.exec() == QMessageBox.StandardButton.Yes

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        if self.busy:
            if not self._confirm("A run is active. Stop it and close? Gains written so far stay on the charger "
                                 "(see the session record)."):
                event.ignore()
                return
            self.service.cancel()
        self._abort_session("window closed")
        self.meter.disconnect()
        self._ticker.stop()
        if self._own_controller:
            self.controller.shutdown()
        super().closeEvent(event)


__all__ = ["CalibrationWindow", "replace", "Callable"]
