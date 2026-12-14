"""Session PDF summaries, written next to the CSV at the end of every logged run: the EV
Simulator, the AC charger test and free recording (a recording also covers the automatic
load while it runs).

    report = Report("EV Simulator", subtitle)
    report.table("Vehicle", [("Vehicle_ID", "..."), ...])
    report.verdict("Verdict", [("Bulk accuracy", "PASS", "detail"), ...], overall="PASS")
    report.chart("Current against SOC", "SOC (%)", "A", [Series("commanded", points), ...])
    report.lines("Events", ["13:45:20  ..."])
    report.save(path)            # -> "" or why it failed; never raises

reportlab is imported only when a PDF is written. Without it, the run and its CSV are not
affected: save() reports "reportlab is not installed".
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from rootline_common import timeutil

MAX_POINTS = 1500          # per chart series (the CSV keeps every row)
COLORS = ("#00BFA6", "#2563EB", "#D97706", "#DC2626", "#7C3AED", "#059669")
VERDICT_COLORS = {"PASS": "#059669", "FAIL": "#DC2626", "INCOMPLETE": "#D97706", "N/A": "#6B7280", "INFO": "#2563EB"}
# Characters the built-in PDF fonts (WinAnsi) can't show.
_REPLACE = {"→": "->", "←": "<-", "≥": ">=", "≤": "<=", "━": "-", "✓": "OK", "…": "...", "−": "-", "Δ": "d"}


@dataclass
class Series:
    name: str
    points: List[Tuple[float, float]]


def _clean(text: Any) -> str:
    s = "" if text is None else str(text)
    for a, b in _REPLACE.items():
        s = s.replace(a, b)
    return s.encode("cp1252", "replace").decode("cp1252")


def _esc(text: Any) -> str:
    return _clean(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def downsample(points: Sequence[Tuple[float, float]], limit: int = MAX_POINTS) -> List[Tuple[float, float]]:
    if len(points) <= limit:
        return list(points)
    step = len(points) / limit
    out = [points[int(i * step)] for i in range(limit)]
    out[-1] = points[-1]
    return out


def number(x: Any) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) != float("inf") else None


def read_csvs(paths: Iterable[str]) -> List[Dict[str, str]]:
    """All rows of one or more CSV parts (same header), in order. Unreadable parts are skipped."""
    rows: List[Dict[str, str]] = []
    for p in paths:
        try:
            # a power cut can leave a garbled last line: keep every row that can be read
            with open(p, newline="", encoding="utf-8", errors="replace") as f:
                for row in csv.DictReader(line.replace("\0", "") for line in f):
                    rows.append(row)
        except (OSError, csv.Error):
            continue
    return rows


def column_points(rows: List[Dict[str, str]], x: str, y: str, transform: Callable[[float], float] = lambda v: v,
                  x_transform: Callable[[float], float] = lambda v: v) -> List[Tuple[float, float]]:
    out = []
    for r in rows:
        xv, yv = number(r.get(x)), number(r.get(y))
        if xv is not None and yv is not None:
            out.append((x_transform(xv), transform(yv)))
    return out


def stats_rows(rows: List[Dict[str, str]], columns: Sequence[Tuple[str, str]]) -> List[Tuple[str, str]]:
    """(label, 'min / mean / max') for numeric columns that have values."""
    out = []
    for col, label in columns:
        vals = [v for v in (number(r.get(col)) for r in rows) if v is not None]
        if vals:
            out.append((label, f"{min(vals):.3f} / {sum(vals) / len(vals):.3f} / {max(vals):.3f}"))
    return out


def _time_axis(rows: List[Dict[str, str]], column: str) -> Tuple[str, Callable[[float], float]]:
    """Seconds, minutes or hours, whichever reads best for the run's length."""
    last = max((number(r.get(column)) or 0.0 for r in rows), default=0.0)
    if last > 3 * 3600:
        return "time (h)", lambda s: s / 3600
    if last > 300:
        return "time (min)", lambda s: s / 60
    return "time (s)", lambda s: s


def _duration(seconds: float) -> str:
    seconds = int(round(seconds))
    return f"{seconds // 3600} h {seconds % 3600 // 60:02d} min {seconds % 60:02d} s" if seconds >= 3600 else \
        f"{seconds // 60} min {seconds % 60:02d} s"


def _alarms(rows: List[Dict[str, str]], column: str, time_col: str) -> List[str]:
    seen: Dict[str, str] = {}
    for r in rows:
        for a in (x.strip() for x in (r.get(column) or "").split(";")):
            if a and a not in seen:
                seen[a] = r.get(time_col, "")
    return [f"{t}  {a} (first seen)" for a, t in seen.items()]


def ac_test_report(test: Any) -> Tuple[str, str]:
    """PDF for a finished AC charger test (test_sequencer.TestRun): (path, '') or ('', why)."""
    csvf = test._csv
    if csvf is None or not csvf.paths:
        return "", "no CSV, no PDF"
    path = Path(csvf.folder) / f"{csvf.stem}_summary.pdf"
    rows = read_csvs(csvf.paths)
    cfg = test.cfg
    rep = Report("AC charger test", f"{csvf.stem}  ·  {test.state}")
    elapsed = max((number(r.get("elapsed_s")) or 0.0 for r in rows), default=0.0)
    rep.table("Result", [
        ("Ended", f"{test.state}: {test.message}"),
        ("Progress", f"loop {test.loop} of {'until stopped' if cfg.get('repeat') else cfg['loops']}, point {test.step} of {test.points_per_loop}"),
        ("Samples", f"{test.samples} ({len(rows)} rows in {len(csvf.paths)} CSV part(s))"
                    + (f", {csvf.skipped_rows} skipped (disk low)" if csvf.skipped_rows else "")),
        ("Duration", _duration(elapsed)),
        ("CAN", test.can.summary()), ("Interruptions recovered", test.recovery.faults_summary()),
        ("CSV", "; ".join(csvf.paths))])
    rep.table("Sequence", [
        ("Pattern", "random" if cfg["pattern"] == "random" else "in steps (min -> max)"),
        ("Cut-off voltage", f"{cfg['v_min']:g} - {cfg['v_max']:g} V" + ("" if cfg["pattern"] == "random" else f", step {cfg['v_step']:g}")),
        ("Sink current", f"{cfg['i_min']:g} - {cfg['i_max']:g} A" + ("" if cfg["pattern"] == "random" else f", step {cfg['i_step']:g}")),
        ("Points per loop / loops", f"{test.points_per_loop} / {'until stopped' if cfg.get('repeat') else cfg['loops']}"),
        ("Hold each point / log every", f"{cfg['dwell_s']:g} s / {cfg['sample_s']:g} s")])
    rep.table("Measured (min / mean / max)", stats_rows(
        [{**r, "dc_a": str(abs(number(r.get("dc_a")) or 0.0)) if number(r.get("dc_a")) is not None else ""} for r in rows],
        [("set_a", "Set current (A)"), ("dc_a", "DC current (A)"), ("set_v", "Cut-off (V)"), ("dc_v", "DC voltage (V)"),
         ("ac_w", "AC power (W)")]))
    label, tx = _time_axis(rows, "elapsed_s")
    rep.chart("Current", label, "A", [
        Series("set", column_points(rows, "elapsed_s", "set_a", x_transform=tx)),
        Series("measured DC", column_points(rows, "elapsed_s", "dc_a", transform=abs, x_transform=tx))])
    rep.chart("Voltage", label, "V", [
        Series("cut-off", column_points(rows, "elapsed_s", "set_v", x_transform=tx)),
        Series("measured DC", column_points(rows, "elapsed_s", "dc_v", x_transform=tx))])
    rep.chart("AC power", label, "kW", [
        Series("AC power", column_points(rows, "elapsed_s", "ac_w", transform=lambda w: abs(w) / 1000, x_transform=tx))])
    rep.lines("Alarms", _alarms(rows, "alarms", "time"))
    why = rep.save(path)
    return ("", why) if why else (str(path), "")


def recording_report(rec: Any) -> Tuple[str, str]:
    """PDF for a finished free recording (recorder.DataRecorder): (path, '') or ('', why)."""
    csvf = rec.csv
    if not csvf.paths:
        return "", "no CSV, no PDF"
    path = Path(csvf.folder) / f"{csvf.stem}_summary.pdf"
    rows = read_csvs(csvf.paths)
    for r in rows:                                    # inverter mode reports DC current as negative
        v = number(r.get("load_sim_dc_a"))
        if v is not None:
            r["load_sim_dc_a"] = str(abs(v))
    elapsed = max((number(r.get("elapsed_s")) or 0.0 for r in rows), default=0.0)
    rep = Report("Data recording", f"{csvf.stem}  ·  started {rec.started}")
    rep.table("Recording", [
        ("Started", rec.started), ("Interval", f"{rec.interval_s:g} s"), ("Duration", _duration(elapsed)),
        ("Rows", f"{csvf.total_rows} in {len(csvf.paths)} CSV part(s)"
                 + (f", {csvf.skipped_rows} skipped (disk low)" if csvf.skipped_rows else "")),
        ("Last sample error", rec.error or "none"), ("CSV", "; ".join(csvf.paths))])
    rep.table("Measured (min / mean / max)", stats_rows(rows, [
        ("load_sim_dc_v", "DC voltage (V)"), ("load_sim_dc_a", "DC current (A)"), ("load_sim_dc_w", "DC power (W)"),
        ("load_sim_ac_w", "AC power (W)"), ("load_sim_ac_hz", "AC frequency (Hz)"), ("load_sim_temp_c", "Temperature (°C)"),
        ("load_sim_limit_set", "Current limit, confirmed (A)"), ("auto_rated_a", "Automatic load: rated current (A)"),
        ("auto_ac_i_r", "Automatic load: measured AC R (A)"), ("auto_setpoint_a", "Automatic load: DC set-point (A)")]))
    label, tx = _time_axis(rows, "elapsed_s")
    pts = lambda col, f=lambda v: v: column_points(rows, "elapsed_s", col, transform=f, x_transform=tx)  # noqa: E731
    rep.chart("DC current", label, "A", [Series("measured", pts("load_sim_dc_a")),
                                         Series("limit (confirmed)", pts("load_sim_limit_set"))])
    rep.chart("DC voltage", label, "V", [Series("DC voltage", pts("load_sim_dc_v")),
                                         Series("cut-off", pts("load_sim_cutoff_v"))])
    rep.chart("Power", label, "kW", [Series("AC", pts("load_sim_ac_w", lambda w: abs(w) / 1000)),
                                     Series("DC", pts("load_sim_dc_w", lambda w: abs(w) / 1000))])
    rep.chart("Automatic load", label, "A", [Series("rated (charger)", pts("auto_rated_a")),
                                             Series("measured AC R", pts("auto_ac_i_r")),
                                             Series("DC set-point", pts("auto_setpoint_a"))])
    rep.lines("Module alarms", _alarms(rows, "load_sim_alarms", "time"))
    why = rep.save(path)
    return ("", why) if why else (str(path), "")


class Report:
    def __init__(self, title: str, subtitle: str = "") -> None:
        self.title, self.subtitle = title, subtitle
        self._items: List[Tuple[str, Any]] = []

    def table(self, heading: str, rows: Sequence[Tuple[str, Any]]) -> "Report":
        if rows:
            self._items.append(("table", (heading, [(str(k), "" if v is None else str(v)) for k, v in rows])))
        return self

    def verdict(self, heading: str, rows: Sequence[Tuple[str, str, str]], overall: str = "") -> "Report":
        self._items.append(("verdict", (heading, list(rows), overall)))
        return self

    def chart(self, title: str, x_label: str, y_label: str, series: Sequence[Series]) -> "Report":
        series = [Series(s.name, downsample(s.points)) for s in series if len(s.points) >= 2]
        if series:
            self._items.append(("chart", (title, x_label, y_label, series)))
        return self

    def lines(self, heading: str, lines: Sequence[str]) -> "Report":
        self._items.append(("lines", (heading, list(lines))))
        return self

    # -- output ----------------------------------------------------------------
    def save(self, path: Any) -> str:
        """Write the PDF. Returns '' when written, else why not (never raises)."""
        try:
            from reportlab.lib import colors
            from reportlab.lib.pagesizes import A4
            from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
            from reportlab.lib.units import mm
            from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
        except ImportError:
            return "reportlab is not installed (py -m pip install reportlab), so no PDF summary was written."
        try:
            styles = getSampleStyleSheet()
            body = ParagraphStyle("body", parent=styles["Normal"], fontSize=8.5, leading=11)
            small = ParagraphStyle("small", parent=body, fontSize=7.5, leading=9.5, textColor=colors.HexColor("#555555"))
            h1 = ParagraphStyle("h1", parent=styles["Title"], fontSize=16, leading=20, alignment=0, spaceAfter=2)
            h2 = ParagraphStyle("h2", parent=styles["Heading2"], fontSize=11, leading=14, spaceBefore=8, spaceAfter=4,
                                textColor=colors.HexColor("#111111"))
            width = A4[0] - 30 * mm
            story: List[Any] = [Paragraph(_esc(self.title), h1)]
            story.append(Paragraph(_esc(self.subtitle + ("  ·  " if self.subtitle else "")
                                        + "created " + timeutil.iso(timeutil.now())[:19].replace("T", " ")), small))
            story.append(Spacer(1, 6))
            grid = TableStyle([("FONTSIZE", (0, 0), (-1, -1), 8.5), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("TEXTCOLOR", (0, 0), (0, -1), colors.HexColor("#666666")),
                               ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#E5E7EB")),
                               ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)])
            for kind, data in self._items:
                if kind == "table":
                    heading, rows = data
                    t = Table([[Paragraph(_esc(k), body), Paragraph(_esc(v), body)] for k, v in rows],
                              colWidths=[width * 0.3, width * 0.7])
                    t.setStyle(grid)
                    story += [Paragraph(_esc(heading), h2), t]
                elif kind == "verdict":
                    heading, rows, overall = data
                    head = _esc(heading)
                    if overall:
                        head += f'  <font color="{VERDICT_COLORS.get(overall, "#111111")}">{_esc(overall)}</font>'
                    cells = [[Paragraph(_esc(name), body),
                              Paragraph(f'<font color="{VERDICT_COLORS.get(v, "#111111")}"><b>{_esc(v)}</b></font>', body),
                              Paragraph(_esc(detail), body)] for name, v, detail in rows]
                    t = Table(cells, colWidths=[width * 0.22, width * 0.12, width * 0.66])
                    t.setStyle(grid)
                    story += [Paragraph(head, h2), t]
                elif kind == "chart":
                    story.append(KeepTogether([Paragraph(_esc(data[0]), h2), self._drawing(width, *data[1:])]))
                elif kind == "lines":
                    heading, lines = data
                    story.append(Paragraph(_esc(heading), h2))
                    story += [Paragraph(_esc(x), small) for x in (lines or ["none"])]
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            tmp = Path(str(path) + ".tmp")
            doc = SimpleDocTemplate(str(tmp), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
                                    topMargin=14 * mm, bottomMargin=14 * mm, title=_clean(self.title),
                                    author="Load_Sim")
            doc.build(story)
            tmp.replace(path)
            return ""
        except Exception as exc:                      # a report must never break a run
            return f"PDF summary failed: {type(exc).__name__}: {exc}"

    @staticmethod
    def _drawing(width: float, x_label: str, y_label: str, series: Sequence[Series]) -> Any:
        from reportlab.graphics.charts.legends import Legend
        from reportlab.graphics.charts.lineplots import LinePlot
        from reportlab.graphics.shapes import Drawing, String
        from reportlab.lib import colors
        height = 190
        d = Drawing(width, height)
        lp = LinePlot()
        lp.x, lp.y, lp.width, lp.height = 42, 34, width - 60, height - 62
        lp.data = [s.points for s in series]
        xs = [p[0] for s in series for p in s.points]
        ys = [p[1] for s in series for p in s.points]
        x_lo, x_hi = min(xs), max(xs)
        y_lo, y_hi = min(0.0, min(ys)), max(ys)
        lp.xValueAxis.valueMin, lp.xValueAxis.valueMax = x_lo, x_hi if x_hi > x_lo else x_lo + 1
        lp.yValueAxis.valueMin, lp.yValueAxis.valueMax = y_lo, (y_hi * 1.08 if y_hi > y_lo else y_lo + 1)
        for axis in (lp.xValueAxis, lp.yValueAxis):
            axis.labels.fontSize = 7
            axis.strokeColor = colors.HexColor("#999999")
        lp.xValueAxis.labelTextFormat = lambda v: f"{v:g}"
        lp.yValueAxis.labelTextFormat = lambda v: f"{v:g}"
        lp.yValueAxis.visibleGrid = True
        lp.yValueAxis.gridStrokeColor = colors.HexColor("#EEEEEE")
        for i, _ in enumerate(series):
            lp.lines[i].strokeColor = colors.HexColor(COLORS[i % len(COLORS)])
            lp.lines[i].strokeWidth = 1.2
        d.add(lp)
        d.add(String(lp.x + lp.width / 2, 6, _clean(x_label), fontSize=7.5, textAnchor="middle",
                     fillColor=colors.HexColor("#555555")))
        d.add(String(4, lp.y + lp.height + 8, _clean(y_label), fontSize=7.5, fillColor=colors.HexColor("#555555")))
        legend = Legend()
        legend.x, legend.y = lp.x + 6, height - 4
        legend.fontSize = 7.5
        legend.alignment = "right"
        legend.columnMaximum = 1
        legend.deltax = 90
        legend.colorNamePairs = [(colors.HexColor(COLORS[i % len(COLORS)]), _clean(s.name)) for i, s in enumerate(series)]
        d.add(legend)
        return d
