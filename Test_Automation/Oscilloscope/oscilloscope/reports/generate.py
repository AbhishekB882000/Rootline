"""Report generation for one stored session (automatic on finish, on demand from history)."""
from __future__ import annotations

from pathlib import Path

from oscilloscope.reports.csv_export import write_csv
from oscilloscope.reports.pdf_report import write_pdf
from oscilloscope.session_logger.store import SessionStore


def generate_reports(store: SessionStore, session_id: str, folder: Path | None = None) -> dict[str, Path]:
    """Write ``<id>.pdf``, ``<id>_results.csv`` and ``<id>_events.csv`` into the session's reports folder
    (or ``folder``). Stored results are only read, never changed."""
    with store.open_readonly(session_id) as reader:
        out = folder or (reader.folder / "reports")
        results_csv, events_csv = write_csv(reader, out)
        pdf = write_pdf(reader, out / f"{session_id}.pdf")
    return {"pdf": pdf, "results_csv": results_csv, "events_csv": events_csv}
