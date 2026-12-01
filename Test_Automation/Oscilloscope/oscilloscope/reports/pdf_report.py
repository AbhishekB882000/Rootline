"""PDF session report (docs/SESSION_LOGGING_AND_REPORTS.md §4), built with ReportLab like the other
tools' reports. Generated from the stored session (read-only) and the stored waveform files, whose
SHA-256 is re-checked so the report can only cite unchanged data."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.shapes import Drawing, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from oscilloscope.iec61851 import DISCLAIMER
from oscilloscope.models.test_result import OverallStatus
from oscilloscope.session_logger.store import SessionReader
from oscilloscope.waveform.storage import WaveformIntegrityError, load_waveform

SAFETY = ("EV charging equipment has hazardous mains voltages and, for DC chargers, high-voltage DC. Only qualified "
          "personnel should take measurements. Use rated probes referenced to PE; this module only measures.")
STATUS_COLOURS = {"PASS": colors.HexColor("#1a7f37"), "FAIL": colors.HexColor("#cf222e"),
                  "NOT_TESTED": colors.HexColor("#9a6700"), "ERROR": colors.HexColor("#8250df")}


def overall(results: list[dict[str, Any]]) -> OverallStatus:
    statuses = [r["status"] for r in results]
    if "FAIL" in statuses:
        return OverallStatus.FAIL
    if not statuses or any(s in ("NOT_TESTED", "ERROR") for s in statuses):
        return OverallStatus.INCOMPLETE
    return OverallStatus.PASS


def _esc(text: object) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _fmt(value: float | None, unit: str) -> str:
    if value is None:
        return "—"
    return f"{value:.6g} {unit}".strip()


def _plot(path: Path, sha: str, title: str) -> Drawing | Paragraph:
    try:
        wf = load_waveform(path, sha)
    except WaveformIntegrityError as exc:
        return Paragraph(f"<font color='#cf222e'><b>Waveform integrity check failed:</b> {_esc(exc)}</font>",
                         getSampleStyleSheet()["BodyText"])
    t, v = wf.times(), wf.samples
    step = max(1, v.size // 800)
    n = (v.size // step) * step
    tt = t[:n].reshape(-1, step)[:, 0] * 1e3
    vmax, vmin = v[:n].reshape(-1, step).max(1), v[:n].reshape(-1, step).min(1)
    drawing = Drawing(24 * cm, 6.5 * cm)
    plot = LinePlot()
    plot.x, plot.y, plot.width, plot.height = 1.5 * cm, 1 * cm, 21.5 * cm, 4.8 * cm
    plot.data = [list(zip(tt.tolist(), vmax.tolist())), list(zip(tt.tolist(), vmin.tolist()))]
    for i in range(2):
        plot.lines[i].strokeColor = colors.HexColor("#0a8394")
        plot.lines[i].strokeWidth = 0.5
    plot.xValueAxis.labelTextFormat = "%.2f"
    plot.yValueAxis.labelTextFormat = "%.1f"
    drawing.add(plot)
    drawing.add(String(1.5 * cm, 6 * cm, f"{title}  (ms / V){'  — SIMULATED' if wf.simulated else ''}",
                       fontSize=8))
    return drawing


def write_pdf(reader: SessionReader, path: Path) -> Path:
    s = reader.session()
    results, events = reader.results(), reader.events()
    instruments, configs = reader.instruments(), reader.configurations()
    measurements, waveforms = reader.measurements(), {w["waveform_id"]: w for w in reader.waveforms()}
    simulated = s["origin"] != "HARDWARE" or any(r["origin"] == "SIMULATED" for r in results)
    styles = getSampleStyleSheet()
    small = ParagraphStyle("small", parent=styles["BodyText"], fontSize=7.5, leading=9)
    body = ParagraphStyle("body", parent=styles["BodyText"], fontSize=9, leading=11)

    def page(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        if simulated:
            canvas.setFont("Helvetica-Bold", 70)
            canvas.setFillColor(colors.Color(0.8, 0.1, 0.1, alpha=0.12))
            canvas.translate(doc.pagesize[0] / 2, doc.pagesize[1] / 2)
            canvas.rotate(30)
            canvas.drawCentredString(0, 0, "SIMULATED")
            canvas.restoreState()
            canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.grey)
        canvas.drawString(1.5 * cm, 1 * cm, f"{s['id']} · {DISCLAIMER}")
        canvas.drawRightString(doc.pagesize[0] - 1.5 * cm, 1 * cm, f"Page {doc.page}")
        canvas.restoreState()

    def table(rows: list[list[Any]], widths: list[float] | None = None, status_col: int | None = None) -> Table:
        data = [[Paragraph(_esc(c), small) for c in row] for row in rows]
        tbl = Table(data, colWidths=widths, repeatRows=1)
        style = [("GRID", (0, 0), (-1, -1), 0.25, colors.lightgrey),
                 ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e3f6f8")), ("VALIGN", (0, 0), (-1, -1), "TOP")]
        if status_col is not None:
            for i, row in enumerate(rows[1:], start=1):
                colour = STATUS_COLOURS.get(str(row[status_col]))
                if colour is not None:
                    style.append(("TEXTCOLOR", (status_col, i), (status_col, i), colour))
        tbl.setStyle(TableStyle(style))
        return tbl

    story: list[Any] = []
    title = "Oscilloscope CP test report" + (" — SIMULATED" if simulated else "")
    story += [Paragraph(_esc(title), styles["Title"]),
              Paragraph(f"Session <b>{_esc(s['id'])}</b> · {_esc(s['date'])} · operator {_esc(s['operator'])} · "
                        f"status {_esc(s['status'])} · origin {_esc(s['origin'])}", body),
              Paragraph(f"Application {_esc(s['app_version'])} · module {_esc(s['module_version'])} · "
                        f"start {_esc(s['start'])} · end {_esc(s['end'] or '—')}", body),
              Spacer(1, 6), Paragraph(f"<b>Safety:</b> {_esc(SAFETY)}", small), Spacer(1, 8)]
    # instrument
    story.append(Paragraph("Instrument", styles["Heading2"]))
    rows = [["Manufacturer", "Model", "Serial", "Firmware", "Interface", "Resource", "Simulated"]]
    rows += [[i["manufacturer"], i["model"], i["serial"], i["firmware"], i["interface"], i["resource"],
              "YES" if i["simulated"] else "no"] for i in instruments]
    story.append(table(rows))
    if instruments:
        caps = json.loads(instruments[-1]["capabilities_json"])
        cap_rows = [["Capability", "Supported", "Note"]] + [
            [k, "yes" if caps.get(k) else "no", caps.get("notes", {}).get(k, "")]
            for k in ("live_waveform", "multi_channel", "auto_measurements", "trigger_config", "screenshot",
                      "waveform_export", "single_trigger", "autoscale")]
        story += [Spacer(1, 4), table(cap_rows, [5 * cm, 2.5 * cm, 17 * cm])]
    # configuration
    story.append(Paragraph("Test configuration", styles["Heading2"]))
    cfg_rows = [["Time", "Channel", "V/div", "Offset", "Coupling", "Probe", "s/div", "Trigger", "Record", "Mode"]]
    for c in configs:
        cfg_rows.append([c["timestamp"][11:23], c["channel"] or "", _fmt(c["v_div"], "V"), _fmt(c["offset"], "V"),
                         c["coupling"] or "", f"{c['probe_atten']:g}×" if c["probe_atten"] else "",
                         _fmt(c["t_div"], "s"), c["trigger_json"] or "", c["record_length"] or "", c["acq_mode"] or ""])
    story.append(table(cfg_rows))
    # summary
    verdict = overall(results)
    counts = {k: sum(r["status"] == k for r in results) for k in ("PASS", "FAIL", "NOT_TESTED", "ERROR")}
    story += [Paragraph("Executive summary", styles["Heading2"]),
              table([["Total", "Passed", "Failed", "Not tested", "Errors", "Overall"],
                     [len(results), counts["PASS"], counts["FAIL"], counts["NOT_TESTED"], counts["ERROR"],
                      verdict.value]], status_col=5)]
    if any(not r["limit_verified"] for r in results):
        story.append(Paragraph("<b>UNVERIFIED LIMIT</b>: results marked so were evaluated against limits not yet "
                               "checked against the standard (verified: false in test_limits.json).", small))
    # results
    story.append(Paragraph("Results", styles["Heading2"]))
    res_rows = [["Test", "Name", "Clause", "Expected", "Measured", "Tolerance", "Status", "Limit", "Message"]]
    for r in results:
        res_rows.append([r["test_id"], r["name"], r["clause"], r["expected"], _fmt(r["measured"], r["unit"]),
                         r["tolerance"], r["status"], "verified" if r["limit_verified"] else "UNVERIFIED LIMIT",
                         r["message"]])
    story.append(table(res_rows, [1.6 * cm, 3.4 * cm, 2.2 * cm, 3.2 * cm, 2.6 * cm, 2.6 * cm, 2 * cm, 2.3 * cm,
                                  5.6 * cm], status_col=6))
    # measurements
    if measurements:
        story.append(Paragraph("Measurement summary (software values; instrument values are cross-checks only)",
                               styles["Heading2"]))
        m_rows = [["Test", "Name", "Channel", "Value", "Source", "Status", "Note"]]
        m_rows += [[m["test_id"] or "", m["name"], m["channel"], _fmt(m["value"], m["unit"]), m["source"], m["status"],
                    m["message"]] for m in measurements]
        story.append(table(m_rows))
    # waveforms
    story += [PageBreak(), Paragraph("Waveforms", styles["Heading2"])]
    for r in results:
        w = waveforms.get(r["waveform_id"]) if r["waveform_id"] else None
        if w is None:
            continue
        story.append(KeepTogether([
            Paragraph(f"<b>{_esc(r['test_id'])}</b> {_esc(r['name'])} — {_esc(r['status'])} · waveform "
                      f"{_esc(w['waveform_id'])} · SHA-256 {_esc(w['sha256'])}", small),
            _plot(reader.folder / w["file_path"], w["sha256"], f"{r['test_id']} {w['channel']}"), Spacer(1, 6)]))
    # warnings and event log
    problems = [e for e in events if e["level"] in ("WARNING", "ERROR")]
    story.append(Paragraph("Warnings and communication errors", styles["Heading2"]))
    story.append(table([["Time", "Level", "Category", "Message"]] +
                       [[e["timestamp"], e["level"], e["category"], e["message"]] for e in problems])
                 if problems else Paragraph("None.", body))
    story += [PageBreak(), Paragraph("Appendix: full event log", styles["Heading2"]),
              table([["Time", "Level", "Category", "Message"]] +
                    [[e["timestamp"], e["level"], e["category"], e["message"]] for e in events],
                    [4.5 * cm, 1.8 * cm, 2.8 * cm, 16 * cm]),
              Spacer(1, 10), Paragraph(f"<b>Disclaimer:</b> {_esc(DISCLAIMER)}", body)]
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(path), pagesize=landscape(A4), leftMargin=1.5 * cm, rightMargin=1.5 * cm,
                            topMargin=1.5 * cm, bottomMargin=1.6 * cm, title=title, author=s["operator"],
                            subject=s["id"])
    doc.build(story, onFirstPage=page, onLaterPages=page)
    return path
