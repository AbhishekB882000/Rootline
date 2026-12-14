"""PDF report (ReportLab, A4 portrait), same layout as the Bluetooth ATE validation report:

cover banner + automation summary + test statistics, results by group, test verification
history, failures and errors, graphs, complete event timeline, final result. Header and footer
on every page.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from ..core.model import TestResult
from ..util import fmt
from . import plots
from .model import (ERROR, INFO, MUTED, ORDER, OVERALL_TONE, SUCCESS, VERDICT_TONE, WARNING, RunReport, build,
                    clip, clock, duration, stamp)

HEADER_TEXT = "EXICOM EVAC Testing Validation Report"
BANNER_TEXT = "EXICOM EVAC Testing"


def _text(value: object) -> str:
    """Escape for Paragraph markup and keep to the built-in fonts' character set."""
    text = str(value)
    for a, b in (("→", "->"), ("←", "<-"), ("✓", "OK"), ("✕", "x"), ("≤", "<="), ("≥", ">="), ("−", "-"),
                 ("Δ", "d"), ("Ω", "Ohm"), ("–", "-")):
        text = text.replace(a, b)
    text = text.encode("cp1252", errors="replace").decode("cp1252")
    return escape(text)


def write_pdf(run_dir: Path, catalogue: Any, results: list[TestResult], profile: dict[str, Any]) -> Path | None:
    try:
        from reportlab.lib import colors
        from reportlab.lib.enums import TA_CENTER
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import cm
        from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                        TableStyle)
    except ImportError:
        return None

    rep: RunReport = build(run_dir, catalogue, results, profile)
    path = Path(run_dir) / "report.pdf"

    TEAL = colors.HexColor("#00BFA6")
    TEAL_DARK = colors.HexColor("#00A08B")
    BANNER = colors.HexColor("#059669")
    NAVY = colors.HexColor("#1E3A5F")
    INK = colors.HexColor("#1F2937")
    LABEL = colors.HexColor("#9CA3AF")
    GRID = colors.HexColor("#E5E7EB")
    ROW_ALT = colors.HexColor("#F9FAFB")
    PASS_BG = colors.HexColor("#ECFDF5")
    FAIL_BG = colors.HexColor("#FEF2F2")
    WARN_BG = colors.HexColor("#FFFBEB")
    HEX = {SUCCESS: "#059669", ERROR: "#DC2626", WARNING: "#D97706", INFO: "#1F2937", MUTED: "#6B7280"}
    TONE_BG = {SUCCESS: PASS_BG, ERROR: FAIL_BG, WARNING: WARN_BG, INFO: ROW_ALT, MUTED: ROW_ALT}

    page_w, page_h = A4
    margin = 2 * cm
    content_w = page_w - 2 * margin

    base = getSampleStyleSheet()["Normal"]

    def style(name: str, **kw: Any) -> ParagraphStyle:
        return ParagraphStyle(name, parent=base, **{"fontName": "Helvetica", "fontSize": 9, "leading": 12,
                                                     "textColor": INK, **kw})

    st = {
        "body": style("body", fontSize=10, leading=15),
        "cell": style("cell", fontSize=8.5, leading=11),
        "small": style("small", fontSize=7.5, leading=9.5),
        "muted": style("muted", fontSize=8, leading=10.5, textColor=colors.HexColor("#6B7280")),
        "mono": style("mono", fontName="Courier", fontSize=7.5, leading=10),
        "key": style("key", fontName="Helvetica-Bold", textColor=LABEL, fontSize=9.5),
        "value": style("value", fontSize=10),
        "head": style("head", fontName="Helvetica-Bold", fontSize=8.5, textColor=colors.white),
        "h1": style("h1", fontName="Helvetica-Bold", fontSize=17, leading=22, textColor=TEAL, spaceAfter=4),
        "h2": style("h2", fontName="Helvetica-Bold", fontSize=11, leading=15, spaceBefore=12, spaceAfter=6),
        "banner": style("banner", fontName="Helvetica-Bold", fontSize=30, leading=36, textColor=colors.white,
                        alignment=TA_CENTER),
        "stat_label": style("stat_label", fontName="Helvetica-Bold", fontSize=7.5, textColor=LABEL,
                            alignment=TA_CENTER),
        "stat": style("stat", fontName="Helvetica-Bold", fontSize=20, leading=26, alignment=TA_CENTER),
        "verdict": style("verdict", fontName="Helvetica-Bold", fontSize=34, leading=42, alignment=TA_CENTER),
    }

    def coloured(text: str, tone: str, bold: bool = True) -> str:
        inner = f"<b>{text}</b>" if bold else text
        return f'<font color="{HEX.get(tone, HEX[INFO])}">{inner}</font>'

    def verdict_markup(v: str) -> str:
        return coloured(_text(v), VERDICT_TONE.get(v, INFO))

    def section(title: str) -> list:
        rule = Table([[""]], colWidths=[content_w], rowHeights=[2])
        rule.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.6, GRID)]))
        return [Paragraph(_text(title), st["h1"]), rule, Spacer(1, 8)]

    def header_table(cells: list[str], widths: list[float], rows: list[list], colour: Any) -> Table:
        head = [Paragraph(_text(c), st["head"]) for c in cells]
        table = Table([head, *rows], colWidths=[content_w * w for w in widths], repeatRows=1)
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colour),
            ("GRID", (0, 0), (-1, -1), 0.5, GRID),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ROW_ALT]),
        ]))
        return table

    def diag_table(d: dict, title: str = "") -> list:
        """Nature of error / Possible cause / Required rectification."""
        rows = [[Paragraph(f'<font color="#991B1B"><b>{h}</b></font>', st["small"]),
                 Paragraph(_text(d.get(k) or "-"), st["cell"])]
                for k, h in (("nature", "Nature of error"), ("cause", "Possible cause"),
                             ("fix", "Required rectification"))]
        t = Table(rows, colWidths=[content_w * 0.24, content_w * 0.76])
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, GRID), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#FEF2F2")),
                               ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
        return ([Paragraph(f"<b>{_text(title)}</b>", st["cell"])] if title else []) + [t, Spacer(1, 5)]

    def observations(r: TestResult) -> list:
        out: list = []
        for i, o in enumerate(r.observations, 1):
            out += diag_table(o, f"Observation {i}")
        return out

    c = rep.counts
    overall_tone = OVERALL_TONE.get(rep.overall, INFO)
    cfg = rep.profile.get("cfg") or {}
    rate = f"{rep.pass_rate:.0f}%" if rep.pass_rate is not None else "-"

    # ---- cover -------------------------------------------------------------
    banner = Table([[Paragraph(BANNER_TEXT, st["banner"])]], colWidths=[page_w], rowHeights=[4.4 * cm])
    banner.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), BANNER), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    groups = ", ".join(g.group for g in rep.groups) or "-"
    intro = (f"The <b>EVAC Testing</b> run validates the <b>{_text(rep.variant)}</b> charger against the R&amp;D "
             f"test catalogue: <b>{len(rep.latest)} test(s)</b> from <b>{len(rep.groups)} group(s)</b> "
             f"({_text(groups)}). Each test drives the charger over UART, BLE, OCPP and the bench instruments and is "
             "judged against the limits in the catalogue or the profile. Cleanup runs after every test, and a failed "
             "test never stops the run.")
    if rep.sim:
        intro += (" <b>Dry run:</b> every instrument and the charger were simulated, and times are virtual; no "
                  "result in this report comes from hardware.")
    meta = [
        ("Automation", "EVAC Testing"),
        ("Overall Result", coloured(_text(rep.overall), overall_tone)),
        ("Charger", _text(rep.device)),
        ("Mode", coloured("SIMULATED dry run", WARNING) if rep.sim else "Bench (real instruments)"),
        ("Profile", _text(rep.profile.get("name") or "-")),
        ("Expected FW Version", _text(cfg.get("expected_fw") or "(not set in the profile)")),
        ("Start Time", stamp(rep.start)),
        ("End Time", stamp(rep.end)),
        ("Total Duration", duration(rep.duration_s) + (" (virtual time)" if rep.sim else "")),
        ("Tests in Run", _text(rep.tests_in_run_text)),
        ("Results Folder", f'<font name="Courier" size="8">{_text(rep.folder)}<br/>'
                           f'{_text(", ".join(rep.raw_logs) or "-")}</font>'),
    ]
    meta_t = Table([[Paragraph(_text(k), st["key"]), Paragraph(v, st["value"])] for k, v in meta],
                   colWidths=[content_w * 0.3, content_w * 0.7])
    meta_style = [("GRID", (0, 0), (-1, -1), 0.5, GRID), ("BACKGROUND", (0, 0), (0, -1), ROW_ALT),
                  ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 6),
                  ("BOTTOMPADDING", (0, 0), (-1, -1), 6), ("LEFTPADDING", (0, 0), (-1, -1), 10),
                  ("BACKGROUND", (0, 1), (-1, 1), TONE_BG[overall_tone])]
    meta_t.setStyle(TableStyle(meta_style))

    cards = [
        ("Tests", str(len(rep.latest)), INFO, ROW_ALT),
        ("Passed", str(c["PASS"]), SUCCESS, PASS_BG),
        ("Failed", str(c["FAIL"]), ERROR if c["FAIL"] else INFO, FAIL_BG if c["FAIL"] else ROW_ALT),
        ("Errors", str(c["ERROR"]), ERROR if c["ERROR"] else INFO, FAIL_BG if c["ERROR"] else ROW_ALT),
        ("Skipped", str(c["SKIPPED"]), INFO, ROW_ALT),
        ("Not Run", str(c["NOT RUN"]), WARNING if c["NOT RUN"] else INFO, ROW_ALT),
        ("Retests", str(rep.retests), WARNING if rep.retests else INFO, ROW_ALT),
        ("Pass Rate", rate, SUCCESS if rep.pass_rate == 100 else (ERROR if rep.pass_rate is not None else INFO),
         PASS_BG if rep.pass_rate == 100 else ROW_ALT),
    ]
    stats = Table([[Paragraph(_text(lbl), st["stat_label"]) for lbl, *_ in cards],
                   [Paragraph(coloured(_text(v), tone, bold=False), st["stat"]) for _l, v, tone, _bg in cards]],
                  colWidths=[content_w / len(cards)] * len(cards))
    stats_style = [("GRID", (0, 0), (-1, -1), 0.5, GRID), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                   ("TOPPADDING", (0, 0), (-1, 0), 8), ("BOTTOMPADDING", (0, 0), (-1, 0), 8),
                   ("TOPPADDING", (0, 1), (-1, 1), 9), ("BOTTOMPADDING", (0, 1), (-1, 1), 11)]
    stats_style += [("BACKGROUND", (i, 0), (i, -1), bg) for i, (*_r, bg) in enumerate(cards)]
    stats.setStyle(TableStyle(stats_style))

    story: list[Any] = [banner, Spacer(1, 14), *section("Automation Summary"), Paragraph(intro, st["body"]),
                        Spacer(1, 8), meta_t, Spacer(1, 6),
                        KeepTogether([Paragraph("Test Statistics", st["h2"]), stats]), PageBreak()]

    # ---- results by group --------------------------------------------------
    grows = []
    for g in rep.groups:
        grows.append([Paragraph(f"<b>{_text(g.group)}</b>", st["cell"]), Paragraph(str(g.total), st["cell"])]
                     + [Paragraph(coloured(str(g.counts[v]), VERDICT_TONE[v]) if g.counts[v] else "0", st["cell"])
                        for v in ORDER]
                     + [Paragraph(f"{g.pass_rate:.0f}%" if g.pass_rate is not None else "-", st["cell"])])
    story += section("Results by Group")
    if grows:
        story.append(header_table(["Group", "Tests", "Pass", "Fail", "Error", "Skipped", "Not Run", "Pass Rate"],
                                  [0.16, 0.1, 0.11, 0.11, 0.11, 0.12, 0.12, 0.17], grows, TEAL))
    else:
        story.append(Paragraph("No test was run.", st["muted"]))
    story.append(Spacer(1, 16))

    # ---- verification history ------------------------------------------------
    story += section("Test Verification History")
    if rep.results:
        hrows, hstyle = [], []
        for i, r in enumerate(rep.results, 1):
            v = r.verdict.value
            name = f"<b>{_text(r.name)}</b>"
            if r.trigger:
                name += f'<br/><font color="#6B7280">after {_text(r.trigger)}</font>'
            if r.reason and v != "PASS":
                name += f'<br/><font color="#6B7280">{_text(r.reason[:180])}</font>'
            hrows.append([
                Paragraph(str(i), st["small"]),
                Paragraph(_text(r.id), st["mono"]),
                Paragraph(name, st["small"]),
                Paragraph(_text(clip(r.measured_text(), 140)), st["small"]),
                Paragraph(_text(clip(r.limits_text(), 140)), st["small"]),
                Paragraph(verdict_markup(v), st["small"]),
                Paragraph(f'<font color="#D97706"><b>{r.attempt}</b></font>' if r.attempt > 1 else "1", st["small"]),
                Paragraph(duration(r.duration_s) if r.duration_s else "-", st["small"]),
                Paragraph(_text(stamp(r.finished or r.started)), st["mono"]),
            ])
            tone = VERDICT_TONE.get(v, INFO)
            hstyle.append(("BACKGROUND", (5, i), (5, i), TONE_BG[tone]))
            if v in ("FAIL", "ERROR"):
                hstyle.append(("BACKGROUND", (0, i), (-1, i), FAIL_BG))
        ht = header_table(["#", "ID", "Test", "Measured", "Limit", "Result", "Att.", "Duration", "Timestamp"],
                          [0.04, 0.09, 0.2, 0.16, 0.16, 0.08, 0.05, 0.095, 0.125], hrows, NAVY)
        ht.setStyle(TableStyle(hstyle))
        story.append(ht)
    else:
        story.append(Paragraph("No test was run.", st["muted"]))

    # ---- test descriptions ------------------------------------------------------
    if rep.described:
        story += [PageBreak(), *section("Test Descriptions")]
        drows = [[Paragraph(_text(r.id), st["mono"]),
                  Paragraph(f"<b>{_text(r.name)}</b><br/>" + (_text(r.description) if r.description else
                            '<font color="#D97706">No description in the catalogue.</font>'), st["cell"])]
                 for r in rep.described]
        story.append(header_table(["Test", "What is tested"], [0.22, 0.78], drows, NAVY))

    # ---- CP sequence (scope.cp_capture) ------------------------------------------
    from reportlab.graphics.charts.lineplots import LinePlot
    from reportlab.graphics.shapes import Drawing, String
    from reportlab.platypus import Image

    from . import sequence as seqmod

    def wave_drawing(row: dict[str, Any]) -> Any:
        ch = seqmod.chart(row)
        if ch is None:
            return Paragraph("No waveform data.", st["muted"])
        d = Drawing(content_w, 5.0 * cm)
        lp = LinePlot()
        lp.x, lp.y, lp.width, lp.height = 1.2 * cm, 0.9 * cm, content_w - 1.6 * cm, 3.4 * cm
        lp.data = [ch["series"][0]["points"]]
        lp.lines[0].strokeColor = colors.HexColor(plots.SERIES_COLORS[0])
        lp.lines[0].strokeWidth = 0.8
        ys = [p[1] for p in ch["series"][0]["points"]]
        lo, hi = min(min(ys), 0.0), max(max(ys), 0.0)
        lp.yValueAxis.valueMin, lp.yValueAxis.valueMax = lo - 1, hi + 1
        for ax in (lp.xValueAxis, lp.yValueAxis):
            ax.labels.fontName = "Helvetica"
            ax.labels.fontSize = 6.5
            ax.labels.fillColor = colors.HexColor("#6B7280")
            ax.strokeColor = colors.HexColor("#C2C2C2")
        lp.yValueAxis.visibleGrid = True
        lp.yValueAxis.gridStrokeColor = GRID
        d.add(lp)
        d.add(String(lp.x + lp.width / 2, 0.05 * cm, "time (ms)", fontName="Helvetica", fontSize=7,
                     textAnchor="middle", fillColor=colors.HexColor("#6B7280")))
        d.add(String(lp.x, lp.y + lp.height + 0.45 * cm, "CP (V)", fontName="Helvetica", fontSize=7,
                     fillColor=colors.HexColor("#6B7280")))
        return d

    def shot(rel: str) -> Any:
        p = Path(run_dir) / (rel or "")
        if not rel or not p.is_file():
            return None
        try:
            img = Image(str(p))
            ratio = img.imageHeight / float(img.imageWidth or 1)
            img.drawWidth, img.drawHeight = content_w * 0.7, content_w * 0.7 * ratio
            return img
        except Exception:
            return None

    def lines_table(title: str, lines: list, total: int | None = None) -> list:
        if not lines:
            return []
        more = f" (last {len(lines)} of {total})" if total is not None and total > len(lines) else ""
        rows = [[Paragraph(clock(t), st["mono"]), Paragraph(_text(clip(x, 200)), st["mono"])] for t, x in lines]
        return [Paragraph(_text(title + more), st["h2"]), header_table(["Time", "Line"], [0.12, 0.88], rows, NAVY)]

    for s in seqmod.build(Path(run_dir), sorted(rep.latest.values(), key=lambda r: r.started or 0)):
        r = s.result
        rated = f"{s.rated_a:g} A" if s.rated_a is not None else "not read"
        exp = f"{s.expected_duty:.2f} %" if s.expected_duty is not None else "-"
        story += [PageBreak(), *section(f"CP Sequence: {r.id}")]
        story.append(Paragraph(f"{verdict_markup(r.verdict.value)} &nbsp; <b>{_text(r.name)}</b>. Rated current (BLE 0x4F): "
                               f"<b>{_text(rated)}</b>; expected PWM duty (IEC 61851-1, I / 0.6): <b>{_text(exp)}</b>. "
                               + ("<b>SIMULATED</b> waveforms. " if r.simulated else "")
                               + "Each row is one scope acquisition after the step named; '-' = not measurable on a DC level.",
                               st["cell"]))
        if r.description:
            story.append(Paragraph(f"<b>What is tested:</b> {_text(r.description)}", st["cell"]))
        story += observations(r)
        story.append(Spacer(1, 6))
        heads = ["#", "Step", "EV", "PWM"] + [_text(h).replace(" (", "<br/>(") for _k, h in seqmod.PARAM_HEADERS]
        srows, sstyle = [], []
        for i, row in enumerate(s.rows, 1):
            srows.append([Paragraph(str(row.get("n")), st["small"]), Paragraph(_text(row.get("label", "")), st["small"]),
                          Paragraph(_text(row.get("ev_state") or "-"), st["small"]),
                          Paragraph("<b>ON</b>" if row.get("pwm") else "off", st["small"])]
                         + [Paragraph(_text(seqmod.fmt_param(row, k)), st["small"]) for k, _h in seqmod.PARAM_HEADERS])
            if row.get("pwm"):
                sstyle.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#EFF6FF")))
        head7 = ParagraphStyle("head7", parent=st["head"], fontSize=6.5, leading=8)
        head = [Paragraph(h, head7) for h in heads]
        widths = [0.035, 0.185, 0.045, 0.06] + [0.067] * 10
        stable = Table([head, *srows], colWidths=[content_w * w for w in widths], repeatRows=1)
        stable.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), NAVY), ("GRID", (0, 0), (-1, -1), 0.5, GRID),
                                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("FONTSIZE", (0, 0), (-1, -1), 7),
                                    ("LEFTPADDING", (0, 0), (-1, -1), 2), ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                                    *sstyle]))
        story.append(stable)
        story.append(Paragraph("Waveforms", st["h2"]))
        for row in s.rows:
            files = ", ".join(x for x in (row.get("csv"), row.get("png")) if x)
            block: list[Any] = [Paragraph(f"<b>{_text(row.get('label', ''))}</b> - EV "
                                          f"{_text(row.get('ev_state') or '-')}, {_text(seqmod.summary(row))}", st["cell"]),
                                wave_drawing(row), Paragraph(f'<font name="Courier" size="7">{_text(files)}</font>', st["muted"])]
            img = shot(row.get("png") or "")
            if img is not None:
                block.append(img)
            story.append(KeepTogether(block))
            story.append(Spacer(1, 6))
        lg = s.logs
        steps_rows = [[Paragraph(_text(st_.get("t", "")), st["mono"]), Paragraph(_text(("" if st_.get("section") in (None, "steps") else st_["section"] + ": ") + clip(st_.get("src", ""), 110)), st["mono"]),
                       Paragraph(coloured("OK", SUCCESS) if st_.get("ok") else coloured("FAILED", ERROR), st["small"]),
                       Paragraph(_text(st_.get("dt", "")), st["small"]),
                       Paragraph(_text(clip(st_.get("error", ""), 140)), st["small"])] for st_ in s.steps]
        story += [Paragraph("Sequence log", st["h2"]),
                  header_table(["t (s)", "Step", "Result", "Took (s)", "Error"], [0.08, 0.5, 0.1, 0.1, 0.22], steps_rows, NAVY)]
        uart_txt = (f"{lg.uart_total} UART line(s), {len(lg.uart_alarms)} alarm line(s)" if lg.has_uart_log
                    else "no UART log in this run")
        ble_txt = (f"{lg.ble_total} BLE frame(s) ({lg.ble_tx} sent, {lg.ble_rx} received)" if lg.has_ble_log
                   else "no BLE log in this run")
        story += [Paragraph("Logs summary", st["h2"]),
                  Paragraph(_text(f"While {r.id} ran: {uart_txt}; {ble_txt}. Full logs: uart.log, ble.log, events.jsonl "
                                  "in the results folder."), st["cell"])]
        story += lines_table("UART alarms", lg.uart_alarms)
        story += lines_table("UART: state, session, PWM and relay lines", lg.uart_key, lg.uart_key_total)
        story += lines_table("BLE frames", lg.ble_lines, lg.ble_total)
        story += lines_table("Test log", lg.test_log)

    # ---- cross-interface data sync (TC_02) -------------------------------------
    if rep.sync:
        from .sync_view import tables as sync_tables
        story += [PageBreak(), *section("Cross-Interface Data Sync"),
                  Paragraph(f"Test {_text(rep.sync.get('test') or '')}. Raw data: sync.json, ble.log, ocpp.jsonl, "
                            "rms.jsonl.", st["muted"])]
        for b in sync_tables(rep.sync):
            story.append(Paragraph(_text(b["title"]), st["h2"]))
            if b.get("note"):
                story.append(Paragraph(_text(b["note"]), st["muted"]))
            if "diag" in b:
                for i, d in enumerate(b["diag"], 1):
                    story += diag_table(d, f"Problem {i}")
                continue
            rows = [[Paragraph(coloured(_text(t), tn, bold=tn not in (INFO, MUTED)), st["cell"]) for t, tn in row]
                    for row in b["rows"]]
            story += [header_table(b["head"], b["widths"], rows, NAVY), Spacer(1, 6)]

    # ---- failures and errors --------------------------------------------------
    if rep.problems:
        story += [PageBreak(), *section("Failures, Errors and Tests Not Run")]
        for r in rep.problems:
            v = r.verdict.value
            block: list[Any] = [Paragraph(f"{verdict_markup(v)} &nbsp; <b>{_text(r.id)}</b> {_text(r.name)}", st["h2"])]
            if r.description:
                block.append(Paragraph(f"<b>Test purpose:</b> {_text(r.description)}", st["muted"]))
            block += diag_table(r.diagnosis or {"nature": r.reason}) + observations(r)
            block += [Paragraph(f"Recorded reason: {_text(r.reason or '-')}", st["muted"]), Spacer(1, 5)]
            if r.judges:
                jrows = []
                for j in r.judges:
                    jv = "PASS" if j.passed else "FAIL" if j.passed is False else "ERROR"
                    jrows.append([Paragraph(_text(j.src), st["mono"]), Paragraph(_text(fmt(j.measured))[:200], st["small"]),
                                  Paragraph(_text(j.limit or "-"), st["small"]),
                                  Paragraph(verdict_markup(jv), st["small"]),
                                  Paragraph(_text(j.detail or ""), st["small"])])
                block.append(header_table(["Judge", "Measured", "Limit", "Result", "Detail"],
                                          [0.3, 0.18, 0.18, 0.09, 0.25], jrows, NAVY))
            story.append(KeepTogether(block))
            failed_steps = [s for s in r.steps if s.get("ok") is False]
            for s in failed_steps[:5]:
                story.append(Paragraph(f'{coloured("Step failed:", ERROR)} <font name="Courier" size="8">'
                                       f'{_text(s.get("src", ""))}</font> - {_text(str(s.get("error", ""))[:300])}',
                                       st["cell"]))
            for n in r.notes[:8]:
                story.append(Paragraph(f"&bull; {_text(n[:300])}", st["muted"]))
            story.append(Spacer(1, 10))

    # ---- observations (not failed, but something to look at) ---------------------
    if rep.findings:
        story += [PageBreak(), *section("Observations"),
                  Paragraph("Tests that did not fail but recorded something that needs attention.", st["muted"])]
        for r in rep.findings:
            story.append(Paragraph(f"{verdict_markup(r.verdict.value)} &nbsp; <b>{_text(r.id)}</b> {_text(r.name)}", st["h2"]))
            story += (diag_table(r.diagnosis) if r.diagnosis else []) + observations(r)

    # ---- graphs ----------------------------------------------------------------
    charts = []
    for r in rep.results:
        try:
            ch = plots.build(r)
        except Exception:
            ch = None
        if ch:
            charts.append(ch)
    if charts:
        from reportlab.graphics.charts.lineplots import LinePlot
        from reportlab.graphics.shapes import Drawing, Rect, String
        story += [PageBreak(), *section("Graphs")]
        for ch in charts[:40]:
            d = Drawing(content_w, 6.4 * cm)
            lp = LinePlot()
            lp.x, lp.y, lp.width, lp.height = 1.2 * cm, 1.2 * cm, content_w - 1.6 * cm, 4.4 * cm
            lp.data = [s["points"] for s in ch["series"]]
            for i, _s in enumerate(ch["series"]):
                lp.lines[i].strokeColor = colors.HexColor(plots.SERIES_COLORS[i % 3])
                lp.lines[i].strokeWidth = 1.5
            for ax in (lp.xValueAxis, lp.yValueAxis):
                ax.labels.fontName = "Helvetica"
                ax.labels.fontSize = 6.5
                ax.labels.fillColor = colors.HexColor("#6B7280")
                ax.strokeColor = colors.HexColor("#C2C2C2")
            lp.yValueAxis.visibleGrid = True
            lp.yValueAxis.gridStrokeColor = GRID
            d.add(lp)
            d.add(String(lp.x + lp.width / 2, 0.15 * cm, _text(ch["x_label"]), fontName="Helvetica", fontSize=7,
                         textAnchor="middle", fillColor=colors.HexColor("#6B7280")))
            x = 1.2 * cm
            for i, s in enumerate(ch["series"]):
                d.add(Rect(x, 6.0 * cm, 7, 7, fillColor=colors.HexColor(plots.SERIES_COLORS[i % 3]), strokeColor=None))
                d.add(String(x + 10, 6.0 * cm + 1, _text(s["name"]), fontName="Helvetica", fontSize=7, fillColor=INK))
                x += 10 + len(s["name"]) * 4.2 + 14
            story.append(KeepTogether([Paragraph(_text(ch["title"]), st["h2"]), d]))

    # ---- complete event timeline ----------------------------------------------
    trows = []
    for e in rep.events:
        bold = e.tone in (SUCCESS, WARNING, ERROR)
        trows.append([Paragraph(clock(e.t), st["mono"]), Paragraph(coloured(_text(e.message), e.tone, bold), st["cell"])])
    tt = Table([[Paragraph("Time", st["head"]), Paragraph("Event", st["head"])], *trows],
               colWidths=[content_w * 0.12, content_w * 0.88], repeatRows=1)
    tt.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#111111")),
                            ("GRID", (0, 0), (-1, -1), 0.5, GRID), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, ROW_ALT])]))
    story += [PageBreak(), *section("Complete Event Timeline"), tt, PageBreak()]

    # ---- final result -------------------------------------------------------------
    def n(v: int, tone: str) -> str:
        return coloured(str(v), tone) if v else "0"

    frows = [
        ("Start Time", stamp(rep.start), "Tests in Run", str(len(rep.latest))),
        ("End Time", stamp(rep.end), "Groups", str(len(rep.groups))),
        ("Total Time Taken", duration(rep.duration_s), "Retest Attempts", n(rep.retests, WARNING)),
        ("Tests Passed", n(c["PASS"], SUCCESS), "Tests Failed", n(c["FAIL"], ERROR)),
        ("Errors", n(c["ERROR"], ERROR), "Skipped", str(c["SKIPPED"])),
        ("Not Run", n(c["NOT RUN"], WARNING), "Pass Rate",
         coloured(f"{rep.pass_rate:.1f}%", SUCCESS if rep.pass_rate == 100 else ERROR) if rep.pass_rate is not None else "-"),
    ]
    ft = Table([[Paragraph(_text(a), st["key"]), Paragraph(b, st["value"]), Paragraph(_text(cc), st["key"]),
                 Paragraph(d, st["value"])] for a, b, cc, d in frows],
               colWidths=[content_w * w for w in (0.22, 0.28, 0.24, 0.26)])
    ft.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, GRID), ("BACKGROUND", (0, 0), (0, -1), ROW_ALT),
                            ("BACKGROUND", (2, 0), (2, -1), ROW_ALT), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                            ("TOPPADDING", (0, 0), (-1, -1), 9), ("BOTTOMPADDING", (0, 0), (-1, -1), 9)]))
    story.append(KeepTogether([
        *section("Final Result"),
        Paragraph(coloured(_text(rep.overall), overall_tone, bold=False), st["verdict"]),
        Spacer(1, 12), Paragraph("Execution Summary", st["h2"]), ft, Spacer(1, 8),
        Paragraph("Counts use the newest attempt of each test. Pass rate = passed / (passed + failed + errors). "
                  "Overall result: FAIL if any test failed; otherwise STOPPED if the run was stopped; otherwise "
                  "INCOMPLETE if a test ended in ERROR or was not run." + (" Simulated run: not a hardware result." if rep.sim else ""),
                  st["muted"]),
    ]))

    generated = f"Generated {dt.datetime.now():%Y-%m-%d %H:%M:%S}"  # display-only
    right = f"EVAC Testing · {rep.variant} · {rep.serial}" + (" · SIMULATED" if rep.sim else "")

    def decorate(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica-Bold", 9)
        canvas.setFillColor(TEAL_DARK)
        canvas.drawString(margin, page_h - 1.25 * cm, HEADER_TEXT)
        canvas.setFont("Helvetica", 9)
        canvas.setFillColor(LABEL)
        canvas.drawRightString(page_w - margin, page_h - 1.25 * cm, right.encode("cp1252", "replace").decode("cp1252"))
        canvas.setStrokeColor(GRID)
        canvas.line(margin, page_h - 1.45 * cm, page_w - margin, page_h - 1.45 * cm)
        canvas.line(margin, 1.45 * cm, page_w - margin, 1.45 * cm)
        canvas.drawString(margin, 1.0 * cm, f"Page {doc.page}")
        canvas.drawRightString(page_w - margin, 1.0 * cm, generated)
        canvas.restoreState()

    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=margin, rightMargin=margin, topMargin=margin,
                            bottomMargin=margin, title=f"EVAC Testing Report {rep.variant}", author="EVAC Testing")
    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return path
