"""Main window: serial port, logging and replay on the left; Live Decoder, Temperature
Dashboard and Decoded Blocks tabs on the right (each can pop out into its own window).

Data flow: SerialLink / ReplayPlayer -> Session.feed (capture, framing, decoding,
telemetry, messages). A UI timer collects what changed and redraws in batches.
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from rootline_common import naming
from rootline_common import paths as rl_paths
from rootline_common import ui as rl_ui
from rootline_common.errors import DataRootNotSet, DataRootUnavailable
from rootline_common.session import Session as RunSession

from .. import clock, config, settings
from ..capture import raw_path_for
from ..link import LinkState, PortSettings, SerialLink
from ..replay_player import ReplayPlayer
from ..report.pdf import report_path_for, write_pdf
from ..report.recorder import SessionRecorder
from ..session import Session
from .dashboard import DashboardView
from .popout import Detachable
from .format import age_text
from .decoded_view import DecodedView
from .live_decoder import LiveDecoderView
from . import theme
from .side_panel import ConnectionCard, LoggingCard, ReplayCard
from .widgets import Banner, ToneLabel, field_label, make_button

logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    def __init__(self, link: SerialLink) -> None:
        super().__init__()
        self.setWindowTitle(config.APP_NAME)
        self.resize(1440, 900)
        self.setMinimumSize(1100, 680)

        self._link = link
        self._session = Session()
        self._run: RunSession | None = None  # the Rootline session while logging (folder, session.json, index)
        self._replay = ReplayPlayer(self)
        self._saved = settings.load()
        self._last_chart = 0.0

        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_header())

        body = QWidget()
        body.setObjectName("Body")
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(16, 12, 16, 12)
        body_layout.setSpacing(10)
        self._banner = Banner()
        body_layout.addWidget(self._banner)

        columns = QHBoxLayout()
        columns.setSpacing(14)
        columns.addWidget(self._build_side(), 0)
        self._live = LiveDecoderView()
        self._dashboard = DashboardView()
        self._decoded = DecodedView()
        tabs = QTabWidget()
        self._live_page = Detachable(self._live, "Live Decoder")
        tabs.addTab(self._live_page, "Live Decoder")
        self._dashboard_page = Detachable(self._dashboard, "Temperature Dashboard")
        tabs.addTab(self._dashboard_page, "Temperature Dashboard")
        self._decoded_page = Detachable(self._decoded, "Decoded Blocks")
        tabs.addTab(self._decoded_page, "Decoded Blocks")
        columns.addWidget(tabs, 1)
        body_layout.addLayout(columns, 1)
        root.addWidget(body, 1)
        self.setCentralWidget(central)

        self._status = QLabel()
        self.statusBar().addPermanentWidget(self._status, 1)

        self._wire()
        self._connection.set_ports(link.ports)
        self._connection.set_state(link.state, "Plug in the USB-serial adapter, pick its COM port and connect.")
        self._refresh_live_state()

        self._tick = QTimer(self)
        self._tick.setInterval(config.UI_REFRESH_MS)
        self._tick.timeout.connect(self._on_tick)
        self._tick.start()

    # ---- layout -------------------------------------------------------------

    def _build_header(self) -> QWidget:
        header = QFrame()
        header.setObjectName("Header")
        layout = QHBoxLayout(header)
        layout.setContentsMargins(20, 10, 20, 10)
        layout.setSpacing(12)
        logo = QLabel("SD")
        logo.setObjectName("Logo")
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(field_label(config.APP_NAME, "HeaderTitle"))
        titles.addWidget(field_label("USB serial capture · live decoding · temperature derating", "HeaderSubtitle"))
        layout.addWidget(logo)
        layout.addLayout(titles, 1)
        self._link_pill = ToneLabel("Pill", LinkState.DISCONNECTED.value, "neutral")
        self._log_pill = ToneLabel("Pill", "Not logging", "neutral")
        self._theme_button = make_button("", "header")
        self._theme_button.clicked.connect(self._toggle_theme)
        self._update_theme_button()
        layout.addWidget(self._log_pill)
        layout.addWidget(self._link_pill)
        layout.addWidget(self._theme_button)
        return header

    def _update_theme_button(self) -> None:
        light = theme.mode() == "light"
        self._theme_button.setText("Dark mode" if light else "Light mode")
        self._theme_button.setToolTip(f"Switch to the {'dark' if light else 'light'} theme")

    def _toggle_theme(self) -> None:
        theme.set_mode("dark" if theme.mode() == "light" else "light")
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.setPalette(theme.build_palette())
            app.setStyleSheet(theme.build_stylesheet())
        self._live.apply_theme()
        self._dashboard.apply_theme()
        self._decoded.apply_theme()
        self._update_theme_button()
        self._saved.theme = theme.mode()
        settings.save(self._saved)

    def _build_side(self) -> QWidget:
        self._connection = ConnectionCard(self._saved)
        self._logging = LoggingCard()
        self._replay_card = ReplayCard()
        column = QWidget()
        column.setObjectName("Page")
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 4, 0)
        layout.setSpacing(12)
        for card in (self._connection, self._logging, self._replay_card):
            layout.addWidget(card)
        layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(column)
        scroll.setFixedWidth(330)
        return scroll

    def _wire(self) -> None:
        link = self._link
        link.ports_changed.connect(self._connection.set_ports)
        link.state_changed.connect(self._on_link_state)
        link.data_received.connect(self._on_data)
        link.error.connect(lambda message: self._banner.show_message(message, "danger"))
        self._connection.refresh_requested.connect(link.refresh_ports)
        self._connection.connect_requested.connect(self._connect)
        self._connection.disconnect_requested.connect(link.disconnect_port)
        self._logging.start_requested.connect(self._start_logging)
        self._logging.stop_requested.connect(self._stop_logging)
        self._logging.clear_requested.connect(self._dashboard.raw_log.clear)
        self._replay_card.open_requested.connect(self._open_replay)
        self._replay_card.sample_requested.connect(lambda: self._start_replay(config.SAMPLE_SESSION_LOG))
        self._replay_card.stop_requested.connect(self._replay.stop)
        self._replay.data.connect(self._on_data)
        self._replay.progress.connect(self._on_replay_progress)
        self._replay.finished.connect(self._on_replay_finished)
        self._dashboard.reset_button.clicked.connect(self._reset_view)
        self._live.pop_requested.connect(self._live_page.toggle)
        self._dashboard.pop_requested.connect(self._dashboard_page.toggle)
        self._decoded.pop_requested.connect(self._decoded_page.toggle)

    # ---- connection -----------------------------------------------------------

    @Slot(object)
    def _connect(self, port: PortSettings) -> None:
        self._banner.hide()
        if not self._link.connect_port(port):
            return
        self._saved.port, self._saved.baud = port.port, port.baud
        self._saved.data_bits, self._saved.parity, self._saved.stop_bits = port.data_bits, port.parity, port.stop_bits
        settings.save(self._saved)
        if not self._session.capture.active:
            # Configured and connected: ask where to save the log before logging starts.
            self._start_logging(after_connect=True)

    @Slot(object, str)
    def _on_link_state(self, state: LinkState, detail: str) -> None:
        now = clock.now()
        self._connection.set_state(state, detail)
        self._replay_card.set_running(self._replay.running, allowed=state is LinkState.DISCONNECTED)
        if state is LinkState.CONNECTED:
            self._note(f"Connected: {detail}", now, "success")
            if detail.startswith("Reconnected"):
                self._banner.show_message(f"{detail}. Receiving again.", "success")
        else:
            self._flush_stream(now)
            self._note(f"{state.value}: {detail}", now, "danger" if state is LinkState.LOST else "neutral")
            if state is LinkState.LOST:
                self._banner.show_message(detail, "warning")
        self._refresh_live_state()

    @Slot(bytes, object)
    def _on_data(self, data: bytes, received: datetime) -> None:
        try:
            self._session.feed(data, received)
        except OSError as exc:
            self._logging_failed(exc)

    def _flush_stream(self, now: datetime) -> None:
        try:
            self._session.end_of_stream(now)
        except OSError as exc:
            self._logging_failed(exc)

    # ---- logging --------------------------------------------------------------

    def _start_logging(self, after_connect: bool = False) -> None:
        """Logging starts a Rootline session: {dataRoot}\\SERIAL\\<YYYY-MM>\\SERIAL_<COM>_<start>_UTC+HHMM\\."""
        not_logging = "Connected, not logging. Data is shown but not saved - use Start Logging to save it."
        try:
            rl_ui.require_data_root(parent=self)
        except DataRootNotSet:
            if after_connect:
                self._banner.show_message(not_logging, "info")
            return
        except DataRootUnavailable as exc:
            self._banner.show_message(str(exc), "danger")
            return
        title = "Connected - start logging" if after_connect else "Start logging"
        label, ok = QInputDialog.getText(self, title, "Optional label, added to the log file name\n"
                                         "(e.g. board or test name). Leave empty for none:")
        if not ok:
            if after_connect:
                self._banner.show_message(not_logging, "info")
            return
        port = self._link.settings.summary if self._link.settings else "no port"
        device = self._link.settings.port if self._link.settings else "NA"
        label = naming.safe_part(label)
        try:
            run = RunSession.start(config.CODE, device, meta={"port": port, "label": label or None})
        except (DataRootNotSet, DataRootUnavailable) as exc:
            self._banner.show_message(str(exc), "danger")
            return
        path = run.path(f"{run.stem}_{label}.log" if label else f"{run.stem}.log")
        try:
            self._session.capture.start(path)
        except OSError as exc:
            run.finish("failed", {"reason": f"could not create the log: {exc}"})
            self._banner.show_message(f"Could not create {path}: {exc}", "danger")
            return
        self._run = run
        now = clock.now()
        self._session.recorder = SessionRecorder(path, now, port, self._session.decoder.stats)
        self._note(f"Logging started ({port}) - log file {path.name}", now, "success")
        if self._link.state is LinkState.CONNECTED:
            self._session.recorder.note(f"Serial link connected: {port}", now, "success")
        self._logging.set_logging(str(path))
        self._log_pill.set_tone("Logging", "success")
        self._banner.show_message(f"Logging to {path} (raw bytes: {raw_path_for(path).name}).", "success")

    def _stop_logging(self, status: str = "completed", reason: str | None = None) -> None:
        capture = self._session.capture
        if not capture.active:
            return
        path = capture.path
        self._flush_stream(clock.now())
        if not capture.active:  # the last write failed: _logging_failed has closed the session
            return
        now = clock.now()
        self._note("Logging stopped" + (f" ({reason})" if reason else ""), now)
        lines, bytes_written = capture.lines, capture.bytes
        capture.stop()
        self._logging.set_logging(None)
        self._log_pill.set_tone("Not logging", "neutral")
        report = self._finish_report(now, bytes_written)
        self._end_run(status, {"lines": lines, "bytes": bytes_written, "report": report.name if report else None,
                               **({"reason": reason} if reason else {})})
        if report is None:
            self._banner.show_message(f"Log saved: {path}", "info")
        else:
            self._banner.show_message(f"Log saved: {path}\nSession report: {report}", "success")

    def _end_run(self, status: str, summary: dict) -> None:
        run, self._run = self._run, None
        if run is None:
            return
        try:
            run.finish(status, summary)
        except OSError as exc:  # the drive went away: session.json can't be updated
            logger.error("Could not record the end of the session: %s", exc)

    def emergency_stop(self) -> None:
        """Logoff, shutdown or the console closed (another thread, ~5 s): close the files, record 'aborted'."""
        self._session.capture.stop()
        run, self._run = self._run, None
        if run is not None:
            run.abort("closed (logoff, shutdown or console window)")

    def _finish_report(self, now: datetime, bytes_written: int) -> Path | None:
        """Write the session report PDF next to the log; None if there is none or it failed."""
        recorder, self._session.recorder = self._session.recorder, None
        if recorder is None:
            return None
        path = report_path_for(recorder.log_path)
        try:
            return write_pdf(recorder.finish(now, self._session.decoder.stats, bytes_written), path)
        except OSError as exc:
            logger.exception("Session report failed")
            self._banner.show_message(f"Log saved, but the PDF report could not be written: {exc}", "danger")
            return None

    def _logging_failed(self, exc: OSError) -> None:
        """A write failed: the capture is stopped (capture.CaptureError). Shown in red, and the session is failed."""
        self._logging.set_logging(None)
        self._log_pill.set_tone("LOGGING FAILED", "danger")
        self._banner.show_message(f"LOGGING FAILED: {exc}", "danger")
        if self._run is not None:
            try:
                self._run.mark_failed(f"log write error: {exc}")
            except OSError as exc2:
                logger.error("Could not record the failure in session.json: %s", exc2)
        if self._session.recorder is not None:
            self._session.recorder.note(f"Logging failed: {exc}", clock.now(), "danger")
            self._finish_report(clock.now(), self._session.capture.bytes)
        self._end_run("failed", {"reason": f"log write error: {exc}", "lines": self._session.capture.lines,
                                 "bytes": self._session.capture.bytes})

    def _note(self, text: str, at: datetime, tone: str = "neutral") -> None:
        if self._session.recorder is not None:
            self._session.recorder.note(text, at, tone)
        try:
            self._session.capture.write_note(text, at)
        except OSError as exc:
            self._logging_failed(exc)

    # ---- replay ---------------------------------------------------------------

    def _open_replay(self) -> None:
        try:
            folder = rl_paths.data_root() / config.CODE
            start = str(folder if folder.is_dir() else Path.home())
        except DataRootNotSet:
            start = str(Path.home())
        chosen, _ = QFileDialog.getOpenFileName(self, "Replay a log", start, "Logs (*.log *.txt);;All files (*)")
        if chosen:
            self._start_replay(Path(chosen))

    def _start_replay(self, path: Path) -> None:
        if self._link.state is not LinkState.DISCONNECTED:
            self._banner.show_message("Disconnect the port before replaying a log.", "warning")
            return
        self._reset_view()
        try:
            count = self._replay.start(path)
        except OSError as exc:
            self._banner.show_message(f"Could not read {path}: {exc}", "danger")
            return
        self._replay_card.status.setText(f"Replaying {path.name} ({count:,} chunks)…")
        self._replay_card.bar.setRange(0, max(count, 1))
        self._replay_card.set_running(True)
        self._connection.set_busy_elsewhere(True)
        self._banner.hide()

    @Slot(int, int)
    def _on_replay_progress(self, played: int, total: int) -> None:
        self._replay_card.bar.setValue(played)

    @Slot()
    def _on_replay_finished(self) -> None:
        self._flush_stream(clock.now())
        stats = self._session.decoder.stats
        name = self._replay.path.name if self._replay.path else "log"
        unrecognised = self._session.messages.counts["other"]
        self._replay_card.status.setText(f"{name}: {stats.lines:,} lines, {stats.blocks:,} blocks, "
                                         f"{stats.malformed} malformed, {unrecognised} unrecognised.")
        self._replay_card.set_running(False, allowed=self._link.state is LinkState.DISCONNECTED)
        self._connection.set_busy_elsewhere(False)

    # ---- views ------------------------------------------------------------------

    def _reset_view(self) -> None:
        self._session.reset()
        self._live.clear()
        self._decoded.clear()
        self._dashboard.raw_log.clear()
        self._last_chart = 0.0

    @Slot()
    def _on_tick(self) -> None:
        now = clock.now()
        lines, blocks = self._session.take_updates()
        if lines:
            self._dashboard.raw_log.append(lines)
        stats = self._session.decoder.stats
        if blocks or lines:
            self._decoded.update_blocks(blocks, stats)
        self._live.apply(self._session.take_messages(), self._session.messages)
        telemetry = self._session.telemetry
        self._dashboard.refresh(telemetry, stats, now)
        if now.timestamp() - self._last_chart >= config.CHART_REFRESH_MS / 1000:
            self._last_chart = now.timestamp()
            self._dashboard.refresh_charts(telemetry, now)
        capture = self._session.capture
        self._logging.set_counts(capture.lines, capture.bytes, self._session.rx_bytes)
        self._refresh_live_state(now)

    def _refresh_live_state(self, now: datetime | None = None) -> None:
        now = now or clock.now()
        state = self._link.state
        tone = {LinkState.CONNECTED: "success", LinkState.LOST: "warning"}.get(state, "neutral")
        port = self._link.settings.summary if self._link.settings else ""
        self._link_pill.set_tone(f"{state.value}{' · ' + port if port else ''}", tone)

        last = self._session.telemetry.last_packet
        age = (now - last).total_seconds() if last else None
        if self._replay.running:
            text, tone, detail = "Replay", "info", "Replaying a saved log through the decoder."
        elif state is LinkState.CONNECTED and age is not None and age < config.STALE_AFTER_S:
            text, tone, detail = "Live", "success", f"{port} · last packet {age_text(age)}"
        elif state is LinkState.CONNECTED:
            text, tone = "Connected, no data", "warning"
            detail = (f"{port} · no packet for {age_text(age)} - check the baud rate and the device."
                      if age is not None else f"{port} · waiting for the first packet - check the baud rate if "
                                              "nothing arrives.")
        elif state is LinkState.LOST:
            text, tone, detail = "Device lost", "danger", "The port disappeared. Values below are the last received."
        elif last is not None:
            text, tone, detail = "Disconnected", "neutral", f"Showing the last received values ({age_text(age or 0)})."
        else:
            text, tone, detail = "No data", "neutral", "Connect a port or open a log to start."
        self._dashboard.set_live_state(text, tone, detail)
        stats = self._session.decoder.stats
        decoded = self._session.messages
        self._status.setText(f"RX {self._session.rx_bytes:,} bytes · {stats.lines:,} lines · "
                             f"{sum(decoded.counts.values()):,} messages · {decoded.severity_counts['error']} errors · "
                             f"{decoded.severity_counts['warning']} warnings · {decoded.counts['other']} unrecognised")

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt override
        self._tick.stop()
        self._replay.stop()
        if self._session.capture.active:
            self._stop_logging("aborted", "window closed")
        self._link.shutdown()
        super().closeEvent(event)
