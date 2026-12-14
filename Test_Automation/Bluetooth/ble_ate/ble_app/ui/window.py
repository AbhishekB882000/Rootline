"""BLE_APP window: the Engineer app's screens (ENGINEER_BLE_COMMANDS.md) over the existing BLE link.

Left: the 19 screens of the catalogue. Right: the selected screen's fields (GET frame, decoded
value, raw reply) with Read / Read all / Set, plus the screen's own tools (live polling, Wi-Fi
scan, alarm mask, log streams, reset and charge control, FOTA). Bottom: the request/reply log.
Opening the window sends nothing; without a charger it is an offline browser of the catalogue.
"""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...ble_controller import BleController
from ...command_function import settings as settings_module
from ...command_function.bridge import ServiceBridge
from ...command_function.service import Job, Outcome, Result
from ...command_function.ui.log_pane import LogPane
from ...models import ConnectionState, DeviceInfo
from ...ui.info_dialog import STATE_TONES
from ...ui.theme import TOKENS, mono_font
from ...ui.widgets import Banner, ToneLabel, fit_to_screen, make_button, muted_label
from .. import catalog as catalog_module, encode, jobs
from ..catalog import Catalog, CatalogError, Field, Screen
from .dialogs import DANGEROUS, MaskDialog, SetDialog

TITLE = "BLE_APP"
LIVE_POLL_TITLE = "Live poll"
_REFRESH_MS = 400
_COLS = ("Field", "Op/Sub", "GET frame", "Value", "Raw reply", "Result", "SET")
_TONE = {Result.OK: "success", Result.ECHO: "success", Result.VERIFY_PASS: "success", Result.REJECTED: "danger",
         Result.TIMEOUT: "danger", Result.VERIFY_FAIL: "danger", Result.ERROR: "danger"}


class ScreenPanel(QWidget):
    """One Engineer screen: its field table, buttons, extras and a details box."""

    def __init__(self, window: BleAppWindow, screen: Screen) -> None:
        super().__init__()
        self.window, self.screen = window, screen
        self.fields = list(screen.fields)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        title = QLabel(f"{screen.title}")
        title.setObjectName("CardTitle")
        head = QHBoxLayout()
        head.addWidget(title)
        head.addWidget(muted_label(f"Engineer view: {screen.source} · {len(self.fields)} field(s)"), 1)
        self.read_btn = make_button("Read selected", tooltip="GET the selected field(s)")
        self.read_btn.clicked.connect(self.read_selected)
        self.read_all_btn = make_button("Read all", "primary", "GET every field of this screen "
                                        "(not the Wi-Fi scan or the log streams)")
        self.read_all_btn.clicked.connect(self.read_all)
        self.set_btn = make_button("Set…", tooltip="Write the selected field")
        self.set_btn.clicked.connect(self.set_selected)
        for b in (self.read_btn, self.read_all_btn, self.set_btn):
            head.addWidget(b)
        lay.addLayout(head)
        self.extras = QHBoxLayout()
        lay.addLayout(self.extras)
        self.table = QTableWidget(len(self.fields), len(_COLS))
        self.table.setHorizontalHeaderLabels(list(_COLS))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.setWordWrap(False)
        header = self.table.horizontalHeader()
        for col in range(len(_COLS)):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)        # the value gets the room
        for col, width in ((2, 180), (4, 200)):                                # GET frame, raw reply: compact,
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)  # drag to widen
            header.resizeSection(col, width)
        self.table.setColumnHidden(6, True)          # SET kind: shown in the details box instead
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        mono = mono_font(12)
        for row, f in enumerate(self.fields):
            cells = (f.name, f.code_text, f.get_frame.hex(" ").upper() if f.get_frame else "—", "", "", "",
                     f.set_plan.kind if f.writable else "—")
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col in (1, 2, 4):
                    item.setFont(mono)
                item.setToolTip(self._tooltip(f))
                self.table.setItem(row, col, item)
        self.table.itemSelectionChanged.connect(self._show_details)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self.read_selected())
        split = QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(self.table)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setFont(mono)
        self.details.setPlaceholderText("Select a field to see its CSV row, the last reply and its decoding.")
        split.addWidget(self.details)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 1)
        lay.addWidget(split, 1)

    @staticmethod
    def _tooltip(f: Field) -> str:
        return "\n".join(x for x in (f"GET {f.csv_get or '—'}", f"SET {f.csv_set or '—'}",
                                     f"decode: {f.csv_decode}", f"source: {f.source}", f.notes) if x)

    # ---- selection / values -----------------------------------------------------------

    def selected_fields(self) -> list[Field]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self.fields[r] for r in rows]

    def select_field(self, f: Field) -> None:
        self.table.selectRow(self.fields.index(f))

    def refresh_values(self) -> None:
        for row, f in enumerate(self.fields):
            v = self.window.values.get(f.key)
            if v is None:
                continue
            value = v.text + ("" if v.confirmed else "  (?)")
            raw = v.rx.hex(" ").upper() if v.rx else ""
            for col, text in ((3, value), (4, raw), (5, v.result.value)):
                item = self.table.item(row, col)
                item.setText(text)
                if col in (3, 4):
                    item.setToolTip(text)                     # the full value / reply on hover
                if col == 5:
                    item.setForeground(QColor(TOKENS[_TONE[v.result]]))
        self._show_details()

    def _show_details(self) -> None:
        sel = self.selected_fields()
        if not sel:
            return
        f = sel[0]
        lines = [f"{f.name}   [{f.code_text}]   category {f.category}",
                 f"GET  {f.get_frame.hex(' ').upper() if f.get_frame else '— (no GET)'}   (CSV: {f.csv_get or '—'})",
                 f"SET  {f.csv_set or '—'}   -> {f.set_plan.kind}" + (f"  · {f.set_plan.note}" if f.set_plan.note else ""),
                 f"Decode: {f.csv_decode} · {f.source} · decoder '{f.decoder}'"]
        if f.notes:
            lines.append(f"Notes: {f.notes}")
        v = self.window.values.get(f.key)
        if v is not None:
            lines.append("")
            lines.append(f"Last {v.at:%H:%M:%S}: {v.result.value} · {v.text}" if v.at else f"{v.result.value} {v.text}")
            if v.rx:
                lines.append(f"RX   {v.rx.hex(' ').upper()}")
            lines.extend(v.details)
            if not v.confirmed:
                lines.append("(?) The md names this decoder without defining it: the value shown is the likely "
                             "reading; check it against the raw payload.")
        self.details.setPlainText("\n".join(lines))

    # ---- actions ---------------------------------------------------------------------

    def read_selected(self) -> None:
        fields = [f for f in self.selected_fields() if f.readable and f.sub is not None]
        if not fields:
            self.window.notify("Select a field with a GET (the Wi-Fi AP records are read by Scan).", "warning")
            return
        self.window.run(f"GET {fields[0].name}" if len(fields) == 1 else f"GET {len(fields)} fields",
                        jobs.job_read(self.window.service, fields))

    def read_all(self) -> None:
        fields = [f for f in self.fields if jobs.in_read_all(f)]
        if not fields:
            self.window.notify("Nothing on this screen is read by Read all; use the screen's own buttons.", "info")
            return
        self.window.run(f"Read all · {self.screen.title}", jobs.job_read(self.window.service, fields))

    def set_selected(self) -> None:
        sel = self.selected_fields()
        if len(sel) != 1 or not sel[0].writable:
            self.window.notify("Select one field that has a SET." + (f" {sel[0].set_plan.note}"
                               if len(sel) == 1 and sel[0].set_plan.note else ""), "warning")
            return
        self.window.open_set(sel[0])

    def set_enabled(self, can_send: bool, reason: str) -> None:
        for b in (self.read_btn, self.read_all_btn, self.set_btn):
            b.setEnabled(can_send)
            b.setToolTip("" if can_send else reason)


class BleAppWindow(QDialog):
    def __init__(self, controller: BleController, blocker: Callable[[], str], parent: QWidget | None = None,
                 open_update: Callable[[], None] | None = None,
                 open_update_no_ack: Callable[[], None] | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{TITLE} · Engineer BLE commands")
        fit_to_screen(self, 1480, 920)
        self.values: dict[str, jobs.Value] = {}
        self.panels: dict[str, ScreenPanel] = {}
        self._open_update, self._open_update_no_ack = open_update, open_update_no_ack
        self._send_widgets: list[QWidget] = []
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 16)
        root.setSpacing(10)
        try:
            self.catalog: Catalog = catalog_module.load()
        except CatalogError as exc:
            error = QLabel(str(exc))
            error.setWordWrap(True)
            root.addWidget(error)
            self.service = None
            return
        self.settings, warnings = settings_module.load()
        self.bridge = ServiceBridge(controller, jobs.EMPTY_REGISTRY, self.settings, blocker, self,
                                    service_class=jobs.EngineerService)
        self.service: jobs.EngineerService = self.bridge.service       # type: ignore[assignment]
        self.service.on_value = self._on_value

        row = QHBoxLayout()
        title = QLabel(TITLE)
        title.setObjectName("EmptyTitle")
        self._link_chip = ToneLabel("Chip", "DISCONNECTED", "neutral")
        self._state_label = muted_label()
        self._cancel = make_button("Cancel", "danger", "Stop the running request (or stop waiting for the reconnect)")
        self._cancel.clicked.connect(self._on_cancel)
        row.addWidget(title)
        row.addWidget(self._link_chip)
        row.addWidget(muted_label(f"{len(self.catalog.fields)} fields from {self.catalog.rows} catalogue rows · "
                                  "ENGINEER_BLE_COMMANDS.md"))
        row.addStretch(1)
        row.addWidget(self._state_label)
        self._read_everything = make_button("Read all screens", "primary",
                                            "GET every readable row of every screen in one run (not the Wi-Fi "
                                            "scan or the log streams); the tables fill in as replies arrive")
        self._read_everything.clicked.connect(self.read_all_screens)
        self._send_widgets.append(self._read_everything)
        row.addWidget(self._read_everything)
        row.addWidget(self._cancel)
        root.addLayout(row)
        self._banner = Banner()
        root.addWidget(self._banner)
        if warnings:
            self.notify(" ".join(warnings), "warning")

        self._nav = QListWidget()
        self._nav.setMinimumWidth(260)
        self._nav.setMaximumWidth(320)
        self._stack = QStackedWidget()
        for screen in self.catalog.screens:
            item = QListWidgetItem(f"{screen.title}  ({len(screen.fields)})")
            item.setData(Qt.ItemDataRole.UserRole, screen.id)
            self._nav.addItem(item)
            panel = ScreenPanel(self, screen)
            self._add_extras(panel)
            self.panels[screen.id] = panel
            self._stack.addWidget(panel)
        self._nav.currentRowChanged.connect(self._stack.setCurrentIndex)
        self._nav.setCurrentRow(0)
        top = QSplitter(Qt.Orientation.Horizontal)
        top.setChildrenCollapsible(False)
        top.addWidget(self._nav)
        top.addWidget(self._stack)
        top.setStretchFactor(1, 1)
        self.log = LogPane()
        self.log.snapshot.setText("Export values")
        self.log.snapshot.setToolTip("Save every value read so far as CSV")
        self.log.snapshot_requested.connect(self._export_values)
        body = QSplitter(Qt.Orientation.Vertical)
        body.setChildrenCollapsible(False)
        body.addWidget(top)
        body.addWidget(self.log)
        body.setStretchFactor(0, 3)
        body.setStretchFactor(1, 1)
        root.addWidget(body, 1)

        self._poll_timer = QTimer(self)
        self._poll_timer.setSingleShot(True)
        self._poll_timer.timeout.connect(self._poll_tick)
        self.bridge.logged.connect(self.log.append)
        self.bridge.finished.connect(self._on_finished)
        self.bridge.state_changed.connect(lambda _s: self._refresh())
        self.bridge.link_changed.connect(self._on_link)
        self._ticker = QTimer(self)
        self._ticker.setInterval(_REFRESH_MS)
        self._ticker.timeout.connect(self._refresh)
        self._refresh()

    # ---- screen extras --------------------------------------------------------------

    def _button(self, panel: ScreenPanel, text: str, slot: Callable[[], None], variant: str = "secondary",
                tip: str = "", sends: bool = True) -> None:
        b = make_button(text, variant, tip)
        b.clicked.connect(slot)
        panel.extras.addWidget(b)
        if sends:
            self._send_widgets.append(b)

    def _add_extras(self, panel: ScreenPanel) -> None:
        sid = panel.screen.id
        x = panel.extras
        if sid == "live_parameters":
            self.poll = QCheckBox("Poll continuously")
            self.poll.setToolTip("Repeat Read all of the live parameters (md section 5: Command_List burst)")
            self.poll.toggled.connect(self._on_poll_toggled)
            self.poll_interval = QSpinBox()
            self.poll_interval.setRange(1, 600)
            self.poll_interval.setValue(5)
            self.poll_interval.setSuffix(" s between polls")
            self.poll_label = muted_label("Not polling.")
            for w in (self.poll, self.poll_interval):
                x.addWidget(w)
            x.addWidget(self.poll_label, 1)
        elif sid == "wifi_scan":
            self._button(panel, "Scan Wi-Fi networks", self._wifi_scan, "primary",
                         "E2 00 start, poll E2 FF until state 2/3, then read AP 1..count (md section 9)")
            x.addWidget(muted_label("Needs FW 35.24.9.47 or later."))
            x.addStretch(1)
            self.scan_table = QTableWidget(0, 3)
            self.scan_table.setHorizontalHeaderLabels(["#", "SSID", "Raw record"])
            self.scan_table.verticalHeader().setVisible(False)
            self.scan_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            self.scan_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
            self.scan_table.setMaximumHeight(240)
            panel.layout().insertWidget(2, self.scan_table)
        elif sid == "alarm_settings":
            self._button(panel, "Alarm mask editor…", self._edit_masks, "primary",
                         "Tick alarm bits by name and write 50/00 and 50/10")
            x.addStretch(1)
        elif sid in ("alarm_logs", "session_logs"):
            x.addWidget(QLabel("Request D4..D7 (hex)"))
            edit = QLineEdit("00000000")
            edit.setMaximumWidth(120)
            edit.setToolTip("Record / page request sent in D4..D7 of the stream GET")
            x.addWidget(edit)
            panel.stream_request = edit                                    # type: ignore[attr-defined]
            self._button(panel, "Read stream", lambda p=panel: self._read_stream(p), "primary",
                         "GET the selected log stream (or the first) and show every frame in the details box")
            x.addStretch(1)
        elif sid == "home_control":
            self._button(panel, "Engineer reset…", lambda p=panel: self._fixed(p, 0x3B), "danger",
                         "10AC3b0101000000: the charger reboots, the app reconnects")
            x.addWidget(QLabel("Password"))
            self.password = QLineEdit()
            self.password.setPlaceholderText("1234567 or 0x0012D687")
            self.password.setMaximumWidth(180)
            x.addWidget(self.password)
            self._button(panel, "Start charge", lambda: self._charge(0), "primary", "10AC3C0101{pass}")
            self._button(panel, "Stop charge", lambda: self._charge(1), tip="10AC3C0110{pass}")
            x.addStretch(1)
        elif sid == "fota_ota":
            self._button(panel, "⇪ Open Software Update", lambda: self._open_update and self._open_update(),
                         tip="Firmware binary (ACK path)", sends=False)
            self._button(panel, "⇪ Open Software No Ack", lambda: self._open_update_no_ack and self._open_update_no_ack(),
                         tip="Firmware binary, no-ACK path (0x24)", sends=False)
            self._button(panel, "Send OTA ARM…", lambda p=panel: self._fixed(p, 0x41), "danger", "10AC410100000000")
            x.addStretch(1)

    def run(self, title: str, job: Job) -> bool:
        if self.service is None:
            job.close()
            return False
        if self.poll_active() and title != LIVE_POLL_TITLE and self.service.state == "busy" \
                and self.service.title == LIVE_POLL_TITLE:
            self.service.cancel()                       # a manual request wins over the background poll
        why = self.service.run(title, job)
        if why:
            self.notify(why, "warning")
            return False
        self._banner.hide()
        self._refresh()
        return True

    def notify(self, text: str, tone: str) -> None:
        self._banner.show_message(text, tone)

    def _confirm(self, title: str, frames: list[bytes], note: str = "") -> bool:
        box = QMessageBox(QMessageBox.Icon.Question, title,
                          "Send these frames?\n\n" + "\n".join(f.hex(" ").upper() for f in frames)
                          + (f"\n\n{note}" if note else ""),
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, self)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        return box.exec() == QMessageBox.StandardButton.Yes

    def open_set(self, f: Field) -> None:
        group: Field | None = None
        if f.parts:
            group = f
            writable = [p for p in f.parts if p.writable]
            if not writable:
                self.notify("This row has no SET.", "warning")
                return
            if len(writable) == 1:
                f = writable[0]
            else:
                from PySide6.QtWidgets import QInputDialog
                names = [f"{label}  ·  {p.name} ({p.code_text})" for label, p in zip(group.part_labels, group.parts)
                         if p.writable]
                choice, ok = QInputDialog.getItem(self, f"SET · {group.name}", "Which value do you want to write?",
                                                  names, 0, False)
                if not ok:
                    return
                f = writable[names.index(choice)]
        v = self.values.get(f.key)
        dialog = SetDialog(f, v.text if v else "", self)
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.frames:
            return
        if f.code in DANGEROUS and not self._confirm(f"SET {f.name}", dialog.frames, DANGEROUS[f.code]):
            return
        if group is not None:
            self.run(f"SET {f.name}", jobs.job_set_part(self.service, group, f, dialog.frames))
            return
        self.run(f"SET {f.name}", jobs.job_write(self.service, f, dialog.frames, dialog.verify.isChecked()))

    def all_fields(self, screen_id: str) -> list[Field]:
        """A screen's fields with group rows opened up into their parts."""
        return [x for f in self.panels[screen_id].fields for x in (f.parts or (f,))]

    def _field(self, code: int, category: str | None = None) -> Field:
        return next(f for f in self.catalog.fields if f.code == code and (category is None or f.category == category))

    def _fixed(self, panel: ScreenPanel, code: int) -> None:
        f = next(x for x in panel.fields if x.code == code)
        frames = encode.frames_for(f, "")
        if self._confirm(f.name, frames, DANGEROUS.get(code, "")):
            self.run(f"SET {f.name}", jobs.job_write(self.service, f, frames, verify=False))

    def _charge(self, which: int) -> None:
        f = self._field(0x3C, "home_control")
        try:
            frames = encode.frames_for(f, self.password.text(), which)
        except encode.EncodeError as exc:
            self.notify(str(exc), "danger")
            return
        self.run(f"{'Start' if which == 0 else 'Stop'} charge", jobs.job_write(self.service, f, frames, verify=False))

    def _wifi_scan(self) -> None:
        self.scan_table.setRowCount(0)
        self.run("Wi-Fi scan", jobs.job_wifi_scan(self.service, self.settings.wifi_scan_wait_ms / 1000))

    def _edit_masks(self) -> None:
        f0, f1 = (next(f for f in self.all_fields("alarm_settings") if f.code == 0x50 and f.sub == s)
                  for s in (0x00, 0x10))
        group = next(f for f in self.panels["alarm_settings"].fields if f0 in f.parts)
        masks = []
        for f in (f0, f1):
            v = self.values.get(f.key)
            masks.append(int.from_bytes(v.rx[4:8], "big") if v and v.rx and v.result.good else 0)
        if not all(f.key in self.values for f in (f0, f1)):
            self.notify("Tip: Read all on this screen first, so the editor starts from the charger's masks.", "info")
        dialog = MaskDialog((masks[0], masks[1]), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        low, high = dialog.masks()
        frames = [encode.frames_for(f0, f"{low:08X}"), encode.frames_for(f1, f"{high:08X}")]
        if self._confirm("Write alarm masks", frames[0] + frames[1]):
            self.run("SET alarm masks", jobs.job_then_read(
                self.service, jobs.job_write_many(self.service, [(f0, frames[0]), (f1, frames[1])], verify=False),
                group))

    def _read_stream(self, panel: ScreenPanel) -> None:
        streams = [f for f in panel.selected_fields() if f.decoder == "stream"] or \
                  [f for f in panel.fields if f.decoder == "stream"]
        try:
            request = encode.hex_payload(panel.stream_request.text())      # type: ignore[attr-defined]
        except encode.EncodeError as exc:
            self.notify(str(exc), "danger")
            return
        f = streams[0]
        panel.select_field(f)
        self.run(f"Stream {f.name}", jobs.job_stream(self.service, f, request))

    # ---- live polling -----------------------------------------------------------------

    def poll_active(self) -> bool:
        return hasattr(self, "poll") and self.poll.isChecked()

    def _on_poll_toggled(self, on: bool) -> None:
        if on:
            self._poll_tick()
        else:
            self._poll_timer.stop()
            if self.service.state == "busy" and self.service.title == LIVE_POLL_TITLE:
                self.service.cancel()
            self.poll_label.setText("Not polling.")

    def _poll_tick(self) -> None:
        if not self.poll_active():
            return
        if not self.service.connected or self.service.blocker_text():
            self.poll_label.setText(f"Waiting: {self.service.blocker_text() or 'not connected'}")
            self._poll_timer.start(self.poll_interval.value() * 1000)
            return
        fields = [f for f in self.panels["live_parameters"].fields if jobs.in_read_all(f)]
        self._poll_started = self.service.now()
        self.service.run(LIVE_POLL_TITLE, jobs.job_read(self.service, fields))

    # ---- results ----------------------------------------------------------------------

    def _on_value(self, key: str, value: jobs.Value) -> None:
        self.values[key] = value
        screen = key.split(":", 1)[0]
        panel = self.panels.get(screen)
        if panel is not None:
            panel.refresh_values()

    @Slot(object)
    def _on_finished(self, outcome: Outcome) -> None:
        data = outcome.data
        if isinstance(data, dict):
            self.values.update({k: v for k, v in data.items() if isinstance(v, jobs.Value)})
            for panel in self.panels.values():
                panel.refresh_values()
        elif isinstance(data, list) and outcome.title == "Wi-Fi scan":
            self.scan_table.setRowCount(len(data))
            for r, ap in enumerate(data):
                for c, text in enumerate((str(ap.index), ap.ssid, ap.rx.hex(" ").upper())):
                    self.scan_table.setItem(r, c, QTableWidgetItem(text))
        if outcome.title == LIVE_POLL_TITLE:
            took = self.service.now() - getattr(self, "_poll_started", self.service.now())
            self.poll_label.setText(f"Last poll: {outcome.text} in {took:.1f} s")
            if self.poll_active():
                self._poll_timer.start(self.poll_interval.value() * 1000)
        elif outcome.title.startswith("Stream "):
            value = next(iter(data.values()), None) if isinstance(data, dict) else None
            if value is not None:
                panel = self.panels["alarm_logs" if "alarm" in outcome.title.lower() else "session_logs"]
                panel.details.setPlainText("\n".join((f"{outcome.title}: {value.text}", *value.details)))
        good = outcome.result in (Result.OK, Result.ECHO, Result.VERIFY_PASS)
        if outcome.title != LIVE_POLL_TITLE or (not good and "Cancelled" not in outcome.text):
            self.notify(f"{outcome.title}: {outcome.text}", "success" if good else "danger")
        self._refresh()

    def _export_values(self) -> None:
        if not self.values:
            self.notify("Nothing read yet.", "info")
            return
        import csv

        from ... import rootline
        by_key = {f.key: f for f in self.catalog.fields}
        values = dict(self.values)

        def write(path) -> None:
            # A file reserved by naming.unique in a new session folder: appended to, never overwritten.
            with open(path, "a", newline="", encoding="utf-8") as handle:
                w = csv.writer(handle)
                w.writerow(["time", "screen", "field", "opcode/sub", "value", "confirmed", "result", "rx"])
                for key, v in values.items():
                    f = by_key.get(key)
                    w.writerow([v.at.isoformat(timespec="seconds") if v.at else "", f.category if f else "",
                                f.name if f else key, f.code_text if f else "", v.text, v.confirmed,
                                v.result.value, v.rx.hex(" ").upper() if v.rx else ""])

        # An export is a short Rootline session of its own [A3-006].
        try:
            path = rootline.export_into_session(self, rootline.device_label(name=self.windowTitle()),
                                                "ble_app_values", ".csv", write, {"values": len(values)})
        except OSError as exc:
            self.notify(f"Values not saved: {exc}", "danger")
            return
        if path is None:
            self.notify("Values not saved: no Rootline data folder.", "danger")
            return
        self.notify(f"{len(values)} value(s) saved to {path}", "success")

    # ---- window state ------------------------------------------------------------------

    def open_window(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        if self.service is not None:
            self._ticker.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().hideEvent(event)
        if self.service is not None:
            self._ticker.stop()
            if self.poll_active():
                self.poll.setChecked(False)          # never poll behind a closed window

    def set_connection(self, state: ConnectionState, device: DeviceInfo | None) -> None:
        if self.service is None:
            return
        label = f"{state.value.upper()}  ·  {device.display_name}" if device else state.value.upper()
        self._link_chip.set_tone(label, STATE_TONES[state])

    def _on_link(self, connected: bool) -> None:
        if not connected and self.poll_active():
            self.poll_label.setText("Link lost: polling resumes when the charger reconnects.")
        self._refresh()

    READ_ALL_TITLE = "Read all screens"

    def read_all_screens(self) -> None:
        fields = [f for screen in self.catalog.screens for f in self.panels[screen.id].fields if jobs.in_read_all(f)]
        frames = sum(len(f.get_frames) for f in fields)
        if self.run(self.READ_ALL_TITLE, jobs.job_read(self.service, fields)):
            self.notify(f"Reading {len(fields)} rows on {len(self.catalog.screens)} screens ({frames} GETs)… "
                        "Cancel stops it; values read so far are kept.", "info")

    def _on_cancel(self) -> None:
        if self.service is not None:
            self.service.cancel()

    def _refresh(self) -> None:
        service = self.service
        if service is None:
            return
        connected = service.connected
        blocked = service.blocker_text() if connected else ""
        if service.state == "busy" and service.title == LIVE_POLL_TITLE:
            blocked = ""                              # a manual request pre-empts the background poll (run())
        can_send = connected and not blocked
        reason = blocked or "Not connected: connect to a charger first (the catalogue can still be browsed)."
        for panel in self.panels.values():
            panel.set_enabled(can_send, reason)
        for w in self._send_widgets:
            w.setEnabled(can_send)
        self._cancel.setEnabled(service.state != "idle")
        if service.state == "waiting_reconnect":
            self._state_label.setText("Waiting for the charger to reboot and reconnect…")
        elif service.state == "busy":
            self._state_label.setText(f"Running: {service.title}")
        else:
            self._state_label.setText("Ready" if connected else "Offline: browse only")
