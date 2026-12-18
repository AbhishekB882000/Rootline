"""Cross-Interface Data Sync section (TC_02), built once from sync.json and drawn by both html.py and pdf.py.

``tables(sync)`` returns a list of blocks; each block is a dict:
  {"title": str, "note": str, "head": [str], "widths": [float], "rows": [[(text, tone)]]}
or a problem block {"title": str, "diag": [{"nature","cause","fix"}]}.
Tones are the report tones (success, error, warning, info, muted)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..util import read_json
from .model import ERROR, INFO, MUTED, SUCCESS, WARNING

RESULT_TONE = {"MATCH": SUCCESS, "MISMATCH": ERROR, "MISSING": WARNING, "NO LINK": ERROR, "INFO": MUTED}
SOURCES = (("ref", "Reference"), ("ble", "BLE"), ("ocpp", "OCPP"), ("rms", "RMS"))
CERT_TONE = {"stored": SUCCESS, "rebooting": SUCCESS, "refused": ERROR, "failed": ERROR, "no_reply": ERROR}


def load(run_dir: Path) -> dict[str, Any] | None:
    data = read_json(Path(run_dir) / "sync.json", None)
    return data if isinstance(data, dict) and data.get("counts") else None


def _v(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(x) for x in value) or "none"
    return str(value)


def _value_rows(rows: list[dict[str, Any]]) -> tuple[list[str], list[float], list[list[tuple[str, str]]]]:
    """Reference/BLE/OCPP/RMS/Result table; the Reference column only when any row has one."""
    srcs = [(k, n) for k, n in SOURCES if k != "ref" or any("ref" in (r.get("values") or {}) for r in rows)]
    head = ["Item", *[n for _, n in srcs], "Result"]
    w_val = 0.62 / len(srcs)
    widths = [0.22, *[w_val] * len(srcs), 0.16]
    out = []
    for r in rows:
        vals = r.get("values") or {}
        cells = [(r.get("label") or r.get("key") or "", INFO)]
        for k, _ in srcs:
            if k in (r.get("missing") or []):
                cells.append(("missing", WARNING))
            elif k in (r.get("no_link") or []):
                cells.append(("no link", ERROR))
            else:
                cells.append((_v(vals.get(k)), INFO))
        res = r.get("result") or ""
        cells.append((res + (f": {r['detail']}" if r.get("detail") and res != "MATCH" else ""), RESULT_TONE.get(res, INFO)))
        out.append(cells)
    return head, widths, out


def tables(sync: dict[str, Any]) -> list[dict[str, Any]]:
    c = sync.get("counts") or {}
    blocks: list[dict[str, Any]] = []
    hs = sync.get("hotspot") or {}
    net = sync.get("network") or {"mode": "wifi"}
    sim = net.get("mode") == "sim"
    summary = [
        [("Charger client ID (RMS)", INFO), (_v(sync.get("client_id")), INFO)],
        [("Network mode", INFO), ("SIM: OCPP and RMS over the charger's cellular link" if sim else
                                  "Wi-Fi: the charger on this PC's mobile hotspot", INFO)],
        ([("OCPP server (public)", INFO), (f"{_v(net.get('ocpp_url'))} ({_v(net.get('via'))})", INFO)] if sim else
         [("PC hotspot", INFO), (f"{_v(hs.get('ssid'))}, band {_v(hs.get('band'))}, {_v(hs.get('ip'))}, "
                                 f"uplink {_v(hs.get('uplink'))}, {_v(hs.get('state'))}" if hs else "-", INFO)]),
        [("Rows compared", INFO), (f"{c.get('rows', 0)} ({c.get('match', 0)} match)", INFO)],
        [("Mismatches", INFO), (str(c.get("mismatch", 0)), ERROR if c.get("mismatch") else SUCCESS)],
        [("Missing data", INFO), (str(c.get("missing", 0)), WARNING if c.get("missing") else SUCCESS)],
        [("Communication failures", INFO), (str(c.get("comm", 0)), ERROR if c.get("comm") else SUCCESS)],
        [("Configuration errors", INFO), (str(c.get("config", 0)), ERROR if c.get("config") else SUCCESS)],
        *([[("Test setup problems (not judged)", INFO), (str(c["setup"]), WARNING)]] if c.get("setup") else []),
    ]
    blocks.append({"title": "Summary", "head": ["Item", "Value"], "widths": [0.32, 0.68], "rows": summary,
                   "note": "BLE, OCPP and RMS were read at the same moments and compared item by item "
                           "(config/sync_map.json). MATCH = all interfaces agree; MISMATCH = they disagree; "
                           "MISSING = an interface that should carry the value sent nothing; NO LINK = the "
                           "interface was not connected; INFO = shown only."})
    if sync.get("connect"):
        rows = [[(x.get("label") or x.get("iface") or "", INFO),
                 ("Connected" if x.get("ok") else "Not connected", SUCCESS if x.get("ok") else ERROR),
                 (f"{x['t_s']:.1f} s" if isinstance(x.get("t_s"), (int, float)) else "-", INFO),
                 (_v(x.get("detail") or x.get("nature")), INFO)] for x in sync["connect"]]
        blocks.append({"title": "Connectivity", "head": ["Link", "Result", "Time", "Detail"],
                       "widths": [0.3, 0.16, 0.1, 0.44], "rows": rows})
    if sync.get("config"):
        rows = [[(x.get("label") or x.get("item") or "", INFO), (_v(x.get("written")), INFO), (_v(x.get("read")), INFO),
                 ("OK" if x.get("ok") else "not verified" if x.get("ok") is None else "DIFFERENT",
                  SUCCESS if x.get("ok") else MUTED if x.get("ok") is None else ERROR)] for x in sync["config"]]
        blocks.append({"title": "Configuration written over BLE", "head": ["Setting", "Written", "Read back", "Result"],
                       "widths": [0.26, 0.3, 0.3, 0.14], "rows": rows})
    if sync.get("certs"):
        rows = [[(x.get("label") or x.get("which") or "", INFO), (_v(x.get("file")), INFO),
                 (_v(x.get("bytes")), INFO), (_v(x.get("result")), CERT_TONE.get(str(x.get("result")), INFO))]
                for x in sync["certs"]]
        blocks.append({"title": "RMS certificates installed over BLE", "head": ["Certificate", "File", "Bytes", "Result"],
                       "widths": [0.22, 0.44, 0.12, 0.22], "rows": rows})
    if sync.get("identity"):
        head, widths, rows = _value_rows(sync["identity"])
        blocks.append({"title": "Identity and configuration", "head": head, "widths": widths, "rows": rows})
    for st in sync.get("state") or []:
        head, widths, rows = _value_rows(st.get("rows") or [])
        note = "" if st.get("rms_packet", True) else "No RMS status packet was received for this step."
        blocks.append({"title": f"State: {st.get('label') or st.get('n')}", "head": head, "widths": widths,
                       "rows": rows, "note": note})
    if sync.get("session"):
        head, widths, rows = _value_rows(sync["session"])
        blocks.append({"title": "Session, events and clocks", "head": head, "widths": widths, "rows": rows})
    probs = sync.get("problems") or []
    if probs:
        blocks.append({"title": "Discrepancies, missing data and communication failures",
                       "diag": [{"nature": p.get("nature") or "", "cause": p.get("cause") or "", "fix": p.get("fix") or ""}
                                for p in probs]})
    return blocks
