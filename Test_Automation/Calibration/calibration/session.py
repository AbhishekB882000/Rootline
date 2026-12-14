"""Session records (JSON, written after every change), history, and CSV / PDF reports.

A session file holds the original gains from the moment they are read, so they can be written
back later (Restore original gains) even after a crash or a closed window.

Each job (calibration, accuracy check, restore, factory defaults) is one Rootline session:
{dataRoot}\\CAL\\<YYYY-MM>\\<stem>\\ holds session.json (start, end, status; also listed in
sessions_index.json), <stem>.json (this record) and <stem>.csv / <stem>.pdf (the report).
Records from before Rootline 1.0 (<install>\\sessions\\calibration_*.json) stay listed, read only.
"""
from __future__ import annotations

import csv
import json
import logging
import os
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from rootline_common import naming, timeutil
from rootline_common import paths as rl_paths
from rootline_common.errors import DataRootNotSet
from rootline_common.platform import pid_alive
from rootline_common.session import Session as RootlineSession
from rootline_common.session import close_stale

from .engine import ParamState, Reading, RunState, Status, from_default_pct
from .paths import CODE, LEGACY_SESSIONS_DIR

log = logging.getLogger("calibration")

# a job's result -> the Rootline session status (the verdict itself is in the record and the summary)
ROOTLINE_STATUS = {"PASS": "completed", "FAIL": "completed", "RESTORED": "completed", "ERROR": "failed",
                   "STOPPED": "aborted"}
JOB_SUFFIX = {"calibration": "", "check": "", "restore": "_restore", "defaults": "_defaults"}


def _reading(r: Reading | None) -> dict[str, Any] | None:
    if r is None:
        return None
    return {"reference": r.reference, "charger": r.charger, "difference": r.difference,
            "error_pct": r.error_pct if r.reference else None, "ref_spread_pct": r.ref_spread_pct,
            "chg_spread_pct": r.chg_spread_pct, "samples": r.samples}


def _param(ps: ParamState) -> dict[str, Any]:
    p = ps.param
    return {"id": p.id, "label": p.label, "kind": p.kind, "phase": p.phase, "status": ps.status.value,
            "applicable": ps.applicable, "selected": ps.selected, "meter_parameter": ps.meter_param,
            "reading_command": f"0x{p.reading_code:02X} {p.reading_name}", "gain_command": f"0x{p.gain_code:02X} {p.gain_name}",
            "default_gain_hex": _hex(p.default_gain),
            "final_from_default_pct": from_default_pct(ps.gain, p.default_gain),
            "original_gain": ps.original_gain, "original_gain_hex": _hex(ps.original_gain),
            "final_gain": ps.gain, "final_gain_hex": _hex(ps.gain), "iterations": ps.iterations, "note": ps.note,
            "initial": _reading(ps.initial), "final": _reading(ps.final or ps.last),
            "history": [dict(h) for h in ps.history]}


def _hex(gain: int | None) -> str | None:
    return None if gain is None else f"0x{gain:08X}"


def document(st: RunState, session_id: str) -> dict[str, Any]:
    s = st.settings
    active = st.active()
    counts = st.counts()
    duration = ((st.finished or timeutil.now()) - st.started).total_seconds() if st.started else 0
    return {
        "kind": "Rootline Calibration session", "id": session_id, "mode": st.mode,
        "verify_only": st.verify_only, "status": st.status, "result": st.result, "message": st.message,
        "started": st.started.isoformat(timespec="seconds") if st.started else None,
        "finished": st.finished.isoformat(timespec="seconds") if st.finished else None,
        "duration_s": round(duration, 1), "rounds": st.round,
        "charger": {**st.charger, "phases": "single" if st.single_phase else "three" if st.single_phase is False else "",
                    "detected_phases": st.detected_phases},
        "meter": st.meter,
        "settings": {"accuracy_pct": s.accuracy_pct, "kinds": list(s.kinds), "phases": s.phases,
                     "max_rounds": s.max_rounds, "max_param_iterations": s.max_param_iterations,
                     "samples": s.samples, "sample_interval_s": s.sample_interval_s, "settle_s": s.settle_s,
                     "stability_pct": s.stability_pct, "max_step_pct": s.max_step_pct,
                     "max_total_pct": s.max_total_pct, "max_default_pct": s.max_default_pct,
                     "min_reference": dict(s.min_reference)},
        "other_gains": {k: {**v, "read_hex": _hex(v.get("read")), "default_hex": _hex(v.get("default"))}
                        for k, v in st.other_gains.items()},
        "summary": {"applicable": len(active), "passed": sum(ps.status is Status.PASS for ps in active),
                    "failed": sum(ps.status is not Status.PASS for ps in active),
                    "not_applicable": counts[Status.NOT_APPLICABLE.value], "skipped": counts[Status.SKIPPED.value],
                    "gain_writes": sum(len(ps.history) for ps in st.params.values())},
        "original_gains": {ps.param.id: ps.original_gain for ps in st.params.values() if ps.original_gain is not None},
        "parameters": [_param(ps) for ps in st.params.values()],
        "log": [{"time": t.isoformat(timespec="seconds"), "level": lvl, "text": text} for t, lvl, text in st.log],
    }


def record_path(rs: RootlineSession) -> Path:
    return rs.path(f"{rs.stem}.json")


class SessionStore:
    def __init__(self, legacy: Path | None = LEGACY_SESSIONS_DIR) -> None:
        self.legacy = Path(legacy) if legacy is not None else None

    @staticmethod
    def root() -> Path | None:
        """{dataRoot}\\CAL, or None while no data folder is set."""
        try:
            return rl_paths.data_root() / CODE
        except DataRootNotSet:
            return None

    @staticmethod
    def start(mode: str, job: str, device: str, meta: dict[str, Any] | None = None) -> tuple[RootlineSession, str]:
        """A new Rootline session for one job, and the record id (the stem, plus _restore / _defaults).
        Raises DataRootNotSet / DataRootUnavailable: nothing is written then."""
        rs = RootlineSession.start(CODE, device, meta={"mode": mode, "job": job, **(meta or {})})
        return rs, rs.stem + JOB_SUFFIX.get(job, "")

    @staticmethod
    def save(st: RunState, session_id: str, rs: RootlineSession) -> Path:
        """Rewrite the record (temp file + replace) in the job's session folder. OSError: not saved."""
        path = record_path(rs)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(document(st, session_id), indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
        return path

    @staticmethod
    def finish(rs: RootlineSession, st: RunState, failure: str = "") -> None:
        """End the Rootline session from the job's result (PASS / FAIL / RESTORED: completed,
        ERROR: failed, STOPPED: aborted)."""
        summary = {"result": st.result, "message": st.message}
        status = ROOTLINE_STATUS.get(st.result or "", "failed")
        if failure:
            status, summary["reason"] = "failed", failure
        serial = (st.charger or {}).get("serial")
        if serial:
            rs.add_note("chargerSerial", serial)
        if status == "aborted":
            rs.abort(st.message or "stopped")
        else:
            rs.finish(status, summary)

    def history(self) -> list[dict[str, Any]]:
        """Newest first. A record left 'running' by a process that no longer runs (crash, power
        cut) has its session closed as aborted. Unreadable files are logged and skipped."""
        out = []
        root = self.root()
        if root is not None and root.is_dir():
            for folder in root.glob("*/*"):
                path = folder / f"{folder.name}.json"
                doc = self._read(path)
                if doc is None:
                    continue
                self._close_if_crashed(folder)
                doc["_path"], doc["_folder"] = str(path), str(folder)
                out.append(doc)
        if self.legacy is not None and self.legacy.is_dir():
            for path in self.legacy.glob("calibration_*.json"):
                doc = self._read(path)
                if doc is not None:
                    doc["_path"], doc["_legacy"] = str(path), True
                    out.append(doc)
        out.sort(key=lambda d: d.get("started") or "", reverse=True)
        return out

    @staticmethod
    def _read(path: Path) -> dict[str, Any] | None:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            log.warning("Session record skipped (%s): %s", path, exc)
            return None
        return doc if isinstance(doc, dict) else None

    @staticmethod
    def _close_if_crashed(folder: Path) -> None:
        try:
            meta = json.loads((folder / "session.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if meta.get("status") == "running" and not pid_alive(meta.get("pid")):
            try:
                close_stale(folder, "aborted", "Calibration closed or the PC stopped during the run")
            except OSError as exc:
                log.warning("Could not close the interrupted session %s: %s", folder.name, exc)


# ---- reports --------------------------------------------------------------------------------

CSV_COLUMNS = ("parameter", "status", "meter parameter", "initial meter", "initial charger", "initial error %",
               "default gain", "original gain", "final gain", "final meter", "final charger", "final error %",
               "iterations", "note")


def _num(value: float | None, digits: int = 4) -> str:
    return "" if value is None else f"{value:.{digits}f}"


def report_rows(doc: dict[str, Any]) -> list[list[str]]:
    rows = []
    for p in doc["parameters"]:
        i, f = p["initial"] or {}, p["final"] or {}
        rows.append([p["label"], p["status"], p["meter_parameter"] or "", _num(i.get("reference")),
                     _num(i.get("charger")), _num(i.get("error_pct"), 3), p.get("default_gain_hex") or "",
                     p["original_gain_hex"] or "",
                     p["final_gain_hex"] or "", _num(f.get("reference")), _num(f.get("charger")),
                     _num(f.get("error_pct"), 3), str(p["iterations"]), p["note"]])
    return rows


def export_csv(doc: dict[str, Any], path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # "a": report_paths reserved the file (empty) with naming.unique; nothing is overwritten
    with path.open("a", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        title = "SIMULATED calibration (not a hardware result)" if doc["mode"] == "simulation" else "Calibration"
        for k, v in (("report", title), ("result", doc["result"]), ("message", doc["message"]),
                     ("started", doc["started"]), ("finished", doc["finished"]), ("duration s", doc["duration_s"]),
                     ("rounds", doc["rounds"]), ("charger", json.dumps(doc["charger"], ensure_ascii=False)),
                     ("meter", json.dumps(doc["meter"], ensure_ascii=False)),
                     ("accuracy %", doc["settings"]["accuracy_pct"]), ("settings", json.dumps(doc["settings"])),
                     ("summary", json.dumps(doc["summary"]))):
            w.writerow([k, v])
        w.writerow([])
        w.writerow(CSV_COLUMNS)
        w.writerows(report_rows(doc))
    return path


def export_pdf(doc: dict[str, Any], path: Path) -> Path:
    """A4 report with ReportLab (the Bluetooth tool's PDF library)."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    teal, ink, grid = colors.HexColor("#00BFA6"), colors.HexColor("#1F2937"), colors.HexColor("#E5E7EB")
    tones = {"PASS": colors.HexColor("#059669"), "FAIL": colors.HexColor("#DC2626"),
             "ERROR": colors.HexColor("#DC2626"), "STOPPED": colors.HexColor("#D97706")}
    base = getSampleStyleSheet()["Normal"]
    st = {name: ParagraphStyle(name, parent=base, fontName=font, fontSize=size, leading=size * 1.3, textColor=color)
          for name, font, size, color in (("h1", "Helvetica-Bold", 16, teal), ("h2", "Helvetica-Bold", 11, ink),
                                          ("body", "Helvetica", 9, ink), ("cell", "Helvetica", 7.5, ink),
                                          ("head", "Helvetica-Bold", 7.5, colors.white),
                                          ("verdict", "Helvetica-Bold", 22, tones.get(doc["result"], ink)))}

    def text(value: Any) -> str:
        return escape(str(value if value is not None else "-").encode("cp1252", "replace").decode("cp1252"))

    def table(rows: list[list[Any]], widths: list[float], header: bool = True) -> Table:
        cells = [[Paragraph(text(c), st["head" if header and r == 0 else "cell"]) for c in row]
                 for r, row in enumerate(rows)]
        t = Table(cells, colWidths=widths, repeatRows=1 if header else 0)
        style = [("GRID", (0, 0), (-1, -1), 0.4, grid), ("VALIGN", (0, 0), (-1, -1), "TOP")]
        if header:
            style.append(("BACKGROUND", (0, 0), (-1, 0), teal))
        t.setStyle(TableStyle(style))
        return t

    sim = doc["mode"] == "simulation"
    story = [Paragraph("EXICOM Rootline - Charger Calibration Report" + (" (SIMULATION)" if sim else ""), st["h1"])]
    if sim:
        story.append(Paragraph("Simulated charger and meter: this is NOT a hardware calibration result.", st["body"]))
    story += [Paragraph(text(doc["result"] or doc["status"]), st["verdict"]), Paragraph(text(doc["message"]), st["body"]),
              Spacer(1, 8)]
    ch, mt, s, sm = doc["charger"], doc["meter"], doc["settings"], doc["summary"]
    info = [["Charger", f"{ch.get('name', '')} {ch.get('address', '')}  serial {ch.get('serial', '-')}  firmware "
                        f"{ch.get('firmware', '-')}  {ch.get('phases', '')} phase (reported {ch.get('detected_phases', '-')})"],
            ["Energy meter", f"{mt.get('model', '')}  {mt.get('port', '')}  {mt.get('comm', '')}  map "
                             f"{'verified' if mt.get('verified') else 'UNVERIFIED'}"],
            ["Settings", f"accuracy ±{s['accuracy_pct']:g} %, {', '.join(s['kinds'])}, max {s['max_rounds']} rounds / "
                         f"{s['max_param_iterations']} per parameter, {s['samples']} samples every "
                         f"{s['sample_interval_s']:g} s, settle {s['settle_s']:g} s, stability {s['stability_pct']:g} %, "
                         f"max step {s['max_step_pct']:g} %, max total {s['max_total_pct']:g} %, max from default "
                         f"{s.get('max_default_pct', 0):g} %"],
            ["Session", f"{doc['started']} to {doc['finished'] or '-'} ({doc['duration_s']:g} s), {doc['rounds']} "
                        f"round(s), {sm['gain_writes']} gain write(s)"],
            ["Result", f"{sm['applicable']} calibrated parameter(s): {sm['passed']} passed, {sm['failed']} failed; "
                       f"{sm['not_applicable']} not applicable, {sm['skipped']} not selected"]]
    story += [table(info, [3 * cm, 22.5 * cm], header=False), Spacer(1, 10), Paragraph("Parameters", st["h2"])]
    story.append(table([list(CSV_COLUMNS)] + report_rows(doc),
                       [2.2 * cm, 1.6 * cm, 2.1 * cm, 1.7 * cm, 1.7 * cm, 1.5 * cm, 1.9 * cm, 1.9 * cm, 1.9 * cm,
                        1.7 * cm, 1.7 * cm, 1.5 * cm, 1.2 * cm, 3.0 * cm]))
    others = doc.get("other_gains") or {}
    if others:
        story += [Spacer(1, 10), Paragraph("Other gains (read only, not changed)", st["h2"]),
                  table([["gain", "command", "read", "factory default"]] +
                        [[o["label"], o["command"], o.get("read_hex") or "", o.get("default_hex") or ""]
                         for o in others.values()], [5 * cm, 6 * cm, 4 * cm, 4 * cm])]
    writes = [[p["label"], h["time"], _hex(h["old_gain"]), _hex(h["new_gain"]),
               "" if h["factor"] is None else f"{h['factor']:.6f}", _num(h.get("error_pct"), 3),
               "restore" if h.get("restore") else ""] for p in doc["parameters"] for h in p["history"]]
    if writes:
        story += [Spacer(1, 10), Paragraph("Gain writes (each read back)", st["h2"]),
                  table([["parameter", "time", "old gain", "new gain", "factor", "error before %", ""]] + writes,
                        [3 * cm, 4 * cm, 3 * cm, 3 * cm, 2.5 * cm, 2.5 * cm, 2 * cm])]
    SimpleDocTemplate(str(path), pagesize=landscape(A4), leftMargin=1.5 * cm, rightMargin=1.5 * cm,
                      topMargin=1.5 * cm, bottomMargin=1.5 * cm,
                      title="Charger Calibration Report").build(story)
    return path


def report_folder(doc: dict[str, Any]) -> Path:
    """The record's session folder. A record from before Rootline 1.0 has none: its report goes to
    {dataRoot}\\CAL\\legacy\\ (DataRootNotSet without a data folder)."""
    if doc.get("_folder"):
        return Path(doc["_folder"])
    return rl_paths.ensure_data_root() / CODE / "legacy"


def report_paths(doc: dict[str, Any], folder: Path | None = None) -> tuple[Path, Path]:
    """New, never-existing CSV and PDF paths in ``folder`` (default: the record's session folder):
    <stem>.csv / .pdf, then <stem>_2.csv ... when a report is exported again."""
    folder = Path(folder) if folder is not None else report_folder(doc)
    stem = folder.name if doc.get("_folder") else f"Calibration_{naming.safe_part(doc.get('id', ''), 60)}"
    csv_path = naming.unique(folder / f"{stem}.csv")
    pdf_path = naming.unique(folder / f"{csv_path.stem}.pdf")
    return csv_path, pdf_path
