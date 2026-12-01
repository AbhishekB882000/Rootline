"""The PDF reports. Everything from a charger goes through _cell or _text, because
reportlab reads paragraphs as markup and a stray < in a payload would stop the report.
"""

from __future__ import annotations

from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from decoder.packet_decoder import sort_key
from decoder.value_formatter import format_value
from reportlab.platypus import (
    LongTable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

_TEAL = "#00BFA6"
_GREEN = "#4ADE80"
_SUCCESS = "#059669"
_ERROR = "#DC2626"
_WARN = "#D97706"
_INFO = "#2563EB"
_PURPLE = "#7C3AED"
_INK = "#111111"
_STEEL = "#6B7280"
_BORDER = "#E5E7EB"
_HEADER_BG = "#F3F4F6"

_MAX_PAYLOAD = 200
_MAX_LOG_ROWS = 500
_MAX_TIMELINE_ROWS = 1000
_MAX_DECODED_ROWS = 200
_WIDTH = A4[0] - 36 * mm

_base = getSampleStyleSheet()
_BODY = ParagraphStyle("RmsBody", parent=_base["BodyText"], fontSize=8.5, leading=11)
_SMALL = ParagraphStyle("RmsSmall", parent=_BODY, fontSize=7.5, leading=9.5)
_MONO = ParagraphStyle("RmsMono", parent=_SMALL, fontName="Courier", fontSize=7)
_H1 = ParagraphStyle(
    "RmsH1",
    parent=_base["Heading2"],
    fontSize=12,
    textColor=colors.HexColor(_INK),
    spaceBefore=10,
    spaceAfter=5,
)
_H2 = ParagraphStyle(
    "RmsH2",
    parent=_base["Heading3"],
    fontSize=9.5,
    textColor=colors.HexColor(_TEAL),
    spaceBefore=6,
    spaceAfter=3,
)
_TITLE = ParagraphStyle(
    "RmsTitle",
    parent=_base["Title"],
    fontSize=22,
    leading=27,
    textColor=colors.HexColor(_INK),
)
_VERDICT = ParagraphStyle(
    "RmsVerdict",
    parent=_base["Title"],
    fontSize=30,
    leading=38,
    alignment=TA_CENTER,
    textColor=colors.white,
)


def _text(value, style=_BODY) -> Paragraph:
    return Paragraph(escape(str("" if value is None else value)), style)


def _verdict_color(result: str) -> str:
    return {"PASS": _SUCCESS, "FAIL": _ERROR}.get(result, _WARN)


def _pass_fail(ok: bool) -> Paragraph:
    color = _SUCCESS if ok else _ERROR
    word = "PASS" if ok else "FAIL"
    return Paragraph(f'<font color="{color}"><b>{word}</b></font>', _BODY)


def _table(rows, widths, header=True, long=False) -> Table:
    table_class = LongTable if long else Table
    table = table_class(rows, colWidths=widths, repeatRows=1 if header else 0)
    style = [
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor(_BORDER)),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
    ]
    if header:
        style.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(_HEADER_BG)))
    table.setStyle(TableStyle(style))
    return table


def _header(*names) -> list:
    return [Paragraph(f"<b>{escape(name)}</b>", _SMALL) for name in names]


def _verdict_banner(result: str) -> Table:
    banner = Table([[_text(result, _VERDICT)]], colWidths=[_WIDTH])
    banner.setStyle(
        TableStyle(
            [
                (
                    "BACKGROUND",
                    (0, 0),
                    (-1, -1),
                    colors.HexColor(_verdict_color(result)),
                ),
                ("TOPPADDING", (0, 0), (-1, -1), 10),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 14),
            ]
        )
    )
    return banner


def _meta_table(rows) -> Table:
    return _table(
        [[_text(name, _SMALL), _text(value)] for name, value in rows],
        [_WIDTH * 0.3, _WIDTH * 0.7],
        header=False,
    )


def _footer(canvas, document) -> None:
    canvas.saveState()
    canvas.setFont("Helvetica", 7)
    canvas.setFillColor(colors.HexColor(_STEEL))
    canvas.drawString(18 * mm, 10 * mm, "Exicom RMS Logger")
    canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {document.page}")
    canvas.restoreState()


def _build(path, story, title) -> None:
    document = SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title=title,
        author="Exicom RMS Logger",
    )
    document.build(story, onFirstPage=_footer, onLaterPages=_footer)


_CHECKS = (
    ("online", "Charger online"),
    ("rebootSent", "Reboot command sent"),
    ("ctrlConf", "Reboot confirmed (ctrl.conf)"),
    ("auth", "Authentication after reboot (auth.req)"),
    ("sysinfo", "System information received (sysinfo.conf)"),
    ("settings", "Settings received (cfg.conf)"),
    ("status", "Status packets received"),
    ("fiveStatus", "Status count and intervals"),
)
_REQUIRED_CHECKS = ("online", "rebootSent", "auth", "sysinfo", "settings", "fiveStatus")


_ENVELOPE_NAMES = {
    "SN": "Serial Number",
    "MAC": "MAC Address",
    "timestamp": "Timestamp",
    "time": "Time",
    "proto_ver": "Protocol Version",
    "product_type": "Product Type",
    "req_max_keys": "Max Request Keys",
    "set_max_keys": "Max Set Keys",
}


def _decoded_section(flat: dict, field_map: dict) -> Table:
    rows = [_header("Key", "Parameter", "Value", "Unit")]
    for key in sorted(flat, key=sort_key)[:_MAX_DECODED_ROWS]:
        field = field_map.get(key) or {}
        name = field.get("name") or _ENVELOPE_NAMES.get(key, "Unknown")
        rows.append(
            [
                _text(key, _MONO),
                _text(name, _SMALL),
                _text(format_value(field, flat[key])[0], _SMALL),
                _text(field.get("unit") or "", _SMALL),
            ]
        )
    widths = [_WIDTH * 0.22, _WIDTH * 0.38, _WIDTH * 0.3, _WIDTH * 0.1]
    return _table(rows, widths, long=True)


def _interval_analysis(data: dict) -> list:
    expected = float(data.get("status_interval_expected_sec") or 0)
    tolerance = float(data.get("status_interval_tolerance_pct") or 0)
    limit = expected * tolerance / 100
    intervals = [
        packet["interval_ms"] / 1000
        for packet in data.get("status_packets", [])
        if packet.get("interval_ms") is not None
    ]
    story = [Paragraph("6. Status Interval Analysis", _H1)]
    if not intervals:
        return story + [_text("Not enough status packets to measure an interval.")]
    rows = [_header("#", "Interval (s)", "Expected (s)", "Result")]
    for number, interval in enumerate(intervals, 1):
        rows.append(
            [
                _text(number, _SMALL),
                _text(f"{interval:.1f}", _SMALL),
                _text(f"{expected:g} ± {tolerance:g}%", _SMALL),
                _pass_fail(abs(interval - expected) <= limit),
            ]
        )
    story.append(
        _table(rows, [_WIDTH * 0.1, _WIDTH * 0.3, _WIDTH * 0.35, _WIDTH * 0.25])
    )
    story.append(Spacer(1, 6))
    average = sum(intervals) / len(intervals)
    story.append(
        _meta_table(
            [
                ("Packets target", data.get("status_packet_count_target")),
                ("Packets received", len(data.get("status_packets", []))),
                ("Average interval", f"{average:.1f} s"),
                ("Shortest", f"{min(intervals):.1f} s"),
                ("Longest", f"{max(intervals):.1f} s"),
            ]
        )
    )
    return story


def generate_automation_report(data: dict, path) -> None:
    results = data.get("results") or {}
    verdict = data.get("verdict") or (
        "PASS" if all(results.get(k) for k in _REQUIRED_CHECKS) else "FAIL"
    )
    field_map = data.get("field_map") or {}
    story: list = [
        Paragraph("Connection Verification Report", _TITLE),
        Spacer(1, 6),
        _verdict_banner(verdict),
        Spacer(1, 10),
        _meta_table(
            [
                ("Charger ID", data.get("charger_id")),
                ("Serial number", data.get("serial")),
                ("MAC address", data.get("mac")),
                ("Firmware version", data.get("fw_version") or "Not reported"),
                ("Test date", data.get("test_date")),
                ("Test time", data.get("test_time")),
                ("Run", f"{data.get('run_number')} of {data.get('total_runs')}"),
                ("Started (UTC)", data.get("start_ts")),
            ]
        ),
        Paragraph("2. Test Summary", _H1),
    ]

    rows = [_header("Check", "Result")]
    for name, label in _CHECKS:
        rows.append([_text(label), _pass_fail(bool(results.get(name)))])
    story.append(_table(rows, [_WIDTH * 0.75, _WIDTH * 0.25]))
    if not results.get("ctrlConf") and verdict == "PASS":
        story.append(Spacer(1, 3))
        story.append(_text("ctrl.conf doesn't affect the overall verdict.", _SMALL))

    story.append(Paragraph("3. Automation Timeline", _H1))
    rows = [_header("Time (UTC)", "State", "Event")]
    for entry in (data.get("timeline") or [])[:_MAX_TIMELINE_ROWS]:
        rows.append(
            [
                _text(entry.get("ts"), _SMALL),
                _text(entry.get("state"), _SMALL),
                _text(entry.get("event"), _SMALL),
            ]
        )
    story.append(_table(rows, [_WIDTH * 0.24, _WIDTH * 0.2, _WIDTH * 0.56], long=True))

    log = data.get("mqtt_log") or []
    story.append(Paragraph("4. MQTT Packet Log", _H1))
    if len(log) > _MAX_LOG_ROWS:
        story.append(_text(f"The last {_MAX_LOG_ROWS} of {len(log)} packets.", _SMALL))
    rows = [_header("Time (UTC)", "Direction", "Topic", "Payload")]
    for entry in log[-_MAX_LOG_ROWS:]:
        payload = str(entry.get("payload", ""))
        if len(payload) > _MAX_PAYLOAD:
            payload = payload[:_MAX_PAYLOAD] + "..."
        rows.append(
            [
                _text(entry.get("ts"), _SMALL),
                _text(entry.get("direction"), _SMALL),
                _text(entry.get("topic"), _MONO),
                _text(payload, _MONO),
            ]
        )
    widths = [_WIDTH * 0.15, _WIDTH * 0.13, _WIDTH * 0.3, _WIDTH * 0.42]
    story.append(_table(rows, widths, long=True))

    story.append(Paragraph("5. Decoded Packets", _H1))
    packets = data.get("packets") or {}
    first_status = (data.get("status_packets") or [None])[0]
    decoded = [
        ("AUTH", packets.get("auth")),
        ("SYSINFO", packets.get("sysinfo")),
        ("SETTINGS", packets.get("settings")),
        ("First STATUS", first_status),
    ]
    for name, packet in decoded:
        story.append(Paragraph(name, _H2))
        if not packet:
            story.append(_text("Not received."))
        elif not packet.get("flat"):
            story.append(_text("Received, with no fields."))
        else:
            story.append(_decoded_section(packet["flat"], field_map))

    story.extend(_interval_analysis(data))

    failures = data.get("failures") or []
    if failures:
        story.append(Paragraph("7. Failure Summary", _H1))
        for failure in failures:
            story.append(_text(f"• {failure}"))

    story.append(Paragraph("8. Final Verdict", _H1))
    story.append(_verdict_banner(verdict))
    story.append(Spacer(1, 4))
    reason = (
        "All required checks passed."
        if verdict == "PASS"
        else (
            f"{len(failures)} check(s) failed."
            if failures
            else "Required checks failed."
        )
    )
    story.append(_text(reason))
    _build(path, story, "Connection Verification Report")


_EVENT_COLORS = {
    "lsuccess": _SUCCESS,
    "lwarn": _WARN,
    "lerror": _ERROR,
    "linfo": _INFO,
}


def _card_row(cards) -> Table:
    cells = [
        [
            Paragraph(f"<b>{escape(str(value))}</b>", _H1),
            _text(label, _SMALL),
        ]
        for label, value in cards
    ]
    table = Table([cells], colWidths=[_WIDTH / len(cards)] * len(cards))
    table.setStyle(
        TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 0.4, colors.HexColor(_BORDER)),
                ("INNERGRID", (0, 0), (-1, -1), 0.4, colors.HexColor(_BORDER)),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    return table


def generate_firmware_brownout_report(data: dict, path) -> None:
    result = str(data.get("overall_result") or "FAIL")
    history = data.get("history") or []
    passed = sum(1 for entry in history if entry.get("result") == "PASS")
    firmware = data.get("firmware_list") or []
    start = int(data.get("start_fw_idx") or 0)
    duration = int(data.get("duration_sec") or 0)
    story: list = [
        Paragraph(
            escape(str(data.get("automation_name") or "Firmware Brownout")), _TITLE
        ),
        Spacer(1, 6),
        _verdict_banner(result),
        Spacer(1, 10),
        _card_row(
            [
                ("Verifications", len(history)),
                ("Passed", passed),
                ("Failed", len(history) - passed),
                ("Cycles", data.get("cycle_count")),
            ]
        ),
        Spacer(1, 8),
        _meta_table(
            [
                ("Started (UTC)", data.get("start_time")),
                ("Ended (UTC)", data.get("end_time")),
                (
                    "Duration",
                    f"{duration // 3600:02d}:{duration % 3600 // 60:02d}:"
                    f"{duration % 60:02d}",
                ),
                ("Starting version", data.get("initial_version") or "Not read"),
            ]
        ),
        Paragraph("Firmware Sequence", _H1),
    ]
    rows = [_header("Order", "Expected version", "OTA URL")]
    order = firmware[start:] + firmware[:start]
    for position, item in enumerate(order, 1):
        rows.append(
            [
                _text(position, _SMALL),
                _text(item.get("expectedVersion"), _SMALL),
                _text(item.get("url"), _MONO),
            ]
        )
    story.append(_table(rows, [_WIDTH * 0.1, _WIDTH * 0.22, _WIDTH * 0.68]))

    story.append(Paragraph("Firmware Verification History", _H1))
    rows = [_header("Cycle", "Expected", "Actual", "Retries", "Result", "Time (UTC)")]
    for entry in history:
        rows.append(
            [
                _text(entry.get("cycle"), _SMALL),
                _text(entry.get("expected"), _SMALL),
                _text(entry.get("actual") or "None", _SMALL),
                _text(entry.get("retries"), _SMALL),
                _pass_fail(entry.get("result") == "PASS"),
                _text(entry.get("ts"), _SMALL),
            ]
        )
    widths = [0.09, 0.2, 0.2, 0.09, 0.14, 0.28]
    story.append(_table(rows, [_WIDTH * w for w in widths], long=True))

    story.append(PageBreak())
    story.append(Paragraph("Complete Event Timeline", _H1))
    rows = [_header("Time (UTC)", "Event")]
    for event in (data.get("events") or [])[:_MAX_TIMELINE_ROWS]:
        color = _EVENT_COLORS.get(event.get("type"), _INK)
        message = escape(str(event.get("msg", "")))
        rows.append(
            [
                _text(event.get("ts"), _SMALL),
                Paragraph(f'<font color="{color}">{message}</font>', _SMALL),
            ]
        )
    story.append(_table(rows, [_WIDTH * 0.24, _WIDTH * 0.76], long=True))

    story.append(Paragraph("Final Verdict", _H1))
    story.append(_verdict_banner(result))
    story.append(Spacer(1, 6))
    story.append(
        _meta_table(
            [
                ("Verifications run", len(history)),
                ("Passed", passed),
                ("Failed", len(history) - passed),
                ("Overall result", result),
            ]
        )
    )
    _build(path, story, "Firmware Brownout Report")
