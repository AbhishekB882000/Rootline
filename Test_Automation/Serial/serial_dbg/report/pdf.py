"""Render a SessionReport as an A4 PDF (QPdfWriter + QPainter, no extra dependency).

Layout follows the EXICOM automation validation report: page header and footer, a title
band, summary table, statistic tiles, history tables, the complete event timeline, and a
final result page. The report is always printed light, whatever the app theme.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QMarginsF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPageSize, QPainter, QPdfWriter, QPen, QPolygonF

from .. import clock, config, params
from .recorder import Measure, SessionReport, duration_text

TITLE = "Serial Debug Dashboard"
HEADER_LEFT = "EXICOM Serial Debug Validation Report"
HEADER_RIGHT = "Temperature Monitoring Session"

C = {
    "teal": "#0fae98", "band": "#079669", "green": "#0a9a6a", "green_bg": "#e9fbf3",
    "orange": "#d97706", "orange_bg": "#fff4e5", "red": "#dc2626", "red_bg": "#fdecec",
    "info": "#1f5f99", "navy": "#1e3a5f", "teal_head": "#00b39b", "black": "#151515",
    "text": "#232a33", "grey": "#9aa3ad", "label": "#8a939d", "border": "#e1e6eb", "alt": "#f7f9fb",
}
TONE_COLOR = {"success": C["green"], "warning": C["orange"], "danger": C["red"], "info": C["info"],
              "neutral": C["text"]}
TONE_BG = {"success": C["green_bg"], "warning": C["orange_bg"], "danger": C["red_bg"]}
SERIES_COLORS = ("#0b8fa0", "#d97706", "#e0533d", "#7c5cd6", "#15965a")

MARGIN = 72.0
PAD = 8.0
FONTS = ["Arial", "Segoe UI", "Helvetica"]
MONO = ["Courier New", "Consolas"]


@dataclass(frozen=True)
class Col:
    title: str
    width: float  # fraction of the content width
    align: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft
    mono: bool = False


@dataclass(frozen=True)
class Cell:
    text: str
    color: str = C["text"]
    bold: bool = False


CellLike = str | Cell


def _font(px: float, bold: bool = False, mono: bool = False) -> QFont:
    font = QFont()
    font.setFamilies(MONO if mono else FONTS)
    font.setPixelSize(max(int(round(px)), 1))
    font.setBold(bold)
    return font


def _cell(value: CellLike) -> Cell:
    return value if isinstance(value, Cell) else Cell(value)


class _Doc:
    """Page cursor: flows content down the page and breaks pages, drawing header/footer."""

    def __init__(self, path: Path, generated: datetime) -> None:
        self.writer = QPdfWriter(str(path))
        self.writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
        self.writer.setResolution(96)
        self.writer.setPageMargins(QMarginsF(0, 0, 0, 0))
        self.writer.setTitle(f"{TITLE} - session report")
        self.writer.setCreator(config.APP_NAME)
        self.painter = QPainter()
        if not self.painter.begin(self.writer):
            raise OSError(f"Could not write {path} (is it open in another program?)")
        self.width = float(self.writer.width())
        self.height = float(self.writer.height())
        self.left, self.right = MARGIN, self.width - MARGIN
        self.content = self.right - self.left
        self.bottom = self.height - 64
        self.generated = generated
        self.page = 1
        self.y = 0.0
        self._decorate()

    # ---- pages ----------------------------------------------------------------------

    def _decorate(self) -> None:
        p = self.painter
        self.text(self.left, 30, self.content / 2, HEADER_LEFT, _font(11, True), C["teal"])
        self.text(self.left + self.content / 2, 30, self.content / 2, HEADER_RIGHT, _font(11), C["grey"],
                  Qt.AlignmentFlag.AlignRight)
        p.setPen(QPen(QColor(C["border"]), 1))
        p.drawLine(QPointF(self.left, 52), QPointF(self.right, 52))
        p.drawLine(QPointF(self.left, self.height - 46), QPointF(self.right, self.height - 46))
        self.text(self.left, self.height - 38, 200, f"Page {self.page}", _font(10), C["grey"])
        self.text(self.right - 300, self.height - 38, 300, f"Generated {self.generated:%Y-%m-%d %H:%M:%S}",
                  _font(10), C["grey"], Qt.AlignmentFlag.AlignRight)
        self.y = 76.0

    def new_page(self) -> None:
        self.writer.newPage()
        self.page += 1
        self._decorate()

    def ensure(self, height: float) -> None:
        if self.y + height > self.bottom:
            self.new_page()

    def finish(self) -> None:
        self.painter.end()

    # ---- primitives ---------------------------------------------------------------

    def measure(self, text: str, font: QFont, width: float) -> float:
        metrics = QFontMetricsF(font, self.writer)
        flags = int(Qt.TextFlag.TextWordWrap)
        return metrics.boundingRect(QRectF(0, 0, max(width, 1), 100000), flags, text).height()

    def text(self, x: float, y: float, width: float, text: str, font: QFont, color: str,
             align: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignLeft, height: float | None = None) -> float:
        h = height if height is not None else self.measure(text, font, width)
        self.painter.setFont(font)
        self.painter.setPen(QColor(color))
        flags = int(align) | int(Qt.TextFlag.TextWordWrap) | int(Qt.AlignmentFlag.AlignVCenter)
        self.painter.drawText(QRectF(x, y, width, h), flags, text)
        return h

    def fill(self, rect: QRectF, color: str, border: str | None = None) -> None:
        self.painter.setPen(QPen(QColor(border), 1) if border else Qt.PenStyle.NoPen)
        self.painter.setBrush(QColor(color))
        self.painter.drawRect(rect)
        self.painter.setBrush(Qt.BrushStyle.NoBrush)

    # ---- blocks -----------------------------------------------------------------------

    def band(self, title: str) -> None:
        self.fill(QRectF(0, self.y, self.width, 150), C["band"])
        self.text(0, self.y, self.width, title, _font(38, True), "#ffffff", Qt.AlignmentFlag.AlignHCenter, 150)
        self.y += 150 + 28

    def heading(self, title: str) -> None:
        self.ensure(90)
        self.y += 6
        self.text(self.left, self.y, self.content, title, _font(21, True), C["teal"], height=30)
        self.y += 36
        self.painter.setPen(QPen(QColor(C["border"]), 1))
        self.painter.drawLine(QPointF(self.left, self.y), QPointF(self.right, self.y))
        self.y += 14

    def subheading(self, title: str) -> None:
        self.ensure(60)
        self.y += 4
        self.text(self.left, self.y, self.content, title, _font(14, True), C["black"], height=20)
        self.y += 26

    def paragraph(self, text: str, px: float = 12, color: str = C["text"], bold: bool = False) -> None:
        font = _font(px, bold)
        height = self.measure(text, font, self.content)
        self.ensure(height + 6)
        self.text(self.left, self.y, self.content, text, font, color, height=height)
        self.y += height + 10

    def table(self, cols: Sequence[Col], rows: Sequence[Sequence[CellLike]], header_bg: str | None,
              font_px: float = 11, label_cols: Sequence[int] = (),
              row_bg: Callable[[int], str | None] | None = None) -> None:
        widths = [c.width * self.content for c in cols]
        header_font = _font(font_px, True)

        def header() -> None:
            if header_bg is None:
                return
            height = max(self.measure(c.title, header_font, w - 2 * PAD) for c, w in zip(cols, widths)) + 2 * PAD
            x = self.left
            self.fill(QRectF(self.left, self.y, self.content, height), header_bg)
            for col, w in zip(cols, widths):
                self.text(x + PAD, self.y, w - 2 * PAD, col.title, header_font, "#ffffff", col.align, height)
                x += w
            self.y += height

        self.ensure(80)
        header()
        pen = QPen(QColor(C["border"]), 1)
        for index, row in enumerate(rows):
            cells = [_cell(v) for v in row]
            fonts = [_font(font_px - (1 if col.mono else 0), cell.bold or i in label_cols, col.mono)
                     for i, (col, cell) in enumerate(zip(cols, cells))]
            height = max(self.measure(cell.text, f, w - 2 * PAD)
                         for cell, f, w in zip(cells, fonts, widths)) + 2 * PAD + 2
            if self.y + height > self.bottom:
                self.new_page()
                header()
            background = row_bg(index) if row_bg else None
            if background or index % 2:
                self.fill(QRectF(self.left, self.y, self.content, height), background or C["alt"])
            x = self.left
            for i, (col, cell, f, w) in enumerate(zip(cols, cells, fonts, widths)):
                color = C["label"] if i in label_cols and cell.color == C["text"] else cell.color
                self.text(x + PAD, self.y, w - 2 * PAD, cell.text, f, color, col.align, height)
                x += w
            self.painter.setPen(pen)
            self.painter.drawLine(QPointF(self.left, self.y + height), QPointF(self.right, self.y + height))
            x = self.left
            for w in widths[:-1]:
                x += w
                self.painter.drawLine(QPointF(x, self.y), QPointF(x, self.y + height))
            self.painter.drawLine(QPointF(self.left, self.y), QPointF(self.left, self.y + height))
            self.painter.drawLine(QPointF(self.right, self.y), QPointF(self.right, self.y + height))
            if index == 0 and header_bg is None:
                self.painter.drawLine(QPointF(self.left, self.y), QPointF(self.right, self.y))
            self.y += height
        self.y += 18

    def tiles(self, tiles: Sequence[tuple[str, str, str, str]]) -> None:
        """(label, value, value colour, background) boxes in one row."""
        height = 104.0
        self.ensure(height + 20)
        width = self.content / len(tiles)
        for index, (label, value, color, background) in enumerate(tiles):
            x = self.left + index * width
            self.fill(QRectF(x, self.y, width, height), background, C["border"])
            self.text(x + 4, self.y, width - 8, label, _font(11, True), C["label"], Qt.AlignmentFlag.AlignHCenter, 40)
            self.painter.setPen(QPen(QColor(C["border"]), 1))
            self.painter.drawLine(QPointF(x, self.y + 40), QPointF(x + width, self.y + 40))
            self.text(x + 4, self.y + 40, width - 8, value, _font(26, True), color, Qt.AlignmentFlag.AlignHCenter,
                      height - 40)
        self.y += height + 24

    def chart(self, title: str, series: Sequence[tuple[Measure, str]], unit: str,
              start: datetime, end: datetime, decimals: int = 1) -> None:
        drawn = [(m, color) for m, color in series if m.points]
        height = 214.0 if drawn else 70.0
        self.ensure(height + 30)
        self.subheading(title)
        frame = QRectF(self.left, self.y, self.content, height)
        self.fill(frame, "#ffffff", C["border"])
        if not drawn:
            self.text(self.left, self.y, self.content, "No readings in this session.", _font(12), C["grey"],
                      Qt.AlignmentFlag.AlignHCenter, height)
            self.y += height + 20
            return
        plot = QRectF(frame.left() + 58, frame.top() + 26, frame.width() - 76, frame.height() - 76)
        values = [v for m, _c in drawn for _t, v in m.points]
        low, high = min(values), max(values)
        span = high - low
        pad = span * 0.1 if span else max(abs(high) * 0.05, 0.5)
        low, high = low - pad, high + pad
        t0, t1 = start.timestamp(), max(end.timestamp(), start.timestamp() + 1)
        p = self.painter
        grid_pen = QPen(QColor("#edf0f3"), 1)
        for i in range(5):
            value = low + (high - low) * i / 4
            y = plot.bottom() - plot.height() * i / 4
            p.setPen(grid_pen)
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            self.text(frame.left() + 4, y - 8, 50, f"{value:.{decimals}f}", _font(9), C["grey"], Qt.AlignmentFlag.AlignRight,
                      16)
        fmt = "%H:%M" if t1 - t0 > 3600 else "%H:%M:%S"
        for i in range(5):
            at = t0 + (t1 - t0) * i / 4
            x = plot.left() + plot.width() * i / 4
            p.setPen(grid_pen)
            p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            self.text(x - 40, plot.bottom() + 4, 80, datetime.fromtimestamp(at).strftime(fmt), _font(9), C["grey"],
                      Qt.AlignmentFlag.AlignHCenter, 14)
        self.text(frame.left() + 4, frame.top() + 4, 50, unit, _font(9, True), C["grey"], Qt.AlignmentFlag.AlignRight,
                  12)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for measure, color in drawn:
            points = QPolygonF([QPointF(plot.left() + plot.width() * (at.timestamp() - t0) / (t1 - t0),
                                        plot.bottom() - plot.height() * (v - low) / (high - low))
                                for at, v in measure.points])
            p.setPen(QPen(QColor(color), 1.6))
            if len(points) == 1:
                p.setBrush(QColor(color))
                p.drawEllipse(points[0], 2.5, 2.5)
                p.setBrush(Qt.BrushStyle.NoBrush)
            else:
                p.drawPolyline(points)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        x = plot.left()
        for measure, color in drawn:
            label = f"{measure.param.label} ({measure.param.unit})" if measure.param.unit else measure.param.label
            self.fill(QRectF(x, frame.bottom() - 22, 10, 10), color)
            width = QFontMetricsF(_font(10), self.writer).horizontalAdvance(label) + 30
            self.text(x + 14, frame.bottom() - 27, width, label, _font(10, True), color, height=20)
            x += width
        self.y += height + 20


# ---- report -----------------------------------------------------------------------------

def report_path_for(log_path: Path) -> Path:
    return log_path.with_name(log_path.stem + config.REPORT_SUFFIX)


def write_pdf(report: SessionReport, path: Path, generated: datetime | None = None) -> Path:
    """Write the report; raises OSError when the file can't be written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = _Doc(path, generated or clock.now())
    try:
        _summary_page(doc, report)
        _measurements(doc, report)
        _history(doc, report)
        _timeline(doc, report)
        _final(doc, report)
    finally:
        doc.finish()
    return path


def _when(at: datetime | None) -> str:
    return f"{at:%Y-%m-%d %H:%M:%S}" if at else "—"


def _number(value: float | None, decimals: int) -> str:
    if value is None:
        return "—"
    return f"{value:,.0f}" if decimals == 0 else f"{value:.{decimals}f}"


def _bytes(count: int) -> str:
    for unit, size in (("MB", 1 << 20), ("KB", 1 << 10)):
        if count >= size:
            return f"{count / size:.1f} {unit}"
    return f"{count} B"


def _breakable(path: Path) -> str:
    """Let a long path wrap after its separators (zero-width spaces)."""
    return str(path).replace("\\", "\\​").replace("/", "/​")


def _measure(report: SessionReport, label: str) -> Measure:
    return next(m for m in report.measures if m.param.label == label)


def _description(r: SessionReport) -> str:
    blocks = ", ".join(f"{b.name} ×{b.count:,}" for b in r.blocks) or "none"
    parts = [
        f"The {TITLE} captured the charger's serial debug output on {r.port} from {_when(r.started)} to "
        f"{_when(r.ended)} ({duration_text(r.duration_s)}). {r.lines:,} lines ({_bytes(r.bytes_written)}) were "
        f"written to {r.log_path.name} and {r.stats.blocks:,} blocks were decoded ({blocks}).",
        f"The firmware reported {r.derate_count} derate and {r.recovery_count} recovery event(s)."
        if r.derates else "The firmware reported no TRACK_DERATE events.",
    ]
    link = ("The serial link stayed up for the whole session" if not r.interruptions
            else f"The serial link was lost {r.interruptions} time(s)")
    gaps = (f"no data gap of {config.STALE_AFTER_S:g} s or more was seen" if not r.gaps
            else f"{r.gaps} data gap(s) were seen, the longest {duration_text(r.longest_gap_s)}")
    parts.append(f"{link} and {gaps}.")
    ntc, peak = _measure(r, params.NTC.label), _measure(r, "Ttrk_f")
    if ntc.count and ntc.low and ntc.high:
        text = (f"NTC ranged from {ntc.low[1]:.2f} to {ntc.high[1]:.2f} °C (average {ntc.average:.2f} °C)")
        if peak.high:
            text += f"; Ttrk_f peaked at {peak.high[1]:.2f} °C at {peak.high[0]:%H:%M:%S}"
        parts.append(text + ".")
    return " ".join(parts)


def _summary_page(doc: _Doc, r: SessionReport) -> None:
    doc.band(TITLE)
    doc.heading("Session Summary")
    doc.paragraph(_description(r))
    result, tone = r.result
    device = (f"{r.device_first:%d-%m-%Y %H:%M:%S} → {r.device_last:%d-%m-%Y %H:%M:%S}"
              if r.device_first and r.device_last else "(no Calendar block)")
    rows: list[list[CellLike]] = [
        ["Tool", TITLE],
        ["Capture Result", Cell(result, TONE_COLOR[tone], True)],
        ["Start Time", _when(r.started)],
        ["End Time", _when(r.ended)],
        ["Total Duration", duration_text(r.duration_s)],
        ["Serial Port", r.port],
        ["Log File", _breakable(r.log_path)],
        ["Raw Bytes File", _breakable(r.raw_path)],
        ["Device Clock", device],
        ["First / Last Packet", f"{_when(r.first_data)} / {_when(r.last_data)}"],
    ]
    doc.table([Col("", 0.3), Col("", 0.7)], rows, None, 12, label_cols=(0,),
              row_bg=lambda i: TONE_BG.get(tone) if i == 1 else None)
    doc.subheading("Session Statistics")
    issues = r.interruptions + r.gaps + r.stats.malformed + r.incomplete_lines
    doc.tiles([
        ("Lines Logged", f"{r.lines:,}", C["black"], C["alt"]),
        ("Blocks Decoded", f"{r.stats.blocks:,}", C["green"], C["green_bg"]),
        ("Derate Events", str(r.derate_count), C["orange"] if r.derate_count else C["black"], C["alt"]),
        ("Recoveries", str(r.recovery_count), C["green"] if r.recovery_count else C["black"], C["alt"]),
        ("Capture Issues", str(issues), C["orange"] if issues else C["green"],
         C["orange_bg"] if issues else C["green_bg"]),
    ])


def _measurements(doc: _Doc, r: SessionReport) -> None:
    doc.new_page()
    doc.heading("Measurements")
    doc.paragraph("Values as decoded from the debug output, over the whole logging session. No thresholds are "
                  "defined for this firmware, so values are reported, not judged.", 11, C["label"])
    right = Qt.AlignmentFlag.AlignRight
    cols = [Col("Parameter", 0.18), Col("Unit", 0.08), Col("Samples", 0.1, right), Col("Min", 0.1, right),
            Col("At", 0.1), Col("Average", 0.1, right), Col("Max", 0.1, right), Col("At", 0.1), Col("Last", 0.14, right)]
    rows = []
    for m in r.measures:
        d = m.param.decimals
        rows.append([
            Cell(m.param.label, C["text"], True), m.param.unit or "—", f"{m.count:,}",
            _number(m.low[1] if m.low else None, d), f"{m.low[0]:%H:%M:%S}" if m.low else "—",
            _number(m.average, d), _number(m.high[1] if m.high else None, d),
            f"{m.high[0]:%H:%M:%S}" if m.high else "—", _number(m.last[1] if m.last else None, d),
        ])
    doc.table(cols, rows, C["teal_head"])
    temps = [(_measure(r, p.label), SERIES_COLORS[i]) for i, p in enumerate(params.TEMPERATURES)]
    doc.chart("Temperature Profile", temps, "°C", r.started, r.ended)
    currents = [(_measure(r, p.label), SERIES_COLORS[i])
                for i, p in enumerate((params.CURRENT, params.RATED, params.I_ALLOWED))]
    doc.chart("Current Profile", currents, "A", r.started, r.ended)
    slopes = [(_measure(r, p.label), SERIES_COLORS[i]) for i, p in enumerate((params.S5, params.S20, params.D30))]
    doc.chart("NTC Slope Profile", slopes, "°C/min", r.started, r.ended, decimals=3)


def _history(doc: _Doc, r: SessionReport) -> None:
    doc.new_page()
    doc.heading("Derate Event History")
    if not r.derates:
        doc.paragraph("No TRACK_DERATE events (DERATE / RECOVERY) were received in this session.", 12, C["label"])
    else:
        doc.paragraph("Every TRACK_DERATE line: DERATE lowers the current limit, RECOVERY raises it. "
                      "track / pred / band are shown as sent (no documented unit).", 11, C["label"])
        keys = [(label, key) for label, key, _unit in params.DERATE_COLUMNS]
        widths = {"band": 0.13, "I_allowed": 0.1, "ntc": 0.1, "I_RPH": 0.095, "Rated": 0.085}  # rest: 0.075
        cols = [Col("#", 0.04), Col("Time", 0.11, mono=True), Col("Event", 0.19),
                *[Col(label, widths.get(key, 0.075)) for label, key in keys]]
        rows = []
        for index, row in enumerate(r.derates, 1):
            tone = {"DERATE": "warning", "RECOVERY": "success"}.get(row.event, "info")
            rows.append([str(index), f"{row.at:%H:%M:%S}", Cell(f"{row.event} {row.step}", TONE_COLOR[tone], True),
                         *[row.values.get(key, "—") for _label, key in keys]])
        doc.table(cols, rows, C["navy"], 10)

    doc.heading("Firmware Flags")
    doc.paragraph("Estimator and calibration flags as sent (0 / 1); their meaning isn't documented, so only "
                  "changes are reported.", 11, C["label"])
    doc.table([Col("Flag", 0.26), Col("Source", 0.34), Col("First", 0.12), Col("Last", 0.12), Col("Changes", 0.16)],
              [[Cell(f.label, C["text"], True), f.source.label, f.first or "—", f.last or "—",
                Cell(str(f.changes), C["info"] if f.changes else C["text"], bool(f.changes))] for f in r.flags],
              C["navy"])

    doc.heading("Decoded Blocks")
    doc.paragraph(f"{r.stats.lines:,} lines decoded · {r.stats.blocks:,} blocks · {r.stats.continuations} cut lines "
                  f"rejoined · {r.stats.malformed} malformed · {r.stats.unknown} unrecognised lines.", 11, C["label"])
    doc.table([Col("Block", 0.34), Col("Count", 0.16, Qt.AlignmentFlag.AlignRight), Col("First Seen", 0.25),
               Col("Last Seen", 0.25)],
              [[Cell(b.name, C["text"], True), f"{b.count:,}", _when(b.first), _when(b.last)] for b in r.blocks]
              or [["(no blocks decoded)", "", "", ""]], C["navy"])


def _timeline(doc: _Doc, r: SessionReport) -> None:
    doc.new_page()
    doc.heading("Complete Event Timeline")
    multi_day = r.started.date() != r.ended.date()
    fmt = "%d-%m %H:%M:%S" if multi_day else "%H:%M:%S"
    rows = [[Cell(e.at.strftime(fmt), C["label"]),
             Cell(e.text, TONE_COLOR.get(e.tone, C["text"]), e.tone in ("success", "warning", "danger"))]
            for e in r.events]
    doc.table([Col("Time", 0.16 if multi_day else 0.12, mono=True), Col("Event", 0.88 if not multi_day else 0.84)],
              rows or [["", "(no events)"]], C["black"])
    if r.omitted_events:
        doc.paragraph(f"{r.omitted_events:,} further events are not listed (limit {config.REPORT_MAX_EVENTS:,}); "
                      f"the complete record is in {r.log_path.name}.", 11, C["orange"], True)


def _final(doc: _Doc, r: SessionReport) -> None:
    doc.new_page()
    doc.heading("Final Result")
    result, tone = r.result
    doc.ensure(80)
    doc.text(doc.left, doc.y, doc.content, result, _font(36, True), TONE_COLOR[tone], Qt.AlignmentFlag.AlignHCenter,
             60)
    doc.y += 70
    issues = r.issues
    doc.paragraph("Capture complete: the link stayed up, data arrived without gaps and every block decoded."
                  if not issues else "Capture issues: " + "; ".join(issues) + ".", 12,
                  TONE_COLOR["success" if not issues else "warning"], True)
    doc.subheading("Execution Summary")
    rows: list[list[CellLike]] = [
        ["Start Time", _when(r.started), "Lines Logged", f"{r.lines:,}"],
        ["End Time", _when(r.ended), "Blocks Decoded", Cell(f"{r.stats.blocks:,}", C["green"], True)],
        ["Total Time Taken", duration_text(r.duration_s), "Derate / Recovery", f"{r.derate_count} / {r.recovery_count}"],
        ["Serial Port", r.port, "Link Interruptions", str(r.interruptions)],
        ["Bytes Logged", _bytes(r.bytes_written), "Data Gaps", str(r.gaps)],
        ["Malformed Blocks", str(r.stats.malformed), "Unrecognised Lines", str(r.stats.unknown)],
    ]
    doc.table([Col("", 0.22), Col("", 0.28), Col("", 0.24), Col("", 0.26)], rows, None, 12, label_cols=(0, 2))
