"""All Command Test tab: send every command one by one, then show the result of each."""
from __future__ import annotations

from typing import Protocol

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from rootline_common import timeutil

from ... import rootline
from ...ui.theme import TOKENS, mono_font
from ...ui.widgets import ToneLabel, make_button, muted_label
from .. import all_test, operations
from ..all_test import ItemResult, Options, TestItem, Verdict
from ..registry import Registry
from ..service import CommandService, Outcome
from .detail_panel import _status

COLUMNS = ("#", "command", "name", "test", "verdict", "value / detail", "TX", "RX", "ms")
_VERDICT_COL, _DETAIL_COL = 4, 5
_CHIP_TONES = {"success": "success", "danger": "danger", "warning": "warning", "muted": "neutral"}


class Runner(Protocol):
    registry: Registry
    service: CommandService

    def device_text(self) -> str: ...


class AllTestPanel(QWidget):
    def __init__(self, runner: Runner, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._runner = runner
        self._items: list[TestItem] = []
        self._results: dict[int, ItemResult] = {}
        self._report: all_test.Report | None = None
        self._running = False
        self._can_send = False
        self._reason = ""
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 8, 4)
        lay.setSpacing(8)
        intro = muted_label(
            "Sends every command in the sheet one by one and shows the result of each, to check the charger's "
            "BLE command implementation. GETs read values only. SET write-back reads a value, writes the same "
            "value and reads it again, so the configuration does not change. Actions, reboots, commands the sheet "
            "asks to confirm and multi-frame text are never sent; they are listed as NOT RUN with the reason.")
        intro.setWordWrap(True)
        lay.addWidget(intro)

        opts = QHBoxLayout()
        self._undefined = QCheckBox("GET commands with undefined access")
        self._undefined.setChecked(True)
        self._undefined.setToolTip("The sheet doesn't say whether these can be read. A rejection is shown as "
                                   "NOT SUPPORTED, not as a failure.")
        self._other = QCheckBox("Other-model commands (GET)")
        self._other.setToolTip("Commands documented for other charger models only. A rejection is NOT SUPPORTED.")
        self._write_back = QCheckBox("SET write-back")
        self._write_back.setToolTip("For plain stored values only: GET, SET the same value, GET again. "
                                    "PASS when the charger accepts it and reads back the same bytes.")
        for box in (self._undefined, self._other, self._write_back):
            box.toggled.connect(lambda _c: self._rebuild())
            opts.addWidget(box)
        opts.addStretch(1)
        opts.addWidget(QLabel("Stop after"))
        self._max_silent = QSpinBox()
        self._max_silent.setRange(0, 100)
        self._max_silent.setValue(all_test.DEFAULT_MAX_SILENT)
        self._max_silent.setSuffix(" silent")
        self._max_silent.setToolTip("Stop when this many tests in a row get no reply (0 = never stop)")
        opts.addWidget(self._max_silent)
        lay.addLayout(opts)

        actions = QHBoxLayout()
        self._start = make_button("Start test", "primary")
        self._start.clicked.connect(self._on_start)
        self._stop = make_button("Stop", "danger", "Stop after the frame in flight")
        self._stop.clicked.connect(self._on_stop)
        self._stop.setVisible(False)
        self._problems = QCheckBox("Problems only")
        self._problems.setToolTip("Show only FAIL, REJECTED and NOT SUPPORTED rows")
        self._problems.toggled.connect(lambda _c: self._apply_filter())
        self._save = make_button("Open report folder", tooltip="The run's session folder: the CSV report, a "
                                                               "JSON with the summary, session.json")
        self._save.clicked.connect(self._on_save)
        self._session = None          # the Rootline session of the current / last run
        self._save.setEnabled(False)
        self._verdict = ToneLabel("Chip", "NOT RUN", "neutral")
        for widget in (self._start, self._stop, self._verdict):
            actions.addWidget(widget)
        self._plan_label = muted_label()
        actions.addWidget(self._plan_label, 1)
        actions.addWidget(self._problems)
        actions.addWidget(self._save)
        lay.addLayout(actions)

        self._progress = QProgressBar()
        self._progress.setTextVisible(True)
        self._progress.setVisible(False)
        lay.addWidget(self._progress)
        self._status = _status("", "info")
        self._status.setVisible(False)
        lay.addWidget(self._status)

        self._table = QTableWidget(0, len(COLUMNS))
        self._table.setHorizontalHeaderLabels(list(COLUMNS))
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.verticalHeader().setVisible(False)
        self._table.verticalHeader().setDefaultSectionSize(22)
        self._table.setWordWrap(False)
        header = self._table.horizontalHeader()
        for col in range(len(COLUMNS)):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(_DETAIL_COL, QHeaderView.ResizeMode.Stretch)
        for col, width in ((0, 40), (1, 110), (2, 190), (3, 150), (4, 105), (6, 150), (7, 150), (8, 55)):
            self._table.setColumnWidth(col, width)
        lay.addWidget(self._table, 1)
        self._rebuild()

    # ---- plan ---------------------------------------------------------------------

    def options(self) -> Options:
        return Options(self._undefined.isChecked(), self._other.isChecked(), self._write_back.isChecked())

    def _rebuild(self) -> None:
        if self._running:
            return
        self._items = all_test.plan(self._runner.registry, self.options())
        self._results = {}
        self._report = None
        self._save.setEnabled(False)
        self._verdict.set_tone("NOT RUN", "neutral")
        self._status.setVisible(False)
        self._table.setRowCount(len(self._items))
        mono = mono_font(11)
        for row, item in enumerate(self._items):
            c = item.command
            values = (str(item.index + 1), c.id, c.name, item.test, "-" if item.runs else Verdict.NOT_RUN.value,
                      "" if item.runs else item.reason, "", "", "")
            for col, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                if col in (6, 7):
                    cell.setFont(mono)
                if col == _VERDICT_COL and not item.runs:
                    cell.setForeground(QColor(TOKENS["muted"]))
                self._table.setItem(row, col, cell)
        self._update_plan_label()
        self._apply_filter()

    def _update_plan_label(self) -> None:
        gets = sum(1 for i in self._items if i.kind == "GET")
        sets = sum(1 for i in self._items if i.kind == "SET")
        skipped = sum(1 for i in self._items if not i.runs)
        commands = len({i.command.id for i in self._items})
        self._plan_label.setText(f"{commands} commands: {gets} GET test(s), {sets} SET write-back(s), "
                                 f"{skipped} not sent")

    @property
    def items(self) -> list[TestItem]:
        return list(self._items)

    @property
    def results(self) -> list[ItemResult]:
        return [self._results[i.index] for i in self._items if i.index in self._results]

    # ---- context from the window ----------------------------------------------------------

    def set_context(self, can_send: bool, reason: str) -> None:
        self._can_send, self._reason = can_send, reason
        self._start.setEnabled(can_send and not self._running)
        self._start.setToolTip("" if can_send else reason)
        for box in (self._undefined, self._other, self._write_back):
            box.setEnabled(not self._running)

    # ---- running --------------------------------------------------------------------------

    def _on_start(self) -> None:
        runnable = [i for i in self._items if i.runs]
        if not runnable:
            self._show_status("Nothing to send with these options.", "warning")
            return
        frames = sum(len(operations.ascii_get_subs(i.command)) or 1 for i in runnable if i.kind == "GET")
        frames += 3 * sum(1 for i in runnable if i.kind == "SET")
        if not self._confirm(runnable, frames):
            return
        self._rebuild()
        # Each run is a Rootline session [A3-001]: no data folder, no run (nothing is sent).
        session = rootline.start_session(self, rootline.device_label(name=self._runner.device_text()),
                                         {"test": all_test.TITLE, "tests": len(runnable)})
        if session is None:
            self._show_status("Not started: no Rootline data folder (every run is saved there).", "danger")
            return
        self._session = session
        service = self._runner.service
        self._report = all_test.Report([], self._runner.device_text(), options=self.options())
        error = service.run(all_test.TITLE, all_test.job(service, self._items, self._on_result,
                                                         self._max_silent.value()))
        if error:
            self._report = None
            rootline.end_session(session, "failed", reason=error)
            self._show_status(error, "danger")
            return
        self._running = True
        self._progress.setRange(0, len(runnable))
        self._progress.setValue(0)
        self._progress.setFormat(f"%v of {len(runnable)} tests")
        self._progress.setVisible(True)
        self._stop.setVisible(True)
        self._verdict.set_tone("RUNNING", "info")
        self._show_status(f"Sending about {frames} frame(s), one at a time…", "info")
        self.set_context(self._can_send, self._reason)

    def _confirm(self, runnable: list[TestItem], frames: int) -> bool:
        sets = [i for i in runnable if i.kind == "SET"]
        box = QMessageBox(self)
        box.setWindowTitle(all_test.TITLE)
        box.setIcon(QMessageBox.Icon.Warning if sets else QMessageBox.Icon.Question)
        box.setText(f"Send {len(runnable)} test(s), about {frames} frame(s), to the charger one by one?")
        text = ["GETs only read values."]
        if sets:
            text.append(f"{len(sets)} SET write-back(s): each value is read, written back unchanged and read "
                        "again. If a GET and its SET don't use the same data layout, the value written could "
                        "differ from the original: check the list below.")
        text.append("Nothing else can be sent from this window or the terminal until the test ends.")
        box.setInformativeText("\n\n".join(text))
        if sets:
            box.setDetailedText("\n".join(f"{i.command.id}  {i.command.name}  {i.test}" for i in sets))
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.Yes if not sets else QMessageBox.StandardButton.No)
        box.button(QMessageBox.StandardButton.Yes).setText("Start")
        return box.exec() == QMessageBox.StandardButton.Yes

    def _on_result(self, result: ItemResult) -> None:
        self._results[result.item.index] = result
        row = result.item.index
        tone = TOKENS[result.verdict.tone]
        detail = " · ".join(x for x in (result.value, result.detail) if x)
        for col, value in ((_VERDICT_COL, result.verdict.value), (_DETAIL_COL, detail),
                           (6, " | ".join(result.tx)), (7, " | ".join(result.rx)),
                           (8, "" if result.ms is None else f"{result.ms:g}")):
            cell = self._table.item(row, col)
            cell.setText(value)
            cell.setToolTip(value)
            if col == _VERDICT_COL:
                cell.setForeground(QColor(tone))
        self._table.setRowHidden(row, self._hidden(row))
        if not self._problems.isChecked():
            self._table.scrollToItem(self._table.item(row, 0), QAbstractItemView.ScrollHint.EnsureVisible)
        self._progress.setValue(self._progress.value() + 1)
        bad = sum(1 for r in self._results.values() if r.verdict in (Verdict.FAIL, Verdict.REJECTED))
        self._verdict.set_tone(f"RUNNING · {bad} problem(s)" if bad else "RUNNING", "danger" if bad else "info")

    def _on_stop(self) -> None:
        self._runner.service.cancel()

    def show_outcome(self, outcome: Outcome) -> None:
        if outcome.title != all_test.TITLE or not self._running:
            return
        self._running = False
        self._stop.setVisible(False)
        self._progress.setVisible(False)
        for item in self._items:                         # never reached: stopped, cancelled or link lost
            if item.runs and item.index not in self._results:
                self._results[item.index] = ItemResult(item, Verdict.STOPPED, "", "Not reached.")
                cell = self._table.item(item.index, _VERDICT_COL)
                cell.setText(Verdict.STOPPED.value)
                cell.setForeground(QColor(TOKENS["muted"]))
        sent = [r for r in self._results.values() if r.item.runs]
        verdict = all_test.overall_verdict(sent)
        per_command = all_test.commands_summary(sent)
        commands = ", ".join(f"{n} {k}" for k, n in per_command.items() if n)
        self._verdict.set_tone(verdict.value, _CHIP_TONES[verdict.tone])
        text = f"{outcome.text}" if outcome.text.startswith(verdict.value) else f"{verdict.value}. {outcome.text}"
        self._show_status(f"{text}  Commands: {commands}.", "success" if verdict is Verdict.PASS else
                          "danger" if verdict is Verdict.FAIL else "warning")
        if self._report is not None:
            self._report.results = self._all_results()
            self._report.finished = timeutil.now()
            self._report.end_text = outcome.text
            self._save_report(verdict)
        self._problems.setChecked(verdict is Verdict.FAIL)
        self._apply_filter()
        self.set_context(self._can_send, self._reason)

    def _all_results(self) -> list[ItemResult]:
        return [self._results.get(i.index) or ItemResult(i, Verdict.NOT_RUN) for i in self._items]

    # ---- view -----------------------------------------------------------------------------

    def _hidden(self, row: int) -> bool:
        if not self._problems.isChecked():
            return False
        result = self._results.get(row)
        return result is None or result.verdict not in (Verdict.FAIL, Verdict.REJECTED, Verdict.NOT_SUPPORTED)

    def _apply_filter(self) -> None:
        for row in range(self._table.rowCount()):
            self._table.setRowHidden(row, self._hidden(row))

    def _show_status(self, text: str, tone: str) -> None:
        self._status.setText(text)
        self._status.setProperty("tone", tone)
        self._status.setVisible(True)
        self._status.style().unpolish(self._status)
        self._status.style().polish(self._status)

    def _save_report(self, verdict: Verdict) -> None:
        """The report goes into the run's session folder; then the session ends (a stopped run is
        aborted; FAIL is a result, so the session is completed; a report not written: failed)."""
        session = self._session
        if session is None or self._report is None:
            return
        path = None
        try:
            path = rootline.session_file(session, "all_command_test", ".csv")
            json_path = self._report.save(path)
        except OSError as exc:
            rootline.end_session(session, "failed", reason=f"report not written: {exc}")
            self._show_status(f"Report not saved: {exc}", "danger")
            return
        status = "aborted" if verdict is Verdict.STOPPED else "completed"
        rootline.end_session(session, status, {"verdict": verdict.value, "report": path.name},
                             reason="stopped by the operator")
        self._save.setEnabled(True)
        self._show_status(f"{self._status.text()}  Report: {path} and {json_path.name}",
                          "success" if verdict is Verdict.PASS else
                          "danger" if verdict is Verdict.FAIL else "warning")
        self._status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

    def _on_save(self) -> None:
        if self._session is None:
            return
        try:
            rootline.open_folder(self._session.dir)
        except OSError as exc:
            self._show_status(f"Could not open the folder: {exc}", "danger")
