"""Temperature Monitoring Dashboard: KPI cards, trends, RTOS heap, firmware diagnostics, raw log."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .. import config, params
from ..decode.blocks import Block, DecodeStats, Field
from ..params import Flag, Param, Source
from ..telemetry import Telemetry
from .derating import DeratingCard
from .format import age_text
from .ntc_slope import NtcSlopeCard
from .raw_log import RawLogPanel
from .trend_chart import TrendChart
from .widgets import Card, ToneLabel, field_label, make_button, muted_label, set_flag

FRESH_S = 1.5  # a value updated this recently is highlighted
KPI_COLUMNS = 3


def resolve(telemetry: Telemetry, sources: tuple[Source, ...]) -> tuple[Field, Source, Block] | None:
    """The first source that has a value; a source sending "no value" (xx.xx) only if none does."""
    unavailable = None
    for source in sources:
        block = telemetry.blocks.get(source.block)
        if block is not None and source.key in block.fields:
            found = block.fields[source.key], source, block
            if not found[0].unavailable:
                return found
            unavailable = unavailable or found
    return unavailable


def format_value(f: Field, decimals: int) -> str:
    if f.unavailable:
        return "n/a"
    return f"{f.number:.{decimals}f}" if f.number is not None else f.raw


class KpiCard(QFrame):
    def __init__(self, param: Param, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Kpi")
        self._param = param
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(2)
        layout.addWidget(field_label(param.label.upper(), "KpiLabel"))
        row = QHBoxLayout()
        row.setSpacing(6)
        self._value = field_label("—", "KpiValue")
        row.addWidget(self._value)
        if param.unit:
            row.addWidget(field_label(param.unit, "KpiUnit"), 0, Qt.AlignmentFlag.AlignBottom)
        row.addStretch(1)
        layout.addLayout(row)
        self._source = field_label(f"from {param.primary.label}", "KpiSource")
        layout.addWidget(self._source)

    def refresh(self, telemetry: Telemetry, now: datetime) -> None:
        found = resolve(telemetry, self._param.sources)
        if found is None:
            self._value.setText("—")
            set_flag(self, "fresh", False)
            set_flag(self, "stale", False)
            set_flag(self, "na", False)
            return
        f, source, block = found
        self._value.setText(format_value(f, self._param.decimals))
        set_flag(self, "na", f.unavailable)
        age = (now - block.received).total_seconds()
        note = "" if source == self._param.primary else "  (fallback)"
        sent = f" · sent {f.raw}" if f.unavailable else ""
        self._source.setText(f"from {source.label}{note}{sent} · {age_text(age)}")
        self.setToolTip(f"{source.label} = {f.raw}\nReceived {block.received.strftime('%H:%M:%S.%f')[:-3]}")
        set_flag(self, "fresh", age < FRESH_S)
        set_flag(self, "stale", age >= config.STALE_AFTER_S)


class HeapCard(Card):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("RTOS Memory", "[RTOS HEAP] block", parent)
        self._bar = QProgressBar()
        self._bar.setObjectName("HeapBar")
        self._bar.setRange(0, 1000)
        self._bar.setValue(0)
        self._bar.setFormat("No heap data yet")
        self.body.addWidget(self._bar)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(4)
        self._rows: dict[str, tuple[Source, QWidget]] = {}
        for row, (label, source) in enumerate((("Total Heap", params.HEAP_TOTAL), ("Used Heap", params.HEAP_USED),
                                               ("Free Heap", params.HEAP_FREE),
                                               ("Min Ever Free", params.HEAP_MIN_FREE))):
            grid.addWidget(field_label(label, "FieldKey"), row, 0)
            value = field_label("—", "FieldValue")
            value.setAlignment(Qt.AlignmentFlag.AlignRight)
            grid.addWidget(value, row, 1)
            self._rows[label] = (source, value)
        self.body.addLayout(grid)
        self._updated = muted_label("")
        self.body.addWidget(self._updated)

    def refresh(self, telemetry: Telemetry, now: datetime) -> None:
        for source, label in self._rows.values():
            f = telemetry.field(source.block, source.key)
            # KB truncated like the firmware prints it (155272 bytes -> 151 KB).
            label.setText(f"{int(f.number):,} B  ({int(f.number) // 1024:,} KB)" if f and f.number is not None else "—")
        total = telemetry.field(params.HEAP_TOTAL.block, params.HEAP_TOTAL.key)
        used = telemetry.field(params.HEAP_USED.block, params.HEAP_USED.key)
        if total and used and total.number and used.number is not None:
            share = used.number / total.number
            self._bar.setValue(round(share * 1000))
            self._bar.setFormat(f"Used {share:.1%} of total")
        block = telemetry.blocks.get(params.HEAP_TOTAL.block)
        if block is not None:
            state = "complete" if block.complete else "; ".join(block.issues)
            self._updated.setText(f"Updated {age_text((now - block.received).total_seconds())} · {state}")


class DiagnosticsCard(Card):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Firmware Diagnostics", "Flags shown as sent: 1 / 0", parent)
        self._chips: list[tuple[Flag, ToneLabel]] = []
        for title, flags in (("Estimation status", params.ESTIMATION_FLAGS),
                             ("Calibration flags", params.CALIBRATION_FLAGS)):
            self.body.addWidget(field_label(title, "FieldKey"))
            grid = QGridLayout()
            grid.setSpacing(6)
            for index, flag in enumerate(flags):
                chip = ToneLabel("Chip", f"{flag.label}  —")
                chip.setToolTip(flag.source.label)
                grid.addWidget(chip, index // 3, index % 3)
                self._chips.append((flag, chip))
            self.body.addLayout(grid)

        self.body.addWidget(field_label("Packet timestamp", "FieldKey"))
        times = QGridLayout()
        times.setHorizontalSpacing(16)
        times.setVerticalSpacing(4)
        self._device_time = field_label("—", "FieldValue")
        self._host_time = field_label("—", "FieldValue")
        self._counts = muted_label("")
        times.addWidget(muted_label("Device (Calendar)"), 0, 0)
        times.addWidget(self._device_time, 0, 1)
        times.addWidget(muted_label("Last packet (PC)"), 1, 0)
        times.addWidget(self._host_time, 1, 1)
        self.body.addLayout(times)
        self.body.addWidget(self._counts)

    def refresh(self, telemetry: Telemetry, stats: DecodeStats, now: datetime) -> None:
        for flag, chip in self._chips:
            f = telemetry.field(flag.source.block, flag.source.key)
            if f is None:
                chip.set_tone(f"{flag.label}  —", "neutral")
            else:
                # No documented meaning for 0/1, so 1 is only marked as "set", not good or bad.
                chip.set_tone(f"{flag.label}  {f.raw}", "accent" if f.number == 1 else "neutral")
        calendar = telemetry.blocks.get(params.DEVICE_TIME.block)
        if calendar is not None:
            text = (calendar.device_time.strftime("%d-%m-%Y %H:%M:%S.%f")[:-3] if calendar.device_time
                    else " ".join(f.raw for f in calendar.fields.values()))
            self._device_time.setText(text)
        if telemetry.last_packet is not None:
            age = (now - telemetry.last_packet).total_seconds()
            self._host_time.setText(f"{telemetry.last_packet:%H:%M:%S} ({age_text(age)})")
        self._counts.setText(f"{stats.blocks} blocks · {stats.continuations} rejoined · "
                             f"{stats.malformed} malformed · {stats.unknown} unrecognised lines")


class DashboardView(QScrollArea):
    pop_requested = Signal()  # open in its own window, or dock back when already popped out

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        page.setObjectName("Page")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 8, 4, 0)
        layout.setSpacing(12)

        strip = QHBoxLayout()
        self._live = ToneLabel("Chip", "No data", "neutral")
        self._live_detail = muted_label("Connect a port or open a log to start.")
        self.reset_button: QPushButton = make_button("Reset dashboard", "ghost",
                                                     "Clear decoded values and trends (the log file is kept)")
        self._pop = make_button("⧉  Pop out", "secondary", "Open the Temperature Dashboard in its own window")
        self._pop.clicked.connect(self.pop_requested)
        strip.addWidget(self._live)
        strip.addWidget(self._live_detail, 1)
        strip.addWidget(self.reset_button)
        strip.addWidget(self._pop)
        layout.addLayout(strip)

        kpis = QGridLayout()
        kpis.setSpacing(10)
        self._kpis = [KpiCard(p) for p in (*params.TEMPERATURES, *params.ELECTRICAL, *params.DERATE_KPIS)]
        for index, card in enumerate(self._kpis):
            kpis.addWidget(card, index // KPI_COLUMNS, index % KPI_COLUMNS)
        layout.addLayout(kpis)

        middle = QHBoxLayout()
        middle.setSpacing(12)
        self._temps = TrendChart("Temperature Trends", params.TEMPERATURES, "°C")
        side = QVBoxLayout()
        side.setSpacing(12)
        self._heap = HeapCard()
        self._diag = DiagnosticsCard()
        side.addWidget(self._heap)
        side.addWidget(self._diag)
        side.addStretch(1)
        middle.addWidget(self._temps, 3)
        middle.addLayout(side, 2)
        layout.addLayout(middle)

        lower = QHBoxLayout()
        lower.setSpacing(12)
        self._current = TrendChart("Current", (params.CURRENT, params.RATED, params.I_ALLOWED), "A")
        self._allowed = TrendChart("I_allowed", (params.I_ALLOWED,), "A")
        lower.addWidget(self._current, 1)
        lower.addWidget(self._allowed, 1)
        layout.addLayout(lower)

        slope = QHBoxLayout()
        slope.setSpacing(12)
        self._slope = NtcSlopeCard()
        # n counts readings (0-40), so it has its own axis or the slopes would look flat.
        self._slope_chart = TrendChart("NTC Slope Trend", (params.S5, params.S20, params.D30), "slope (°C/min)",
                                       (params.N,), "n (readings)")
        slope.addWidget(self._slope, 2)
        slope.addWidget(self._slope_chart, 3)
        layout.addLayout(slope)

        derate = QHBoxLayout()
        derate.setSpacing(12)
        self._derating = DeratingCard()
        self._derate_chart = TrendChart("Derate Tracking", params.DERATE_TRACKING, "track / pred / band")
        derate.addWidget(self._derating, 3)
        derate.addWidget(self._derate_chart, 2)
        layout.addLayout(derate)

        self.raw_log = RawLogPanel()
        self.raw_log.setMinimumHeight(260)
        layout.addWidget(self.raw_log)
        self.setWidget(page)

    def refresh(self, telemetry: Telemetry, stats: DecodeStats, now: datetime) -> None:
        """Cheap: called on every UI tick."""
        for card in self._kpis:
            card.refresh(telemetry, now)
        self._heap.refresh(telemetry, now)
        self._diag.refresh(telemetry, stats, now)
        self._derating.refresh(telemetry, now)
        self._slope.refresh(telemetry, now)

    def refresh_charts(self, telemetry: Telemetry, now: datetime) -> None:
        for chart in (self._temps, self._current, self._allowed, self._slope_chart, self._derate_chart):
            chart.refresh(telemetry, now)

    def apply_theme(self) -> None:
        for chart in (self._temps, self._current, self._allowed, self._slope_chart, self._derate_chart):
            chart.apply_theme()
        self._derating.apply_theme()
        self.raw_log.apply_theme()

    def set_popped_out(self, popped: bool) -> None:
        self._pop.setText("⇲  Dock" if popped else "⧉  Pop out")
        self._pop.setToolTip("Put the Temperature Dashboard back in the main window" if popped
                             else "Open the Temperature Dashboard in its own window")

    def set_live_state(self, text: str, tone: str, detail: str) -> None:
        self._live.set_tone(text, tone)
        self._live_detail.setText(detail)
