"""HTML report, same layout as the PDF (Bluetooth ATE validation report style): banner, automation
summary, test statistics, results by group, verification history, failures and errors (with judges,
notes and graphs), complete event timeline, final result. One self-contained file."""
from __future__ import annotations

import base64
import datetime as dt
import html
from pathlib import Path
from typing import Any

from ..core.model import TestResult
from ..util import atomic_write_text, fmt
from . import plots
from . import sequence as seqmod
from .model import (ERROR, INFO, MUTED, ORDER, OVERALL_TONE, SUCCESS, VERDICT_TONE, WARNING, RunReport, build,
                    clip, clock, duration, stamp)

CSS = """
:root{--teal:#00BFA6;--teal-dark:#00A08B;--banner:#059669;--navy:#1E3A5F;--ink:#1F2937;--label:#9CA3AF;
--muted:#6B7280;--grid:#E5E7EB;--alt:#F9FAFB;--success:#059669;--error:#DC2626;--warning:#D97706;
--pass-bg:#ECFDF5;--fail-bg:#FEF2F2;--warn-bg:#FFFBEB}
*{box-sizing:border-box}
body{margin:0;background:#EEF0F3;color:var(--ink);font:13px/1.5 Helvetica,Arial,"Segoe UI",sans-serif;
-webkit-print-color-adjust:exact;print-color-adjust:exact}
.page{max-width:900px;margin:24px auto;background:#fff;padding:0 48px 32px;box-shadow:0 1px 4px rgba(0,0,0,.08)}
.runhead{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;padding:18px 0 8px;
border-bottom:1px solid var(--grid);font-size:12px}
.runhead b{color:var(--teal-dark)}.runhead span{color:var(--label)}
.banner{background:var(--banner);color:#fff;text-align:center;font-weight:700;font-size:40px;line-height:1.15;
padding:44px 16px;margin:28px -48px 26px}
h1{color:var(--teal);font-size:24px;margin:30px 0 10px;padding-bottom:6px;border-bottom:1px solid var(--grid)}
h2{font-size:15px;margin:20px 0 8px}
p{margin:0 0 10px;font-size:14px;line-height:1.55}
.wrap{overflow-x:auto}
table{border-collapse:collapse;width:100%}
th,td{border:1px solid var(--grid);padding:7px 8px;text-align:left;vertical-align:middle}
th{color:#fff;font-size:12px;font-weight:700}
tbody tr:nth-child(even) td{background:var(--alt)}
.t-teal th{background:var(--teal)}.t-navy th{background:var(--navy)}.t-black th{background:#111}
.meta td{padding:10px 12px;font-size:14px}.meta td:first-child{background:var(--alt);color:var(--label);
font-weight:700;width:30%}
.meta tr.overall td{background:var(--hl)}
.mono{font-family:Consolas,"Courier New",monospace;font-size:11.5px;color:var(--ink)}
.small{font-size:12px}.muted{color:var(--muted)}
.stats{table-layout:fixed}.stats td{text-align:center;padding:10px 4px}
.stats .lbl td{color:var(--label);font-weight:700;font-size:11px}
.stats .val td{font-weight:700;font-size:28px;padding:12px 4px 14px}
.success{color:var(--success)}.error{color:var(--error)}.warning{color:var(--warning)}.muted-t{color:var(--muted)}
.info{color:var(--ink)}
b.success,b.error,b.warning{font-weight:700}
.bg-success{background:var(--pass-bg)!important}.bg-error{background:var(--fail-bg)!important}
.bg-warning{background:var(--warn-bg)!important}
td{overflow-wrap:anywhere}
.hist{table-layout:fixed;min-width:760px}.hist td{font-size:12px;padding:6px}.hist th{padding:7px 6px}
.hist tr.bad td{background:var(--fail-bg)}
.timeline td{font-size:12.5px;vertical-align:top}.timeline td:first-child{width:12%;white-space:nowrap}
.timeline .b{font-weight:700}
.prob{border-top:1px solid var(--grid);padding:6px 0 12px}
.prob h2{margin:12px 0 4px}
table.diag{width:100%;border-collapse:collapse;margin:6px 0}table.diag caption{text-align:left;font-weight:700;font-size:12px;padding:4px 0}
table.diag th{width:190px;text-align:left;vertical-align:top;background:#FEF2F2;color:#991B1B;border:1px solid var(--grid);padding:5px 8px;font-size:12px}
table.diag td{border:1px solid var(--grid);padding:5px 8px;font-size:12px;white-space:normal}
table.desc td{white-space:normal;vertical-align:top}
.verdict{text-align:center;font-size:56px;font-weight:700;margin:18px 0 8px}
.final td{padding:11px 12px;font-size:14px}.final td:nth-child(odd){background:var(--alt);color:var(--label);font-weight:700}
.legend{display:flex;gap:14px;margin:4px 0;color:var(--muted);font-size:11px;flex-wrap:wrap}
.legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:4px;vertical-align:-1px}
pre{white-space:pre-wrap;background:var(--alt);border:1px solid var(--grid);padding:8px;font-size:11px;
max-height:240px;overflow:auto}
.seq td,.seq th{font-size:11.5px;padding:5px 6px;white-space:nowrap}.seq td.l{white-space:normal}
.seq tr.pwm td{background:#EFF6FF}.cap{border-top:1px solid var(--grid);padding:4px 0 10px}.cap h2{margin:12px 0 2px}.shot{max-width:100%;border:1px solid var(--grid);margin-top:6px}
.loglines td{font-size:11.5px;padding:4px 6px}.loglines td:first-child{width:11%;white-space:nowrap}
.foot{display:flex;justify-content:space-between;color:var(--label);font-size:12px;border-top:1px solid var(--grid);
margin-top:36px;padding-top:8px}
@media (max-width:700px){.page{margin:0;padding:0 16px 24px}.banner{margin:20px -16px;font-size:28px;padding:30px 12px}
.stats .val td{font-size:20px}.verdict{font-size:40px}}
@media print{body{background:#fff}.page{box-shadow:none;margin:0;max-width:none}h1{break-after:avoid}
.brk{break-before:page}tr{break-inside:avoid}}
"""

TONE_CLASS = {SUCCESS: "success", ERROR: "error", WARNING: "warning", INFO: "info", MUTED: "muted-t"}
TONE_BG = {SUCCESS: "#ECFDF5", ERROR: "#FEF2F2", WARNING: "#FFFBEB", INFO: "#F9FAFB", MUTED: "#F9FAFB"}


def esc(v: object) -> str:
    return html.escape(str(v))


def tone(text: str, t: str, bold: bool = True) -> str:
    return f'<{"b" if bold else "span"} class="{TONE_CLASS.get(t, "info")}">{text}</{"b" if bold else "span"}>'


def verdict(v: str) -> str:
    return tone(esc(v), VERDICT_TONE.get(v, INFO))


def _summary(rep: RunReport) -> str:
    c = rep.counts
    cfg = rep.profile.get("cfg") or {}
    groups = ", ".join(g.group for g in rep.groups) or "-"
    intro = (f"The <b>EVAC Testing</b> run validates the <b>{esc(rep.variant)}</b> charger against the R&amp;D test "
             f"catalogue: <b>{len(rep.latest)} test(s)</b> from <b>{len(rep.groups)} group(s)</b> ({esc(groups)}). "
             "Each test drives the charger over UART, BLE, OCPP and the bench instruments and is judged against the "
             "limits in the catalogue or the profile. Cleanup runs after every test, and a failed test never stops the run.")
    if rep.sim:
        intro += (" <b>Dry run:</b> every instrument and the charger were simulated, and times are virtual; no result "
                  "in this report comes from hardware.")
    ot = OVERALL_TONE.get(rep.overall, INFO)
    meta = [
        ("Automation", "EVAC Testing"),
        ("Overall Result", tone(esc(rep.overall), ot)),
        ("Charger", esc(rep.device)),
        ("Mode", tone("SIMULATED dry run", WARNING) if rep.sim else "Bench (real instruments)"),
        ("Profile", esc(rep.profile.get("name") or "-")),
        ("Expected FW Version", esc(cfg.get("expected_fw") or "(not set in the profile)")),
        ("Start Time", stamp(rep.start)),
        ("End Time", stamp(rep.end)),
        ("Total Duration", duration(rep.duration_s) + (" (virtual time)" if rep.sim else "")),
        ("Tests in Run", esc(rep.tests_in_run_text)),
        ("Results Folder", f'<span class="mono">{esc(rep.folder)}</span><br>'
                           + (" ".join(f'<a class="mono" href="{esc(n)}">{esc(n)}</a>' for n in rep.raw_logs) or "-")),
    ]
    rows = "".join(f'<tr{" class=overall" if k == "Overall Result" else ""}><td>{esc(k)}</td><td>{v}</td></tr>'
                   for k, v in meta)
    rate = f"{rep.pass_rate:.0f}%" if rep.pass_rate is not None else "-"
    cards = [
        ("Tests", str(len(rep.latest)), INFO, ""),
        ("Passed", str(c["PASS"]), SUCCESS, "bg-success"),
        ("Failed", str(c["FAIL"]), ERROR if c["FAIL"] else INFO, "bg-error" if c["FAIL"] else ""),
        ("Errors", str(c["ERROR"]), ERROR if c["ERROR"] else INFO, "bg-error" if c["ERROR"] else ""),
        ("Skipped", str(c["SKIPPED"]), INFO, ""),
        ("Not Run", str(c["NOT RUN"]), WARNING if c["NOT RUN"] else INFO, ""),
        ("Retests", str(rep.retests), WARNING if rep.retests else INFO, ""),
        ("Pass Rate", rate, SUCCESS if rep.pass_rate == 100 else (ERROR if rep.pass_rate is not None else INFO),
         "bg-success" if rep.pass_rate == 100 else ""),
    ]
    lbl = "".join(f'<td class="{bg}">{esc(l)}</td>' for l, _v, _t, bg in cards)
    val = "".join(f'<td class="{bg}"><span class="{TONE_CLASS[t]}">{esc(v)}</span></td>' for _l, v, t, bg in cards)
    return (f'<div class="banner">EXICOM EVAC Testing</div><h1>Automation Summary</h1><p>{intro}</p>'
            f'<div class="wrap"><table class="meta" style="--hl:{TONE_BG[ot]}">{rows}</table></div>'
            f'<h2>Test Statistics</h2><div class="wrap"><table class="stats"><tr class="lbl">{lbl}</tr>'
            f'<tr class="val">{val}</tr></table></div>')


def _groups(rep: RunReport) -> str:
    if not rep.groups:
        return '<h1 class="brk">Results by Group</h1><p class="muted">No test was run.</p>'
    trs = []
    for g in rep.groups:
        cells ="".join(f'<td>{tone(str(g.counts[v]), VERDICT_TONE[v]) if g.counts[v] else "0"}</td>' for v in ORDER)
        rate = f"{g.pass_rate:.0f}%" if g.pass_rate is not None else "-"
        trs.append(f"<tr><td><b>{esc(g.group)}</b></td><td>{g.total}</td>{cells}<td>{rate}</td></tr>")
    return ('<h1 class="brk">Results by Group</h1><div class="wrap"><table class="t-teal"><thead><tr><th>Group</th>'
            "<th>Tests</th><th>Pass</th><th>Fail</th><th>Error</th><th>Skipped</th><th>Not Run</th><th>Pass Rate</th>"
            f"</tr></thead><tbody>{''.join(trs)}</tbody></table></div>")


def _history(rep: RunReport) -> str:
    if not rep.results:
        return '<h1>Test Verification History</h1><p class="muted">No test was run.</p>'
    trs = []
    problem_keys = {x.key for x in rep.problems}
    for i, r in enumerate(rep.results, 1):
        v = r.verdict.value
        name = f"<b>{esc(r.name)}</b>"
        if r.trigger:
            name += f'<br><span class="muted">after {esc(r.trigger)}</span>'
        if r.reason and v != "PASS":
            name += f'<br><span class="muted">{esc(r.reason[:200])}</span>'
        anchor = f'<a class="mono" href="#{esc(r.key)}">{esc(r.id)}</a>' if r.key in problem_keys else \
            f'<span class="mono">{esc(r.id)}</span>'
        att = tone(str(r.attempt), WARNING) if r.attempt > 1 else "1"
        bad = ' class="bad"' if v in ("FAIL", "ERROR") else ""
        bg = {SUCCESS: "bg-success", ERROR: "bg-error", WARNING: "bg-warning"}.get(VERDICT_TONE.get(v, INFO), "")
        trs.append(f"<tr{bad}><td>{i}</td><td>{anchor}</td><td>{name}</td><td>{esc(clip(r.measured_text(), 160))}</td>"
                   f"<td>{esc(clip(r.limits_text(), 160))}</td><td class='{bg}'>{verdict(v)}</td><td>{att}</td>"
                   f"<td>{duration(r.duration_s) if r.duration_s else '-'}</td>"
                   f"<td class='mono'>{stamp(r.finished or r.started)}</td></tr>")
    cols = "".join(f'<col style="width:{w}%">' for w in (4, 9, 20, 16, 16, 8, 5, 9.5, 12.5))
    return (f'<h1>Test Verification History</h1><div class="wrap"><table class="t-navy hist"><colgroup>{cols}</colgroup>'
            '<thead><tr><th>#</th>'
            "<th>ID</th><th>Test</th><th>Measured</th><th>Limit</th><th>Result</th><th>Att.</th><th>Duration</th>"
            f"<th>Timestamp</th></tr></thead><tbody>{''.join(trs)}</tbody></table></div>")


def _chart(r: TestResult) -> str:
    try:
        ch = plots.build(r)
    except Exception:
        ch = None
    if ch:
        return f"<h2>{esc(ch['title'])}</h2>{plots.svg(ch)}"
    if r.plot:
        return '<p class="muted small">Plot: no data was recorded for this graph.</p>'
    return ""


def _img(run_dir: Path, rel: str) -> str:
    p = Path(run_dir) / rel
    if not rel or not p.is_file() or p.stat().st_size > 2_000_000:
        return ""
    data = base64.b64encode(p.read_bytes()).decode("ascii")
    return f'<img class="shot" alt="scope screenshot {esc(p.name)}" src="data:image/png;base64,{data}">'


def _loglines(title: str, lines: list, total: int | None = None) -> str:
    if not lines:
        return ""
    more = f" (last {len(lines)} of {total})" if total is not None and total > len(lines) else ""
    trs = "".join(f"<tr><td class='mono'>{clock(t)}</td><td class='mono'>{esc(clip(x, 220))}</td></tr>" for t, x in lines)
    return f"<h2>{esc(title)}{esc(more)}</h2><div class='wrap'><table class='t-black loglines'><tbody>{trs}</tbody></table></div>"


def _sequences(rep: RunReport) -> str:
    """CP Sequence: the captures of each scope.cp_capture test, waveforms, step log and log summary."""
    seqs = seqmod.build(rep.run_dir, sorted(rep.latest.values(), key=lambda r: r.started or 0))
    out = []
    for s in seqs:
        r = s.result
        rated = f"{s.rated_a:g} A" if s.rated_a is not None else "not read"
        exp = f"{s.expected_duty:.2f} %" if s.expected_duty is not None else "-"
        head = "".join(f"<th>{esc(h)}</th>" for h in ["#", "Step", "EV", "PWM"] + [h for _k, h in seqmod.PARAM_HEADERS] + ["Time (s)"])
        trs = []
        for row in s.rows:
            cells = "".join(f"<td>{esc(seqmod.fmt_param(row, k))}</td>" for k, _h in seqmod.PARAM_HEADERS)
            pwm = tone("ON", INFO) if row.get("pwm") else "off"
            trs.append(f"<tr class='{'pwm' if row.get('pwm') else ''}'><td>{row.get('n')}</td><td class='l'>{esc(row.get('label', ''))}</td>"
                       f"<td>{esc(row.get('ev_state') or '-')}</td><td>{pwm}</td>{cells}<td>{row.get('t_s', '-')}</td></tr>")
        part = [f'<h1 class="brk">CP Sequence: {esc(r.id)}</h1>',
                f"<p>{verdict(r.verdict.value)} &nbsp;<b>{esc(r.name)}</b>. Rated current (BLE 0x4F): <b>{esc(rated)}</b>; "
                f"expected PWM duty (IEC 61851-1, I / 0.6): <b>{esc(exp)}</b>. "
                + ("<b>SIMULATED</b> waveforms. " if r.simulated else "")
                + "Each row is one scope acquisition after the step named; '-' = not measurable on a DC level.</p>"
                + (f"<p class='small'><b>What is tested:</b> {esc(r.description)}</p>" if r.description else "")
                + _observations(r),
                f"<div class='wrap'><table class='t-navy seq'><thead><tr>{head}</tr></thead><tbody>{''.join(trs)}</tbody></table></div>",
                "<h2>Waveforms</h2>"]
        for row in s.rows:
            ch = seqmod.chart(row)
            files = ", ".join(x for x in (row.get("csv"), row.get("png")) if x)
            part.append(f"<div class='cap'><h2>{esc(row.get('label', ''))}</h2>"
                        f"<p class='small muted'>EV {esc(row.get('ev_state') or '-')}, {esc(seqmod.summary(row))}, "
                        f"{row.get('points', 0)} points. "
                        f"<span class='mono'>{esc(files)}</span></p>"
                        + (plots.svg(ch, height=200) if ch else "<p class='muted small'>No waveform data.</p>")
                        + _img(rep.run_dir, row.get("png") or "") + "</div>")
        lg = s.logs
        steps = "".join(f"<tr><td class='mono'>{esc(st.get('t', ''))}</td><td class='mono'>{esc(('' if st.get('section') in (None, 'steps') else st['section'] + ': ') + clip(st.get('src', ''), 120))}</td>"
                        f"<td>{tone('OK', SUCCESS) if st.get('ok') else tone('FAILED', ERROR)}</td><td>{esc(st.get('dt', ''))}</td>"
                        f"<td class='small'>{esc(clip(st.get('error', ''), 160))}</td></tr>" for st in s.steps)
        part.append("<h2>Sequence log</h2><div class='wrap'><table class='t-black loglines'><thead><tr><th>t (s)</th><th>Step</th>"
                    f"<th>Result</th><th>Took (s)</th><th>Error</th></tr></thead><tbody>{steps}</tbody></table></div>")
        uart_txt = (f"{lg.uart_total} UART line(s), {len(lg.uart_alarms)} alarm line(s)" if lg.has_uart_log
                    else "no UART log in this run")
        ble_txt = (f"{lg.ble_total} BLE frame(s) ({lg.ble_tx} sent, {lg.ble_rx} received)" if lg.has_ble_log
                   else "no BLE log in this run")
        part.append(f"<h2>Logs summary</h2><p class='small'>While {esc(r.id)} ran: {esc(uart_txt)}; {esc(ble_txt)}. "
                    "Full logs: <span class='mono'>uart.log, ble.log, events.jsonl</span> in the results folder.</p>")
        part.append(_loglines("UART alarms", lg.uart_alarms))
        part.append(_loglines("UART: state, session, PWM and relay lines", lg.uart_key, lg.uart_key_total))
        part.append(_loglines("BLE frames", lg.ble_lines, lg.ble_total))
        part.append(_loglines("Test log", lg.test_log))
        out.append("".join(part))
    return "".join(out)


DIAG_ROWS = (("nature", "Nature of error"), ("cause", "Possible cause"), ("fix", "Required rectification"))


def _diag_table(d: dict[str, str], title: str = "") -> str:
    """Nature of error / Possible cause / Required rectification, as one bordered table."""
    rows = "".join(f"<tr><th>{h}</th><td>{esc(d.get(k) or '-')}</td></tr>" for k, h in DIAG_ROWS)
    cap = f"<caption>{esc(title)}</caption>" if title else ""
    return f"<div class='wrap'><table class='diag'>{cap}{rows}</table></div>"


def _observations(r: TestResult) -> str:
    return "".join(_diag_table(o, f"Observation {i}") for i, o in enumerate(r.observations, 1))


def _descriptions(rep: RunReport) -> str:
    rows = rep.described
    if not rows:
        return ""
    trs = "".join(f"<tr><td class='mono'>{esc(r.id)}</td><td><b>{esc(r.name)}</b><br>"
                  f"{esc(r.description) if r.description else tone('No description in the catalogue.', WARNING)}</td></tr>"
                  for r in rows)
    return ('<h1 class="brk">Test Descriptions</h1><div class="wrap"><table class="t-teal desc"><colgroup>'
            '<col style="width:22%"><col style="width:78%"></colgroup><thead><tr><th>Test</th><th>What is tested</th>'
            f"</tr></thead><tbody>{trs}</tbody></table></div>")


def _findings(rep: RunReport) -> str:
    if not rep.findings:
        return ""
    out = ['<h1 class="brk">Observations</h1><p class="small muted">Tests that did not fail but recorded '
           "something that needs attention.</p>"]
    for r in rep.findings:
        out.append(f'<div class="prob"><h2>{verdict(r.verdict.value)} &nbsp;<span class="mono">{esc(r.id)}</span> '
                   f"{esc(r.name)}</h2>" + (_diag_table(r.diagnosis) if r.diagnosis else "") + _observations(r) + "</div>")
    return "".join(out)


def _problems(rep: RunReport) -> str:
    if not rep.problems:
        return ""
    out = ['<h1 class="brk">Failures, Errors and Tests Not Run</h1>']
    for r in rep.problems:
        v = r.verdict.value
        part = [f'<div class="prob" id="{esc(r.key)}"><h2>{verdict(v)} &nbsp;<span class="mono">{esc(r.id)}</span> '
                f"{esc(r.name)}</h2>"
                + (f"<p class='small muted'><b>Test purpose:</b> {esc(r.description)}</p>" if r.description else "")
                + _diag_table(r.diagnosis or {"nature": r.reason}) + _observations(r)
                + f"<p class='small muted'>Recorded reason: {esc(r.reason or '-')}</p>"]
        if r.judges:
            jr = "".join(
                f"<tr><td class='mono'>{esc(j.src)}</td><td>{esc(fmt(j.measured))[:220]}</td><td>{esc(j.limit or '-')}</td>"
                f"<td>{verdict('PASS' if j.passed else 'FAIL' if j.passed is False else 'ERROR')}</td>"
                f"<td class='muted'>{esc(j.detail)}</td></tr>" for j in r.judges)
            cols = "".join(f'<col style="width:{w}%">' for w in (30, 18, 18, 9, 25))
            part.append(f'<div class="wrap"><table class="t-navy hist"><colgroup>{cols}</colgroup><thead><tr><th>Judge</th><th>Measured</th>'
                        f"<th>Limit</th><th>Result</th><th>Detail</th></tr></thead><tbody>{jr}</tbody></table></div>")
        for s in [s for s in r.steps if s.get("ok") is False][:5]:
            part.append(f"<p class='small'>{tone('Step failed:', ERROR)} <span class='mono'>{esc(s.get('src', ''))}</span>"
                        f" - {esc(str(s.get('error', ''))[:300])}</p>")
        if r.notes:
            part.append("<ul class='small muted'>" + "".join(f"<li>{esc(n[:300])}</li>" for n in r.notes[:12]) + "</ul>")
        part.append(_chart(r))
        if r.error:
            part.append(f"<details><summary class='small'>Error trace</summary><pre>{esc(r.error[-4000:])}</pre></details>")
        part.append("</div>")
        out.append("".join(part))
    return "".join(out)


def _sync(rep: RunReport) -> str:
    """Cross-Interface Data Sync (TC_02): BLE vs OCPP vs RMS, from sync.json."""
    if not rep.sync:
        return ""
    from .sync_view import tables
    out = ['<h1 class="brk">Cross-Interface Data Sync</h1><p class="small muted">Test '
           f"{esc(rep.sync.get('test') or '')}. Raw data: sync.json, ble.log, ocpp.jsonl, rms.jsonl.</p>"]
    for b in tables(rep.sync):
        out.append(f"<h2>{esc(b['title'])}</h2>")
        if b.get("note"):
            out.append(f"<p class='small muted'>{esc(b['note'])}</p>")
        if "diag" in b:
            out.extend(_diag_table(d, f"Problem {i}") for i, d in enumerate(b["diag"], 1))
            continue
        cols = "".join(f'<col style="width:{w * 100:.0f}%">' for w in b["widths"])
        th = "".join(f"<th>{esc(h)}</th>" for h in b["head"])
        trs = "".join("<tr>" + "".join(
            f"<td>{tone(esc(t), tn) if tn != INFO else esc(t)}</td>" for t, tn in row) + "</tr>" for row in b["rows"])
        out.append(f'<div class="wrap"><table class="t-navy desc"><colgroup>{cols}</colgroup><thead><tr>{th}</tr>'
                   f"</thead><tbody>{trs}</tbody></table></div>")
    return "".join(out)


def _graphs(rep: RunReport) -> str:
    shown = {r.key for r in rep.problems}
    charts = [c for c in (_chart(r) for r in rep.results if r.key not in shown and r.plot) if c.startswith("<h2>")]
    return ('<h1 class="brk">Graphs</h1>' + "".join(charts)) if charts else ""


def _timeline(rep: RunReport) -> str:
    trs = "".join(f"<tr><td class='mono'>{clock(e.t)}</td><td class='{TONE_CLASS.get(e.tone, 'info')}"
                  f"{' b' if e.tone in (SUCCESS, WARNING, ERROR) else ''}'>{esc(e.message)}</td></tr>" for e in rep.events)
    return ('<h1 class="brk">Complete Event Timeline</h1><div class="wrap"><table class="t-black timeline"><thead><tr>'
            f"<th>Time</th><th>Event</th></tr></thead><tbody>{trs}</tbody></table></div>")


def _final(rep: RunReport) -> str:
    c = rep.counts
    ot = OVERALL_TONE.get(rep.overall, INFO)

    def n(v: int, t: str) -> str:
        return tone(str(v), t) if v else "0"
    rate = (tone(f"{rep.pass_rate:.1f}%", SUCCESS if rep.pass_rate == 100 else ERROR)
            if rep.pass_rate is not None else "-")
    rows = [
        ("Start Time", stamp(rep.start), "Tests in Run", str(len(rep.latest))),
        ("End Time", stamp(rep.end), "Groups", str(len(rep.groups))),
        ("Total Time Taken", duration(rep.duration_s), "Retest Attempts", n(rep.retests, WARNING)),
        ("Tests Passed", n(c["PASS"], SUCCESS), "Tests Failed", n(c["FAIL"], ERROR)),
        ("Errors", n(c["ERROR"], ERROR), "Skipped", str(c["SKIPPED"])),
        ("Not Run", n(c["NOT RUN"], WARNING), "Pass Rate", rate),
    ]
    trs = "".join(f"<tr><td>{a}</td><td>{b}</td><td>{cc}</td><td>{d}</td></tr>" for a, b, cc, d in rows)
    return (f'<h1 class="brk">Final Result</h1><div class="verdict"><span class="{TONE_CLASS[ot]}">{esc(rep.overall)}'
            f'</span></div><h2>Execution Summary</h2><div class="wrap"><table class="final">{trs}</table></div>'
            '<p class="muted small" style="margin-top:8px">Counts use the newest attempt of each test. Pass rate = passed / '
            "(passed + failed + errors). Overall result: FAIL if any test failed; otherwise STOPPED if the run was "
            "stopped; otherwise INCOMPLETE if a test ended in ERROR or was not run." + (" Simulated run: not a hardware result." if rep.sim else "")
            + "</p>")


def write_report(run_dir: Path, catalogue: Any, results: list[TestResult], profile: dict[str, Any]) -> Path:
    rep = build(run_dir, catalogue, results, profile)
    right = f"EVAC Testing · {esc(rep.variant)} · {esc(rep.serial)}" + (" · SIMULATED" if rep.sim else "")
    generated = f"Generated {dt.datetime.now():%Y-%m-%d %H:%M:%S}"  # display-only
    doc = (f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
           f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
           f"<title>EVAC Testing Report {esc(rep.variant)}</title><style>{CSS}</style></head><body><div class='page'>"
           f"<div class='runhead'><b>EXICOM EVAC Testing Validation Report</b><span>{right}</span></div>"
           + _summary(rep) + _groups(rep) + _history(rep) + _descriptions(rep) + _sequences(rep) + _sync(rep) + _problems(rep) + _findings(rep) + _graphs(rep) + _timeline(rep) + _final(rep)
           + f"<div class='foot'><span>{esc(rep.folder)}</span><span>{generated}</span></div></div></body></html>")
    path = Path(run_dir) / "report.html"
    atomic_write_text(path, doc)
    return path
