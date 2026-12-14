"""Everything the HTML and PDF reports show, computed once from the run folder.

Layout follows the Bluetooth ATE validation report: summary + statistics, results by group,
verification history, failures, graphs, complete event timeline, final result.
"""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rootline_common.errors import RootlineError

from .. import paths
from ..core.model import TestResult, Verdict
from ..util import read_json

ORDER = ["PASS", "FAIL", "ERROR", "SKIPPED", "NOT RUN"]
RAW_LOGS = ["uart.log", "ble.log", "ocpp.jsonl", "can.log", "scope/measurements.jsonl", "events.jsonl",
            "results.csv", "results.json"]

INFO, SUCCESS, WARNING, ERROR, MUTED = "info", "success", "warning", "error", "muted"
VERDICT_TONE = {"PASS": SUCCESS, "FAIL": ERROR, "ERROR": ERROR, "SKIPPED": MUTED, "NOT RUN": WARNING}
#: overall results: PASS, FAIL, INCOMPLETE (errors / not run, no failure), STOPPED, NOT RUN
OVERALL_TONE = {"PASS": SUCCESS, "FAIL": ERROR, "INCOMPLETE": WARNING, "STOPPED": WARNING, "NOT RUN": WARNING}


@dataclass
class Event:
    t: float
    tone: str
    message: str


@dataclass
class GroupRow:
    group: str
    counts: dict[str, int]

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    @property
    def pass_rate(self) -> float | None:
        judged = self.counts["PASS"] + self.counts["FAIL"] + self.counts["ERROR"]
        return 100.0 * self.counts["PASS"] / judged if judged else None


@dataclass
class RunReport:
    run_dir: Path
    profile: dict[str, Any]
    variant: str
    serial: str
    sim: bool
    status: str
    start: float
    end: float
    results: list[TestResult]             # every attempt in the run (not-selected rows left out)
    latest: dict[str, TestResult]         # newest attempt of each test in the run
    groups: list[GroupRow]
    counts: dict[str, int]
    retests: int
    overall: str
    events: list[Event] = field(default_factory=list)
    catalogue_rows: int = 0
    catalogue_entries: int = 0
    spec_version: str = ""
    sync: dict[str, Any] | None = None    # sync.json (TC_02 cross-interface comparison)

    # ---- derived ---------------------------------------------------------
    @property
    def duration_s(self) -> float:
        return max(0.0, self.end - self.start)

    @property
    def judged(self) -> int:
        return self.counts["PASS"] + self.counts["FAIL"] + self.counts["ERROR"]

    @property
    def pass_rate(self) -> float | None:
        return 100.0 * self.counts["PASS"] / self.judged if self.judged else None

    @property
    def device(self) -> str:
        return f"{self.variant} · {self.serial}" + (" (simulated)" if self.sim else "")

    @property
    def folder(self) -> str:
        try:
            rel = self.run_dir.resolve().relative_to(paths.results_root().resolve())
            return "EVAC/" + str(rel).replace("\\", "/")
        except (ValueError, RootlineError):
            return self.run_dir.name

    @property
    def raw_logs(self) -> list[str]:
        return [n for n in RAW_LOGS if (self.run_dir / n).is_file()]

    @property
    def tests_in_run_text(self) -> str:
        post = sum(1 for k in self.latest if "@" in k)
        rows = len(self.latest) - post
        text = f"{rows} of {self.catalogue_rows} runnable rows"
        if post:
            text += f" + {post} post-test run(s)"
        return text + f" ({self.catalogue_entries} catalogue entries, spec {self.spec_version})"

    @property
    def problems(self) -> list[TestResult]:
        """FAIL, ERROR, and NOT RUN for a reason that needs fixing (not 'not selected')."""
        return [r for r in self.latest.values() if r.verdict in (Verdict.FAIL, Verdict.ERROR)
                or (r.verdict == Verdict.NOT_RUN and r.diagnosis)]

    @property
    def findings(self) -> list[TestResult]:
        """Results that are not FAIL / ERROR but still carry an error observation (a PASS with
        observations, a NOT RUN with a reason)."""
        bad = {id(r) for r in self.problems}
        return [r for r in self.latest.values() if id(r) not in bad and (r.observations or r.diagnosis)]

    @property
    def described(self) -> list[TestResult]:
        """One result per test (newest), for the Test Descriptions section."""
        seen: dict[str, TestResult] = {}
        for r in sorted(self.latest.values(), key=lambda x: x.started or 0):
            seen.setdefault(r.id, r)
        return list(seen.values())


def stamp(t: float) -> str:
    return dt.datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S") if t else "-"


def clock(t: float) -> str:
    return dt.datetime.fromtimestamp(t).strftime("%H:%M:%S") if t else "-"


def duration(seconds: float) -> str:
    s = int(round(seconds))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m}m {s}s"
    if m:
        return f"{m}m {s}s"
    return f"{seconds:.1f} s" if seconds < 10 else f"{s}s"


def _key(r: TestResult) -> str:
    return r.id if not r.trigger else f"{r.id}@{r.trigger}"


def _in_run(r: TestResult) -> bool:
    return not (r.verdict == Verdict.NOT_RUN and r.reason == "not selected")


def _overall(status: str, counts: dict[str, int]) -> str:
    if counts["FAIL"]:
        return "FAIL"
    if status == "stopped":
        return "STOPPED"
    if counts["ERROR"] or counts["NOT RUN"]:
        return "INCOMPLETE"
    if counts["PASS"]:
        return "PASS"
    return "NOT RUN"


def _read_events(run_dir: Path) -> list[dict[str, Any]]:
    out = []
    p = run_dir / "events.jsonl"
    if not p.is_file():
        return out
    try:
        with open(p, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    ev = json.loads(line)
                    ev["_t"] = dt.datetime.strptime(ev["t"], "%Y-%m-%d %H:%M:%S.%f").timestamp()
                    out.append(ev)
                except (ValueError, KeyError, TypeError):
                    continue
    except OSError:
        pass  # reviewed: an optional log missing from the run folder: the report shows what exists
    return out


def clip(v: Any, n: int = 160) -> str:
    s = str(v)
    return s if len(s) <= n else s[: n - 1] + "…"


_short = clip


def _timeline(rep: RunReport, raw: list[dict[str, Any]]) -> list[Event]:
    ev: list[Event] = []
    planned = len(rep.latest)
    ev.append(Event(rep.start, INFO, f"EVAC Testing started on {rep.device}, profile "
                                     f"{rep.profile.get('name') or '-'}: {planned} test(s) in the run."))
    if rep.sim:
        ev.append(Event(rep.start, WARNING, "Dry run: every instrument and the charger are simulated; times are "
                                            "virtual (the simulation runs faster than real time)."))
    for r in rep.results:
        if r.verdict == Verdict.NOT_RUN and not r.steps and not r.judges:
            ev.append(Event(r.finished or r.started, WARNING, f"{r.id} {r.name}: NOT RUN - {r.reason or 'no reason given'}"))
            continue
        if r.verdict == Verdict.SKIPPED and not r.steps:
            ev.append(Event(r.finished or r.started, MUTED, f"{r.id} {r.name}: SKIPPED - {r.reason or '-'}"))
            continue
        what = f"Running {r.id} {r.name}"
        if r.trigger:
            what += f" (after {r.trigger})"
        if r.retest or r.attempt > 1:
            what += f" (retest, attempt {r.attempt})"
        ev.append(Event(r.started, INFO, what))
        if r.verdict in (Verdict.FAIL, Verdict.ERROR):
            for s in r.steps:
                if s.get("ok") is False:
                    ev.append(Event(r.started + float(s.get("t") or 0), ERROR,
                                    f"{r.id} {'' if s.get('section') in (None, 'steps') else s['section'] + ' '}"
                                    f"step failed: {_short(s.get('src', ''))}"
                                    + (f" - {_short(s['error'])}" if s.get("error") else "")))
            for j in r.judges:
                if j.passed is not True:
                    word = "FAIL" if j.passed is False else "could not be evaluated"
                    ev.append(Event(r.finished or r.started, ERROR if j.passed is False else WARNING,
                                    f"{r.id} judge {word}: {_short(j.src)} - measured {_short(_measured(j.measured), 80)}, "
                                    f"limit {_short(j.limit, 80) or '-'}"))
        v = r.verdict.value
        msg = f"{v} - {r.id} {r.name} in {duration(r.duration_s)}"
        if r.reason and v != "PASS":
            msg += f": {_short(r.reason, 220)}"
        ev.append(Event(r.finished or r.started, VERDICT_TONE.get(v, INFO), msg))
    for e in raw:
        ch, data, t = e.get("ch"), e.get("data") or {}, e["_t"]
        if not isinstance(data, dict):
            continue
        if ch == "log":
            level = str(data.get("level", "info"))
            tone = ERROR if level in ("error", "danger") else WARNING if level.startswith("warn") else INFO
            ev.append(Event(t, tone, f"[{data.get('test', '-')}] {_short(data.get('text', ''), 300)}"))
        elif ch == "alert":
            level = str(data.get("level", "info"))
            tone = ERROR if level in ("error", "danger") else WARNING if level.startswith("warn") else INFO
            ev.append(Event(t, tone, f"Alert: {_short(data.get('text', ''), 300)}"))
        elif ch == "prompt" and data.get("event") in ("open", "auto"):
            who = f" ({data.get('test_id')})" if data.get("test_id") else ""
            text = f"Prompt{who}: {_short(data.get('text', ''), 220)}"
            if data.get("event") == "auto":
                ans = data.get("answer") or {}
                text += f" - answered by the simulated operator: {_short(ans.get('value', ans.get('action', '')), 60)}"
            ev.append(Event(t, INFO, text))
    end_msg = ("Run stopped by the engineer; the remaining tests were not run." if rep.status == "stopped"
               else f"All {planned} test(s) completed.")
    ev.append(Event(rep.end, WARNING if rep.status == "stopped" else SUCCESS, end_msg))
    c = rep.counts
    ev.append(Event(rep.end, OVERALL_TONE.get(rep.overall, INFO),
                    f"Automation {rep.overall} - {c['PASS']} passed, {c['FAIL']} failed, {c['ERROR']} errors, "
                    f"{c['SKIPPED']} skipped, {c['NOT RUN']} not run, {rep.retests} retest attempt(s) in "
                    f"{duration(rep.duration_s)}"))
    ev.sort(key=lambda e: e.t)   # stable: same-time events keep their order
    return ev


def _measured(v: Any) -> str:
    from ..util import fmt
    try:
        return fmt(v)
    except Exception:
        return str(v)


def build(run_dir: Path, catalogue: Any, results: list[TestResult], profile: dict[str, Any]) -> RunReport:
    run_dir = Path(run_dir)
    state = read_json(run_dir / "run_state.json", {}) or {}
    cfg = profile.get("cfg") or {}
    in_run = [r for r in results if _in_run(r)]
    from ..diagnosis import fill
    by_id = {t.id: t for t in getattr(catalogue, "tests", [])}
    for r in in_run:  # results written before descriptions / diagnoses existed
        if not r.description and r.id in by_id:
            r.description = by_id[r.id].description
        if not r.diagnosis:
            fill(r)
    latest: dict[str, TestResult] = {}
    for r in in_run:
        latest[_key(r)] = r
    counts = {v: 0 for v in ORDER}
    for r in latest.values():
        counts[r.verdict.value] = counts.get(r.verdict.value, 0) + 1
    groups = []
    for g in catalogue.groups:
        gc = {v: 0 for v in ORDER}
        for r in latest.values():
            if r.group == g:
                gc[r.verdict.value] += 1
        if sum(gc.values()):
            groups.append(GroupRow(g, gc))
    raw = _read_events(run_dir)
    times = [t for r in in_run for t in (r.started, r.finished) if t] + [e["_t"] for e in raw]
    start = min(times) if times else 0.0
    end = max(times) if times else 0.0
    status = str(state.get("status") or "done")
    rep = RunReport(
        run_dir=run_dir, profile=profile, variant=str(profile.get("variant") or state.get("variant") or "-"),
        serial=str(cfg.get("dut_serial") or state.get("serial") or "-"), sim=profile.get("mode") == "sim",
        status=status, start=start, end=end, results=sorted(in_run, key=lambda r: r.started or 0),
        latest=latest, groups=groups, counts=counts, retests=sum(1 for r in in_run if r.retest),
        overall=_overall(status, counts), catalogue_rows=len(catalogue.tests),
        catalogue_entries=len(catalogue.entries), spec_version=str(catalogue.spec_version or "-"))
    rep.events = _timeline(rep, raw)
    from .sync_view import load as load_sync
    rep.sync = load_sync(run_dir)
    return rep