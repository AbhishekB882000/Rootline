"""The results as one HTML page, to keep or to send with a firmware report.

Everything a charger sends is untrusted, so every value is escaped.
"""

from __future__ import annotations

from collections import Counter
from datetime import timezone
from html import escape

from rootline_common import timeutil

STYLE = """
body { margin: 0 auto; max-width: 1000px; padding: 28px 24px; color: #1a1f24;
  font: 400 13px/1.5 Inter, "Segoe UI", system-ui, sans-serif; }
h1 { margin: 0 0 4px; font-size: 20px; } h2 { margin: 26px 0 8px; font-size: 15px; }
p { margin: 4px 0; max-width: 80ch; } .note { color: #555e68; }
table { width: 100%; border-collapse: collapse; }
th, td { padding: 5px 8px; text-align: left; vertical-align: top;
  border-bottom: 1px solid #e3e6ea; overflow-wrap: anywhere; }
th { color: #555e68; font-size: 11px; background: #f5f6f8; }
.facts td:first-child { width: 260px; color: #555e68; }
.PASS { color: #117f3a; } .FAIL { color: #cc2d2d; } .INCONC { color: #8f6800; }
.PASS, .FAIL, .INCONC { font-weight: 600; white-space: nowrap; }
.ok { color: #117f3a; } .fail { color: #cc2d2d; font-weight: 600; }
.warn { color: #8f6800; } summary { cursor: pointer; }
details { margin: 6px 0; } code { font: 11px Consolas, monospace; }
@media print { details { display: block; } }
"""


def _row(*cells) -> str:
    return "<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>"


def _facts(pairs) -> str:
    rows = [
        _row(escape(str(k)), escape(str(v))) for k, v in pairs if v not in (None, "")
    ]
    return f'<table class="facts">{"".join(rows)}</table>'


def build(
    station: dict, catalogue: list, results: dict, features: list, values: dict
) -> str:
    boot = station.get("boot") or {}
    done = [case for case in catalogue if case["id"] in results]
    count = Counter(results[case["id"]]["verdict"] for case in done)
    firmwares = sorted({str(results[c["id"]].get("firmware") or "?") for c in done})
    missing = [
        case
        for case in catalogue
        if case["id"] not in results
        and case["certification"] in ("M", "C")
        and not case["skip"]
    ]
    timings: dict[str, float] = {}
    for case in done:
        for name, seconds in (results[case["id"]].get("timings") or {}).items():
            timings[name] = max(seconds, timings.get(name, 0))

    parts = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        f"<title>OCPP 1.6 pre-check {escape(station['id'])}</title>",
        f"<style>{STYLE}</style></head><body>",
        "<h1>OCPP 1.6 conformance pre-check</h1>",
        "<p class='note'>Based on the OCTT test case document for OCPP 1.6 (2026-02) "
        "and the OCPP 1.6 Test Procedure &amp; Test Plans V2.4.1 of the Open Charge "
        "Alliance. Run with an in-house tool, not with the OCPP Compliance Testing "
        "Tool. This is not a certification result.</p>",
        "<h2>Charger</h2>",
        _facts(
            [
                ("ID", station["id"]),
                ("Vendor", boot.get("vendor")),
                ("Model", boot.get("model")),
                ("Serial number", boot.get("serial")),
                ("Firmware during the tests", ", ".join(firmwares)),
                (
                    "Report made",
                    timeutil.now()
                    .astimezone(timezone.utc)
                    .strftime("%Y-%m-%d %H:%M UTC"),
                ),
            ]
        ),
        "<h2>Result</h2>",
        f"<p><span class='PASS'>{count['PASS']} passed</span>, "
        f"<span class='FAIL'>{count['FAIL']} failed</span>, "
        f"<span class='INCONC'>{count['INCONC']} without a result</span>. "
        f"{len(missing)} more that certification needs of this charger "
        "have not been run.</p>",
    ]
    if len(firmwares) > 1:
        parts.append(
            "<p class='FAIL'>The tests were run with different firmware versions. "
            "Certification needs all tests on one version.</p>"
        )
    parts.append(
        "<table><tr><th>Test</th><th>Name</th><th>Needed</th><th>Result</th>"
        "<th>Reason</th><th>Run</th></tr>"
    )
    for case in done:
        result = results[case["id"]]
        verdict = escape(result["verdict"])
        parts.append(
            _row(
                escape(case["id"]),
                escape(case["name"]),
                escape(case["certification"]),
                f"<span class='{verdict}'>{verdict}</span>",
                escape(result["reason"]),
                escape(result["ended"]),
            )
        )
    parts.append("</table>")
    parts.append(
        "<p class='note'>Needed for certification: M always, C when the charger has "
        "the function, O optional, - not listed.</p>"
    )
    if timings:
        parts.append("<h2>Measured times (longest)</h2>")
        parts.append(_facts((k, f"{v:g} s") for k, v in sorted(timings.items())))
    if missing:
        parts.append("<h2>Not run yet</h2><table>")
        for case in missing:
            why = case["blocked"] or case["setup"]
            parts.append(_row(escape(case["id"]), escape(case["name"]), escape(why)))
        parts.append("</table>")
    parts.append("<h2>What the charger supports</h2>")
    words = {"set": "as entered", "read": "read from the charger", "default": "assumed"}
    parts.append(
        _facts(
            (
                f"{f['number']} {f['label']}".strip(),
                f"{'Yes' if f['value'] else 'No'} ({words[f['source']]})",
            )
            for f in features
        )
    )
    parts.append("<h2>Test values</h2>")
    long_ones = ("signing_certificate", "signature", "bad_signature")
    parts.append(_facts((k, v) for k, v in values.items() if k not in long_ones))
    parts.append("<h2>Steps and messages</h2>")
    for case in done:
        parts.append(_details(case, results[case["id"]]))
    parts.append("</body></html>")
    return "\n".join(parts)


def _details(case: dict, result: dict) -> str:
    verdict = escape(result["verdict"])
    steps = "".join(
        _row(
            escape(s["t"]),
            f"<span class='{escape(s['state'])}'>{escape(s['text'])}</span>",
        )
        for s in result["steps"]
    )
    arrow = {"rx": "from charger", "tx": "to charger"}
    messages = "".join(
        _row(
            escape(m["t"]),
            escape(arrow.get(m["dir"], "")),
            f"<code>{escape(m['raw'])}</code>",
        )
        for m in result["messages"]
    )
    opened = " open" if verdict == "FAIL" else ""
    return (
        f"<details{opened}><summary>{escape(case['id'])} {escape(case['name'])}: "
        f"<span class='{verdict}'>{verdict}</span></summary>"
        f"<p>{escape(case['purpose'])}</p><table>{steps}</table>"
        f"<details><summary>{len(result['messages'])} messages</summary>"
        f"<table>{messages}</table></details></details>"
    )
