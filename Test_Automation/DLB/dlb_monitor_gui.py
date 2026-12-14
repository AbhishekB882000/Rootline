"""PyQt5 desktop GUI for the DLB monitor."""
from __future__ import annotations

import logging
import sys

from PyQt5.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from rootline_common import ui as rl_ui
from rootline_common.errors import DataRootNotSet, DataRootUnavailable

from log_viewer import LogViewer
from monitor_session import MonitorSession
from send_command_dialog import CommandPanel
from settings_dialog import SettingsDialog

REFRESH_MS = 100
CARD_WIDTH = 340

GUN_TONES = {
    "CHARGING": ("#059669", "#ECFDF5"),
    "ERROR": ("#DC2626", "#FEF2F2"),
    "WAIT_START": ("#D97706", "#FFFBEB"),
    "CONNECTED": ("#2563EB", "#EFF6FF"),
    "STARTING": ("#2563EB", "#EFF6FF"),
    "FINISHING": ("#2563EB", "#EFF6FF"),
    "IDLE": ("#6B7280", "#F9FAFB"),
}
UNKNOWN_TONE = ("#D97706", "#FFFBEB")

STYLE = """
QWidget { font-family: Inter, "Segoe UI"; font-size: 10pt; color: #333333; }
QMainWindow, #page { background: #F9FAFB; }
#sectionTitle { font-size: 11pt; font-weight: 600; color: #111111; }
#note { color: #2563EB; background: #EFF6FF; padding: 6px; border-radius: 4px; }
#kpi { background: #FFFFFF; border: 1px solid #E5E7EB; border-left: 3px solid #00BFA6; border-radius: 8px; }
#kpiLabel, #meta, #fieldLabel { color: #666666; font-size: 9pt; }
#kpiValue { color: #111111; font-size: 15pt; font-weight: 600; }
#card { background: #FFFFFF; border: 1px solid #E5E7EB; border-radius: 12px; }
#cardTitle { color: #111111; font-size: 13pt; font-weight: 600; }
#powerValue { color: #111111; font-size: 16pt; font-weight: 600; }
#fieldValue { color: #111111; font-weight: 500; }
#empty { color: #666666; padding: 24px; }
QPushButton { background: transparent; border: 1px solid #E5E7EB; border-radius: 6px; padding: 5px 12px; }
QPushButton:hover { background: #F3F4F6; }
QPushButton:disabled { color: #999999; }
QPushButton#primary { background: #00BFA6; border-color: #00BFA6; color: #111111; font-weight: 500; }
QPushButton#primary:hover { background: #00A892; }
QProgressBar { background: #F3F4F6; border: 0; border-radius: 3px; }
QProgressBar::chunk { background: #00BFA6; border-radius: 3px; }
QPlainTextEdit, QTableWidget { background: #FFFFFF; border: 1px solid #E5E7EB; border-radius: 8px; }
QHeaderView::section { background: #FFFFFF; border: 0; border-bottom: 1px solid #E5E7EB; padding: 5px; color: #666666; }
QTableWidget::item { border-bottom: 1px solid #E5E7EB; padding: 3px; }
QGroupBox { font-weight: 600; border: 1px solid #E5E7EB; border-radius: 8px; margin-top: 10px; padding-top: 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
"""


class SessionBridge(QObject):
    """Session callbacks run on background threads; these signals bring them to the UI thread."""
    packet = pyqtSignal(dict)
    raw = pyqtSignal(dict)
    cleared = pyqtSignal()
    error = pyqtSignal(str)


def _label(text: str, name: str = "") -> QLabel:
    label = QLabel(text)
    if name:
        label.setObjectName(name)
    return label


class ChargerCard(QFrame):
    FIELDS = (
        ("WLC mode", lambda d: d["prio_name"]),
        ("Network ID", lambda d: d["net_id"]),
        ("Max grid", lambda d: f"{d['grid_max']} kW"),
        ("Grid current, raw (master)", lambda d: d["grid_current"]),
        ("Last current", lambda d: f"{d['prev_curr']} A"),
        ("Solar (master)", lambda d: d["solar"]),
        ("Active chargers", lambda d: d["active_cnt"]),
        ("Comm chargers", lambda d: d["comm_cnt"]),
        ("Active priority", lambda d: d["prio_active"]),
        ("Change offset", lambda d: f"{d['pwr_off']} kW"),
        ("Safe offset", lambda d: f"{d['safe_off']} kW"),
        ("Config / priority changed", lambda d: f"{d['cfg_chg']} / {d['prio_chg']}"),
    )

    def __init__(self, addr: int):
        super().__init__()
        self.setObjectName("card")
        self.setFixedWidth(CARD_WIDTH)
        self.badge = QLabel()
        self.actual = _label("", "powerValue")
        self.allocated = _label("", "powerValue")
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.setToolTip("Actual power as a share of allocated power")
        self.foot = _label("", "meta")
        self.foot.setWordWrap(True)

        head = QHBoxLayout()
        head.addWidget(_label(f"Charger {addr}", "cardTitle"))
        head.addStretch(1)
        head.addWidget(self.badge)

        power = QGridLayout()
        power.addWidget(self.actual, 0, 0)
        power.addWidget(self.allocated, 0, 1)
        power.addWidget(_label("kW actual", "fieldLabel"), 1, 0)
        power.addWidget(_label("kW allocated", "fieldLabel"), 1, 1)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(3)
        self.values = []
        for row, (name, _) in enumerate(self.FIELDS):
            value = _label("", "fieldValue")
            value.setAlignment(Qt.AlignRight)
            grid.addWidget(_label(name, "fieldLabel"), row, 0)
            grid.addWidget(value, row, 1)
            self.values.append(value)

        layout = QVBoxLayout(self)
        layout.addLayout(head)
        layout.addLayout(power)
        layout.addWidget(self.bar)
        layout.addLayout(grid)
        layout.addWidget(self.foot)

    def update_data(self, d: dict) -> None:
        color, background = GUN_TONES.get(d["gun_name"], UNKNOWN_TONE)
        self.badge.setText(d["gun_name"])
        self.badge.setStyleSheet(
            f"color:{color}; background:{background}; border-radius:9px; padding:2px 10px; font-weight:500;"
        )
        self.actual.setText(f"{d['actual_pwr']:.1f}")
        self.allocated.setText(str(d["chg_pwr"]))
        share = d["actual_pwr"] / d["chg_pwr"] * 100 if d["chg_pwr"] > 0 else 0
        self.bar.setValue(int(min(100, share)))
        for label, (_, value) in zip(self.values, self.FIELDS):
            label.setText(str(value(d)))
        self.foot.setText(f"{d['valid']}/{d['pkt_count']} valid, {d['errs']} errors    {d['ts']}")


class MainWindow(QMainWindow):
    def __init__(self, session: MonitorSession):
        super().__init__()
        self.session = session
        self.setWindowTitle("DLB Intercharger Monitor")
        settings = session.settings
        self.resize(settings.get("window_w"), settings.get("window_h"))
        self.cards = {}
        self._pending_cards = {}
        self._pending_raw = []
        self._columns = 0

        self.bridge = SessionBridge()
        self.bridge.packet.connect(self._queue_card)
        self.bridge.raw.connect(self._pending_raw.append)
        self.bridge.cleared.connect(self._on_cleared)
        self.bridge.error.connect(self._on_error)
        session.on_packet = self.bridge.packet.emit
        session.on_raw = self.bridge.raw.emit
        session.on_clear = self.bridge.cleared.emit
        session.on_error = self.bridge.error.emit

        self._build()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._refresh)
        self.timer.start(REFRESH_MS)
        self._refresh_status()

    def _button(self, text: str, handler, primary: bool = False) -> QPushButton:
        button = QPushButton(text)
        button.clicked.connect(handler)
        if primary:
            button.setObjectName("primary")
        return button

    def _build(self) -> None:
        page = QWidget()
        page.setObjectName("page")
        self.setCentralWidget(page)

        self.connect_button = self._button("Connect", self._toggle_connect, primary=True)
        self.log_button = self._button("Start logging", self._toggle_log)
        self.state_label = _label("", "meta")
        toolbar = QHBoxLayout()
        toolbar.addWidget(self.connect_button)
        toolbar.addWidget(self._button("Read log folder", self._watch))
        toolbar.addWidget(self.log_button)
        toolbar.addWidget(self._button("Open folder", self._open_folder))
        toolbar.addWidget(self._button("Clear", self.session.clear))
        toolbar.addWidget(self.state_label, 1)
        toolbar.addWidget(self._button("Settings", self._open_settings))

        self.kpis = {}
        kpis = QHBoxLayout()
        for key, title in (
            ("chargers", "Chargers"),
            ("total_pkts", "Packets"),
            ("total_errs", "Checksum errors"),
            ("noise", "Noise addresses"),
            ("tx_count", "Commands sent"),
            ("rx_bytes", "Bytes received"),
        ):
            box = QFrame()
            box.setObjectName("kpi")
            inner = QVBoxLayout(box)
            inner.setContentsMargins(12, 8, 12, 8)
            inner.addWidget(_label(title, "kpiLabel"))
            value = _label("0", "kpiValue")
            inner.addWidget(value)
            self.kpis[key] = value
            kpis.addWidget(box)

        self.card_host = QWidget()
        self.card_host.setObjectName("page")
        self.card_grid = QGridLayout(self.card_host)
        self.card_grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.card_grid.setSpacing(16)
        self.empty = _label(
            "No charger has sent a valid packet yet. Connect a COM port, or click Read log folder.",
            "empty",
        )
        self.card_grid.addWidget(self.empty, 0, 0)
        self.card_scroll = QScrollArea()
        self.card_scroll.setWidgetResizable(True)
        self.card_scroll.setFrameShape(QFrame.NoFrame)
        self.card_scroll.setWidget(self.card_host)

        self.log_panel = LogViewer()
        self.cmd_panel = CommandPanel(self.session)
        self.cmd_panel.message.connect(self._on_error)
        settings = self.session.settings
        self.log_panel.setVisible(settings.get("log_panel_visible"))
        self.cmd_panel.setVisible(settings.get("cmd_panel_visible"))

        self.bottom = QSplitter(Qt.Horizontal)
        self.bottom.addWidget(self.log_panel)
        self.bottom.addWidget(self.cmd_panel)
        self.bottom.setSizes(settings.get("splitter_sizes"))

        self.main_split = QSplitter(Qt.Vertical)
        self.main_split.addWidget(self.card_scroll)
        self.main_split.addWidget(self.bottom)
        self.main_split.setSizes([480, 320])

        self.toggle_log_panel = self._button("Raw monitor", lambda: self._toggle_panel(self.log_panel))
        self.toggle_cmd_panel = self._button("Commands", lambda: self._toggle_panel(self.cmd_panel))
        toolbar.insertWidget(toolbar.count() - 1, self.toggle_log_panel)
        toolbar.insertWidget(toolbar.count() - 1, self.toggle_cmd_panel)

        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(12)
        layout.addLayout(toolbar)
        layout.addLayout(kpis)
        layout.addWidget(self.main_split, 1)

    # ---- Updates ----------------------------------------------------------------------------

    def _queue_card(self, card: dict) -> None:
        self._pending_cards[card["addr"]] = card

    def _refresh(self) -> None:
        pending, self._pending_cards = self._pending_cards, {}
        for addr, data in pending.items():
            card = self.cards.get(addr)
            if card is None:
                card = self.cards[addr] = ChargerCard(addr)
                self._layout_cards(force=True)
            card.update_data(data)
        if self._pending_raw:
            entries, self._pending_raw[:] = list(self._pending_raw), []
            self.log_panel.add_entries(entries)
        if self.session.take_status_dirty():
            self._refresh_status()

    def _refresh_status(self) -> None:
        status = self.session.status()
        self.connect_button.setText("Disconnect" if status["connected"] else "Connect")
        self.log_button.setText("Stop logging" if status["logging"] else "Start logging")
        text = status["mode"]
        if status["logging"]:
            text += f"    Logging to {status['session_dir']}\\{status['log_file']}"
        if status["log_error"]:
            text += f"    {status['log_error']}"
        self.state_label.setText(text)
        self.kpis["chargers"].setText(str(len(status["chargers"]) - status["noise"]))
        for key in ("total_pkts", "total_errs", "noise", "tx_count", "rx_bytes"):
            self.kpis[key].setText(f"{status[key]:,}")
        key = (status["connected"], status["tx_allowed"])
        if key != getattr(self, "_tx_state", None):
            self._tx_state = key
            self.cmd_panel.refresh()

    def _layout_cards(self, force: bool = False) -> None:
        width = self.card_scroll.viewport().width()
        columns = max(1, width // (CARD_WIDTH + self.card_grid.spacing()))
        if not force and columns == self._columns:
            return
        self._columns = columns
        self.empty.setVisible(not self.cards)
        for index, addr in enumerate(sorted(self.cards)):
            self.card_grid.addWidget(self.cards[addr], index // columns + 1, index % columns)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._layout_cards()

    def _on_cleared(self) -> None:
        self._pending_cards.clear()
        self._pending_raw.clear()
        for card in self.cards.values():
            self.card_grid.removeWidget(card)
            card.deleteLater()
        self.cards.clear()
        self.empty.setVisible(True)
        self.log_panel.clear()

    def _on_error(self, message: str) -> None:
        self.statusBar().showMessage(message, 10000)

    # ---- Actions ----------------------------------------------------------------------------

    def _toggle_connect(self) -> None:
        if self.session.serial.connected:
            self.session.disconnect()
        else:
            ok, message = self.session.connect()
            if not ok:
                QMessageBox.warning(self, "Connect", message)
        self._refresh_status()

    def _toggle_log(self) -> None:
        if self.session.logger.is_logging:
            self.session.stop_log()
        else:
            try:
                rl_ui.require_data_root(parent=self)    # asks for the data folder the first time
            except DataRootNotSet:
                return
            except DataRootUnavailable as exc:
                QMessageBox.warning(self, "Logging", str(exc))
                return
            ok, detail = self.session.start_log()
            if not ok:
                QMessageBox.warning(self, "Logging", detail)
        self._refresh_status()

    def _watch(self) -> None:
        ok, detail = self.session.watch_dir()
        if not ok:
            QMessageBox.information(self, "Read log folder", detail)

    def _open_folder(self) -> None:
        try:
            self.session.open_log_folder()
        except OSError as exc:
            self._on_error(str(exc))

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self.session.settings, self)
        if dialog.exec_():
            self.session.update_settings(dialog.result_settings)
            self._refresh_status()

    def _toggle_panel(self, panel: QWidget) -> None:
        panel.setVisible(not panel.isVisible())

    def closeEvent(self, event) -> None:
        self.timer.stop()
        self.session.update_settings(
            {
                "window_w": self.width(),
                "window_h": self.height(),
                "splitter_sizes": self.bottom.sizes(),
                "log_panel_visible": not self.log_panel.isHidden(),
                "cmd_panel_visible": not self.cmd_panel.isHidden(),
            }
        )
        self.session.shutdown("window closed")
        super().closeEvent(event)


def main() -> int:
    from rootline_common import applog, lifecycle, runinfo
    try:
        applog.setup("DLB")
    except OSError as exc:
        logging.basicConfig(level=logging.INFO)
        logging.getLogger("dlb").error("File logging disabled: %s", exc)
    from rootline_common import ui as rl_ui
    from rootline_common import platform as rl_platform
    rl_platform.require_windows("DLB Intercharger Monitor")  # Windows 10/11 only: a clear message elsewhere [B1-003]
    rl_ui.check_config(gui=True)  # invalid config.json: message, exit 4 [B6-001]
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    session = MonitorSession()
    window = MainWindow(session)
    lifecycle.install_shutdown(session.shutdown)
    runinfo.register("DLB")
    window.show()
    if session.settings.get("auto_connect"):
        session.startup()
    try:
        return app.exec_()
    finally:
        runinfo.unregister("DLB")


if __name__ == "__main__":
    sys.exit(main())
