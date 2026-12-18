"""The run report: report.json (everything) and report.txt (for the operator)."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .results import ORDER, TestResult


def build(
    run: Any, results: list[TestResult], verdict: str, counts: dict[str, int]
) -> dict[str, Any]:
    journal = run.b.journal
    return {
        "spec_version": "1.0",
        "simulated": run.simulated,
        "run_id": run.run_id,
        "started_at": run.started_at,
        "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "overall": verdict,
        "run_result": run.b.run_result or verdict,
        "counts": counts,
        "finished": run.finished,
        "stopped": run.stopped,
        "warnings": run.warnings,
        "identity": run.identity.to_dict(),
        "load": {
            "kind": run.load_kind,
            "expected_a": run.expected_a,
            "standby_a": run.standby,
        },
        "modes": {"arrival": run.arrival_mode, "last": run.mode},
        "seed": run.seed,
        "method_choices": [c.to_dict() for c in run.chooser.choices],
        "health": {n: asdict(h) for n, h in run.health.items()},
        "link_decisions": [asdict(d) for d in run.b.decisions],
        "safe_state": journal.events("safe_state_step"),
        "results": [r.to_dict() for r in results],
        "journal": "connections.jsonl",
    }


def write(run_dir: Path, data: dict[str, Any]) -> Path:
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / "report.json"
    path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    (run_dir / "report.txt").write_text(text(data), encoding="utf-8")
    return path


def text(data: dict[str, Any]) -> str:
    ident = data["identity"]
    lines = [
        "EV charger ATE report" + ("  [SIMULATION]" if data["simulated"] else ""),
        f"Overall: {data['overall']}",
        "Counts: " + ", ".join(f"{k} {data['counts'].get(k, 0)}" for k in ORDER),
        f"Charger: part number {ident.get('part_number')}, software "
        f"{ident.get('sw_version')} ({ident.get('model_from_version')}), "
        f"MAC {ident.get('mac')}, rating {ident.get('rating_kw')} kW",
        f"Load: {data['load']['kind']}, modes: {data['modes']}, seed {data['seed']}",
    ]
    if data["run_result"] == "ATE_ERROR":
        lines.append(
            "RUN ENDED AS ATE_ERROR: the test equipment failed (says nothing "
            "about the charger)"
        )
    if data["stopped"]:
        lines.append(f"RUN STOPPED: {data['stopped']}")
    lines += [f"WARNING: {w}" for w in data["warnings"]]
    lines.append("")
    for r in data["results"]:
        flag = "" if r["required"] else "  (not required)"
        lines.append(f"{r['key']:<16} {r['name']:<24} {r['result']}{flag}")
        for c in r["checks"]:
            ok = {True: "ok", False: "NOT OK", None: "-"}[c["ok"]]
            lines.append(
                f"    {c['what']}: {c['value']!r}  [{c['limit']}]  t={c['t']}  "
                f"{ok} {c['note']}".rstrip()
            )
        lines += [f"    note: {n}" for n in r["notes"]]
        lines += [f"    {cause}" for cause in r["causes"]]
    lines.append("")
    lines.append(
        "Safe state: "
        + ", ".join(
            f"{e['step']} {'ok' if e['ok'] else 'FAILED'}" for e in data["safe_state"]
        )
    )
    return "\n".join(lines) + "\n"
