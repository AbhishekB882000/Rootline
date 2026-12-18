"""Firmware Brownout PDF report (ReportLab).

Sections: cover + summary, firmware sequence, verification history, event
timeline, final result. A4, 2 cm margins, header and footer on every page.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from ..firmware import format_size
from .model import BrownoutReport, EventType, format_duration

TEAL = colors.HexColor("#00BFA6")
TEAL_DARK = colors.HexColor("#00A08B")
BANNER = colors.HexColor("#059669")
SUCCESS = colors.HexColor("#059669")
ERROR = colors.HexColor("#DC2626")
WARN = colors.HexColor("#D97706")
INFO = colors.HexColor("#2563EB")
NAVY = colors.HexColor("#1E3A5F")
INK = colors.HexColor("#1F2937")
MUTED = colors.HexColor("#9CA3AF")
GRID = colors.HexColor("#E5E7EB")
ROW_ALT = colors.HexColor("#F9FAFB")
PASS_BG = colors.HexColor("#ECFDF5")
FAIL_BG = colors.HexColor("#FEF2F2")
WARN_BG = colors.HexColor("#FFFBEB")

HEADER_TEXT = "EXICOM Bluetooth ATE Validation Report"
BANNER_TEXT = "EXICOM Bluetooth ATE"

RESULT_COLOURS = {"PASS": (SUCCESS, PASS_BG), "FAIL": (ERROR, FAIL_BG), "STOPPED": (WARN, WARN_BG)}
EVENT_COLOURS = {EventType.INFO: INK, EventType.SUCCESS: SUCCESS,
                 EventType.WARNING: WARN, EventType.ERROR: ERROR}

PAGE_W, PAGE_H = A4
MARGIN = 2 * cm
CONTENT_W = PAGE_W - 2 * MARGIN


def _text(value: object) -> str:
    """Escape for Paragraph markup and keep to the built-in fonts' character set."""
    text = str(value).replace("→", "->").replace("←", "<-").replace("✓", "OK").replace("✕", "x")
    text = text.encode("cp1252", errors="replace").decode("cp1252")
    return escape(text)


def _stamp(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S")


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()["Normal"]

    def style(name: str, **kw: object) -> ParagraphStyle:
        return ParagraphStyle(name, parent=base, **{
            "fontName": "Helvetica", "fontSize": 9, "leading": 12, "textColor": INK, **kw})

    return {
        "body": style("body", fontSize=10, leading=15),
        "cell": style("cell"),
        "cell_bold": style("cell_bold", fontName="Helvetica-Bold"),
        "cell_muted": style("cell_muted", textColor=colors.HexColor("#6B7280")),
        "mono": style("mono", fontName="Courier", fontSize=7.5, leading=10),
        "key": style("key", fontName="Helvetica-Bold", textColor=MUTED, fontSize=9.5),
        "value": style("value", fontSize=10),
        "head": style("head", fontName="Helvetica-Bold", fontSize=8.5, textColor=colors.white),
        "head_c": style("head_c", fontName="Helvetica-Bold", textColor=colors.white, alignment=TA_CENTER),
        "h1": style("h1", fontName="Helvetica-Bold", fontSize=17, leading=22, textColor=TEAL, spaceAfter=4),
        "h2": style("h2", fontName="Helvetica-Bold", fontSize=11, leading=15, spaceBefore=12, spaceAfter=6),
        "banner": style("banner", fontName="Helvetica-Bold", fontSize=30, leading=36,
                        textColor=colors.white, alignment=TA_CENTER),
        "stat_label": style("stat_label", fontName="Helvetica-Bold", fontSize=8, textColor=MUTED,
                            alignment=TA_CENTER),
        "stat": style("stat", fontName="Helvetica-Bold", fontSize=22, leading=28, alignment=TA_CENTER),
        "verdict": style("verdict", fontName="Helvetica-Bold", fontSize=34, leading=42, alignment=TA_CENTER),
    }


def _section(title: str, st: dict[str, ParagraphStyle]) -> list:
    rule = Table([[""]], colWidths=[CONTENT_W], rowHeights=[2])
    rule.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.6, GRID)]))
    return [Paragraph(_text(title), st["h1"]), rule, Spacer(1, 8)]


def _meta_table(rows: list[tuple[str, str]], st: dict[str, ParagraphStyle], result: str) -> Table:
    data = [[Paragraph(_text(k), st["key"]), Paragraph(v, st["value"])] for k, v in rows]
    table = Table(data, colWidths=[CONTENT_W * 0.3, CONTENT_W * 0.7])
    style = [
        ("GRID", (0, 0), (-1, -1), 0.5, GRID),
        ("BACKGROUND", (0, 0), (0, -1), ROW_ALT),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
    ]
    for i, (key, _value) in enumerate(rows):
        if key == "Overall Result":
            style.append(("BACKGROUND", (0, i), (-1, i), RESULT_COLOURS.get(result, (INK, ROW_ALT))[1]))
    table.setStyle(TableStyle(style))
    return table


def _result_markup(result: str) -> str:
    colour = RESULT_COLOURS.get(result, (INK, None))[0]
    return f'<font color="{colour.hexval().replace("0x", "#")}"><b>{_text(result)}</b></font>'


def _cover(r: BrownoutReport, st: dict[str, ParagraphStyle]) -> list:
    banner = Table([[Paragraph(BANNER_TEXT, st["banner"])]], colWidths=[PAGE_W], rowHeights=[4.4 * cm])
    banner.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), BANNER),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    banner.hAlign = "CENTER"
    n = len(r.steps)
    start = "FW 1 (no rotation)" if not r.start_fw_index else (
        f'<font color="#D97706"><b>FW {r.start_fw_index + 1}</b></font> (rotated: the charger was '
        f"already at {_text(r.initial_version)})")
    meta = [
        ("Automation", _text(r.automation_name)),
        ("Overall Result", _result_markup(r.overall_result)),
        ("Charger", _text(r.device or "(unknown)")),
        ("Start Time", _stamp(r.start_time)),
        ("End Time", _stamp(r.end_time)),
        ("Total Duration", format_duration(r.duration_s)),
        ("Cycle Count", f"{r.cycle_count}" + (f" (reached cycle {r.current_cycle})"
                                               if r.current_cycle < r.cycle_count else "")),
        ("Firmware Files", str(n)),
        ("Initial FW Version", _text(r.initial_version or "(not read)")),
        ("Sequence Start", start),
        ("Packet Trace", f'<font name="Courier" size="8">{_text(r.trace_path)}</font>' if r.trace_path
         else "(not saved)"),
    ]
    intro = (f"The <b>{_text(r.automation_name)}</b> test validates that the charger correctly accepts, "
             f"installs, and reports the expected firmware version across <b>{r.cycle_count} cycle(s)</b> "
             f"using <b>{n} firmware file(s)</b> per cycle. Each cycle sends the full firmware sequence "
             "in order over Bluetooth (BLE OTA) and confirms the installed version with the Software "
             "Version command (10 AC 52) after the charger reboots, before proceeding.")
    return [
        banner, Spacer(1, 18),
        *_section("Automation Summary", st),
        Paragraph(intro, st["body"]), Spacer(1, 10),
        _meta_table(meta, st, r.overall_result), Spacer(1, 14),
        Paragraph("Test Statistics", st["h2"]),
        _stats(r, st),
    ]


def _stats(r: BrownoutReport, st: dict[str, ParagraphStyle]) -> Table:
    cards = [
        ("Total Verifications", str(len(r.history)), INK, ROW_ALT),
        ("Passed", str(r.passed), SUCCESS, PASS_BG),
        ("Failed", str(r.failed), ERROR if r.failed else INK, FAIL_BG if r.failed else ROW_ALT),
        ("Retries", str(r.retries), WARN if r.retries else INK, ROW_ALT),
        ("Packet Retries", str(r.packet_retries), WARN if r.packet_retries else INK, ROW_ALT),
        ("Success Rate", f"{r.success_rate:.0f}%" if r.history else "-",
         SUCCESS if r.history and not r.failed else (ERROR if r.failed else INK),
         PASS_BG if r.history and not r.failed else ROW_ALT),
    ]
    labels = [Paragraph(_text(label), st["stat_label"]) for label, *_ in cards]
    values = [Paragraph(f'<font color="{c.hexval().replace("0x", "#")}">{_text(v)}</font>', st["stat"])
              for _label, v, c, _bg in cards]
    table = Table([labels, values], colWidths=[CONTENT_W / len(cards)] * len(cards))
    style = [
        ("GRID", (0, 0), (-1, -1), 0.5, GRID),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, 0), 9),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 9),
        ("TOPPADDING", (0, 1), (-1, 1), 10),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 12),
    ]
    style += [("BACKGROUND", (i, 0), (i, -1), bg) for i, (*_rest, bg) in enumerate(cards)]
    table.setStyle(TableStyle(style))
    return table


def _header_table(cells: list[str], widths: list[float], st: dict[str, ParagraphStyle],
                  rows: list[list], colour: colors.Color) -> Table:
    head = [Paragraph(_text(c), st["head"]) for c in cells]
    table = Table([head, *rows], colWidths=widths, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colour),
        ("GRID", (0, 0), (-1, -1), 0.5, GRID),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ROW_ALT]),
    ]))
    return table


def _firmware_list(r: BrownoutReport, st: dict[str, ParagraphStyle]) -> list:
    n = len(r.steps)
    order = {(r.start_fw_index + i) % n: i + 1 for i in range(n)} if n else {}
    rows = []
    for i, step in enumerate(r.steps):
        file_cell = Paragraph(
            f"<b>{_text(step.name + ' - ' if step.name else '')}{_text(step.file_name)}</b>"
            f" · {_text(step.mechanism)}<br/>"
            f'<font name="Courier" size="7.5" color="#6B7280">{_text(step.path)}<br/>'
            f"{_text(format_size(step.size))} · CRC32 0x{step.crc32:08X}</font>", st["cell"])
        rows.append([Paragraph(str(i + 1), st["cell"]), file_cell,
                     Paragraph(_text(step.expected_version), st["cell"]),
                     Paragraph(str(order.get(i, "-")), st["cell"])])
    note = ("Sequence executed in original order (no rotation applied)." if not r.start_fw_index else
            f'<font color="#D97706"><b>Sequence rotated:</b></font> the charger was already at '
            f"{_text(r.initial_version)}, so execution started at FW {r.start_fw_index + 1}.")
    return [
        *_section("Firmware Sequence", st),
        Paragraph(f"Initial firmware version (read before test): <b>{_text(r.initial_version or '(not read)')}"
                  "</b>", st["body"]),
        Paragraph(note, st["body"]), Spacer(1, 8),
        _header_table(["#", "Firmware File", "Expected Version", "Exec Order"],
                      [CONTENT_W * w for w in (0.06, 0.6, 0.2, 0.14)], st, rows, TEAL),
        Spacer(1, 16),
    ]


def _history(r: BrownoutReport, st: dict[str, ParagraphStyle]) -> list:
    rows, style = [], []
    for i, h in enumerate(r.history, 1):
        colour, bg = RESULT_COLOURS[h.result]
        rows.append([
            Paragraph(str(h.cycle), st["cell"]),
            Paragraph(str(h.fw_index + 1), st["cell"]),
            Paragraph(_text(h.file_name), st["mono"]),
            Paragraph(_text(h.expected), st["cell"]),
            Paragraph(_text(h.actual), st["cell"]),
            Paragraph(_result_markup(h.result), st["cell"]),
            Paragraph(f'<font color="#D97706"><b>{h.retries}</b></font>' if h.retries else "0", st["cell"]),
            Paragraph(f'<font color="#D97706"><b>{h.packet_retries}</b></font>' if h.packet_retries else "0",
                      st["cell"]),
            Paragraph(format_duration(h.transfer_s) if h.transfer_s else "-", st["cell"]),
            Paragraph(_stamp(h.timestamp), st["mono"]),
        ])
        style.append(("BACKGROUND", (5, i), (5, i), bg))
        if not h.passed:
            style.append(("BACKGROUND", (0, i), (-1, i), FAIL_BG))
    widths = [CONTENT_W * w for w in (0.07, 0.05, 0.16, 0.11, 0.11, 0.08, 0.08, 0.09, 0.09, 0.16)]
    if not rows:
        return [*_section("Firmware Verification History", st),
                Paragraph("No firmware was verified.", st["cell_muted"]), Spacer(1, 16)]
    table = _header_table(["Cycle", "FW#", "File", "Expected", "Actual", "Result", "Retries",
                           "Packet retries", "Transfer", "Timestamp"], widths, st, rows, NAVY)
    table.setStyle(TableStyle(style))
    return [*_section("Firmware Verification History", st), table]


def _timeline(r: BrownoutReport, st: dict[str, ParagraphStyle]) -> list:
    rows = []
    for event in r.events:
        colour = EVENT_COLOURS[event.type].hexval().replace("0x", "#")
        bold = event.type is not EventType.INFO
        message = f'<font color="{colour}">{"<b>" if bold else ""}{_text(event.message)}{"</b>" if bold else ""}</font>'
        rows.append([Paragraph(event.timestamp.strftime("%H:%M:%S"), st["mono"]), Paragraph(message, st["cell"])])
    table = Table([[Paragraph("Time", st["head"]), Paragraph("Event", st["head"])], *rows],
                  colWidths=[CONTENT_W * 0.12, CONTENT_W * 0.88], repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#111111")),
        ("GRID", (0, 0), (-1, -1), 0.5, GRID),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ROW_ALT]),
    ]))
    return [*_section("Complete Event Timeline", st), table]


def _final(r: BrownoutReport, st: dict[str, ParagraphStyle]) -> list:
    colour = RESULT_COLOURS.get(r.overall_result, (INK, None))[0].hexval().replace("0x", "#")
    rows = [
        ("Start Time", _stamp(r.start_time), "Cycles Executed", str(r.current_cycle)),
        ("End Time", _stamp(r.end_time), "Firmware Files / Cycle", str(len(r.steps))),
        ("Total Time Taken", format_duration(r.duration_s), "Total Verifications", str(len(r.history))),
        ("Verifications Passed", f'<font color="#059669"><b>{r.passed}</b></font>',
         "Verifications Failed", f'<font color="#DC2626"><b>{r.failed}</b></font>' if r.failed else "0"),
        ("Total Retries", str(r.retries), "Success Rate",
         f'<font color="{colour}"><b>{r.success_rate:.1f}%</b></font>' if r.history else "-"),
        ("Packet Retries", f'<font color="#D97706"><b>{r.packet_retries}</b></font>' if r.packet_retries
         else "0", "", ""),
    ]
    data = [[Paragraph(_text(a), st["key"]), Paragraph(b, st["value"]),
             Paragraph(_text(c), st["key"]), Paragraph(d, st["value"])] for a, b, c, d in rows]
    table = Table(data, colWidths=[CONTENT_W * w for w in (0.22, 0.28, 0.24, 0.26)])
    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, GRID),
        ("BACKGROUND", (0, 0), (0, -1), ROW_ALT),
        ("BACKGROUND", (2, 0), (2, -1), ROW_ALT),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 9),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
    ]))
    return [KeepTogether([
        *_section("Final Result", st),
        Paragraph(f'<font color="{colour}">{_text(r.overall_result)}</font>', st["verdict"]),
        Spacer(1, 12),
        Paragraph("Execution Summary", st["h2"]),
        table,
    ])]


def write_report(report: BrownoutReport, path: Path | str) -> Path:
    """Render ``report`` to a PDF at ``path`` and return the path."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    st = _styles()
    generated = f"Generated {_stamp(datetime.now())}"  # display-only
    right = report.automation_name if not report.device else f"{report.automation_name} · {report.device}"

    def decorate(canvas, doc) -> None:  # noqa: ANN001 - ReportLab callback
        canvas.saveState()
        canvas.setFont("Helvetica-Bold", 9)
        canvas.setFillColor(TEAL_DARK)
        canvas.drawString(MARGIN, PAGE_H - 1.25 * cm, HEADER_TEXT)
        canvas.setFont("Helvetica", 9)
        canvas.setFillColor(MUTED)
        canvas.drawRightString(PAGE_W - MARGIN, PAGE_H - 1.25 * cm,
                               right.encode("cp1252", "replace").decode("cp1252"))
        canvas.setStrokeColor(GRID)
        canvas.line(MARGIN, PAGE_H - 1.45 * cm, PAGE_W - MARGIN, PAGE_H - 1.45 * cm)
        canvas.line(MARGIN, 1.45 * cm, PAGE_W - MARGIN, 1.45 * cm)
        canvas.drawString(MARGIN, 1.0 * cm, f"Page {doc.page}")
        canvas.drawRightString(PAGE_W - MARGIN, 1.0 * cm, generated)
        canvas.restoreState()

    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN,
                            topMargin=MARGIN, bottomMargin=MARGIN,
                            title=f"{report.automation_name} Report", author="Bluetooth ATE")
    story = [
        *_cover(report, st), PageBreak(),
        *_firmware_list(report, st),
        *_history(report, st), PageBreak(),
        *_timeline(report, st), PageBreak(),
        *_final(report, st),
    ]
    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return path


def default_filename(report: BrownoutReport) -> str:
    name = report.automation_name.replace(" ", "_")
    return f"{name}_Report_{report.start_time:%Y%m%d_%H%M%S}.pdf"
