"""TC_02 cross-interface data synchronisation: BLE vs OCPP vs RMS.

``build(data)`` takes what the test collected (pure data, no drivers) and returns the consolidated
comparison written to ``sync.json`` and drawn in the report:

* connect  - one row per link (Wi-Fi, OCPP, RMS): came up or not, and how long it took
* config   - each value EVAC wrote over BLE, read back
* identity - identity and configuration facts, one row each (serial, firmware, CPID, server...)
* state    - per sequence step (TC_01's captures): connector status, CP state, duty, V, I, energy
* session  - the start / stop events and session values across the interfaces
* problems - every mismatch, gap and communication failure, with nature / cause / rectification

Which source carries which fact, the normalisation and the agreement tolerance come from
``config/sync_map.json``. A row's result is MATCH, MISMATCH, MISSING (a source that must carry it
does not), NO LINK (the interface never came online, counted once as a communication failure) or
INFO (shown only)."""
from __future__ import annotations

import datetime as dt
import re
from typing import Any

from . import paths
from .util import read_json

MATCH, MISMATCH, MISSING, NO_LINK, INFO = "MATCH", "MISMATCH", "MISSING", "NO LINK", "INFO"
SOURCES = ("ref", "ble", "ocpp", "rms")
SOURCE_LABEL = {"ref": "Reference", "ble": "BLE", "ocpp": "OCPP", "rms": "RMS"}


def load_map() -> dict[str, Any]:
    return read_json(paths.APP_DIR / "config" / "sync_map.json", {}) or {}


# ---------------------------------------------------------------------------- normalisation
_FW = re.compile(r"(\d+(?:\.\d+){1,4})")


def _fw(v: Any) -> str | None:
    """'B:FC41D..._M:35.39.4.13_EM1:1.0.3' -> '35.39.4.13'; 'V35.43.0.16' -> '35.43.0.16';
    'BL_V1.35.25.00.14' -> '1.35.25.0.14' (leading zeros dropped in each part)."""
    text = str(v)
    m = re.search(r"_M:([^_]+)", text) or re.search(r"\bM:([^_]+)", text)
    if m:
        text = m.group(1)
    m2 = _FW.search(text)
    if not m2:
        return text.strip() or None
    return ".".join(str(int(p)) for p in m2.group(1).split("."))


def _num(v: Any) -> float | None:
    if v is None or v == "" or isinstance(v, bool):
        return float(v) if isinstance(v, bool) else None
    try:
        return float(v)
    except (TypeError, ValueError):
        m = re.search(r"-?\d+(\.\d+)?", str(v))
        return float(m.group(0)) if m else None


def _bool(v: Any) -> bool | None:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    s = str(v).strip().lower()
    if s in ("1", "true", "yes", "on", "online", "connected", "enabled"):
        return True
    if s in ("0", "false", "no", "off", "offline", "disconnected", "disabled"):
        return False
    n = _num(s)
    return None if n is None else n != 0


def normalise(kind: str, source: str, v: Any, smap: dict[str, Any]) -> Any:
    """A raw value -> the comparable form for its kind. None = no value."""
    if v is None or v == "" or v == []:
        return None if kind != "alarms" else (() if v == [] else None)
    if kind == "text":
        return str(v).strip()
    if kind == "fw":
        return _fw(v)
    if kind == "mac":
        h = re.sub(r"[^0-9A-Fa-f]", "", str(v)).upper()
        return h or None
    if kind == "client_id":
        serial, _, mac = str(v).partition("|")
        return f"{serial.strip()}|{re.sub(r'[^0-9A-Fa-f]', '', mac).upper()}"
    if kind == "host":
        s = re.sub(r"^[a-z]+://", "", str(v).strip(), flags=re.I)
        return s.split("/")[0].split(":")[0].lower() or None
    if kind == "path":
        return str(v).strip().strip("/") or "/"
    if kind == "num":
        return _num(v)
    if kind == "bool":
        return _bool(v)
    if kind == "status":
        table = (smap.get("status_map") or {}).get(source) or {}
        key = str(int(v)) if source == "rms" and _num(v) is not None else str(v)
        return table.get(key, str(v).upper())
    if kind == "cp":
        table = (smap.get("cp_map") or {}).get(source) or {}
        key = str(int(v)) if source == "rms" and _num(v) is not None else str(v)
        return table.get(key, table.get(str(v), str(v)[:1].upper()))
    if kind == "cp_volts":
        # RMS has no CP-state field: the state from the positive PWM voltage (51.4.2.4)
        x = _num(v)
        if x is None:
            return None
        return "A" if x > 10.5 else "B" if x > 7.5 else "C" if x > 4.5 else "D" if x > 1.5 else "E" if x > -1.5 else "F"
    if kind == "alarms":
        if isinstance(v, (list, tuple, set)):
            return tuple(sorted(str(x) for x in v))
        return (str(v),)
    return v


def _agree(kind: str, a: Any, b: Any, spec: dict[str, Any]) -> bool:
    if kind == "num":
        if spec.get("magnitude"):      # sizes only: RMS sends the CP negative level without its sign
            a, b = abs(float(a)), abs(float(b))
        tol = float(spec.get("tol_abs") or 0.0)
        if spec.get("tol_pct"):
            tol = max(tol, abs(float(b)) * float(spec["tol_pct"]) / 100.0)
        return abs(float(a) - float(b)) <= tol + 1e-9
    return a == b


def compare(spec: dict[str, Any], raw: dict[str, Any], smap: dict[str, Any], offline: set[str] | None = None) -> dict[str, Any]:
    """One row: raw values per source -> {label, values (display), result, detail}."""
    kind = str(spec.get("norm") or "text")
    offline = offline or set()
    expect = [s for s in spec.get("expect") or [] if s in SOURCES]
    norm = {s: normalise(str(spec.get(f"norm_{s}") or kind), s, raw.get(s), smap) for s in SOURCES if s in raw}
    present = {s: v for s, v in norm.items() if v is not None}
    row: dict[str, Any] = {"key": spec.get("key"), "label": spec.get("label") or spec.get("key"),
                           "values": {s: _show(raw.get(s)) for s in SOURCES if spec.get(s) or s in raw},
                           "expect": expect}
    if spec.get("when_ref") and raw.get("ref") is None:
        # compared only when the reference has a value (e.g. duty only while the scope sees PWM)
        row.update(result=INFO, detail="not compared: " + str(spec.get("when_ref_text") or "no reference value (PWM off)"),
                   missing=[], no_link=[])
        return row
    missing = [s for s in expect if s not in present]
    no_link = [s for s in missing if s in offline]
    gaps = [s for s in missing if s not in offline]

    # disagreements: every pair of present values (alarms: OCPP only says 'alarm' or 'no alarm')
    bad: list[str] = []
    items = list(present.items())
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            (sa, va), (sb, vb) = items[i], items[j]
            if kind == "alarms" and "ocpp" in (sa, sb):
                ok = bool(va) == bool(vb)
            else:
                try:
                    ok = _agree(kind, va, vb, spec)
                except (TypeError, ValueError):
                    ok = False
            if not ok:
                bad.append(f"{SOURCE_LABEL[sa]} {_show(raw.get(sa))} vs {SOURCE_LABEL[sb]} {_show(raw.get(sb))}")
    if bad:
        row.update(result=MISMATCH, detail="; ".join(bad))
    elif gaps:
        row.update(result=MISSING, detail="no value from " + ", ".join(SOURCE_LABEL[s] for s in gaps))
    elif no_link:
        row.update(result=NO_LINK, detail=", ".join(SOURCE_LABEL[s] for s in no_link) + " not online")
    elif len(present) >= 2:
        row.update(result=MATCH, detail="")
    else:
        row.update(result=INFO, detail="only one source")
    row["missing"], row["no_link"] = gaps, no_link
    return row


def _show(v: Any) -> str:
    if v is None or v == "":
        return "-"
    if isinstance(v, float):
        return f"{v:.4g}"
    if isinstance(v, (list, tuple, set)):
        return ", ".join(str(x) for x in v) or "none"
    if isinstance(v, bool):
        return "yes" if v else "no"
    return str(v)


# ---------------------------------------------------------------------------- source lookups
def _ocpp_value(path: str, ocpp: dict[str, Any], at: float | None, until: float | None) -> Any:
    msgs = [m for m in ocpp.get("messages") or [] if m.get("dir") == "in" and m.get("type") == 2]
    if path.startswith("boot."):
        boots = [m for m in msgs if m.get("action") == "BootNotification"]
        return (boots[-1].get("payload") or {}).get(path[5:]) if boots else None
    if path.startswith("conn."):
        return (ocpp.get("conn") or {}).get(path[5:])
    limit = until if until is not None else (at if at is not None else float("inf"))
    if path in ("status", "status_error"):
        sts = [m for m in msgs if m.get("action") == "StatusNotification" and m["t"] <= limit
               and int((m.get("payload") or {}).get("connectorId") or 0) >= 1]
        if not sts:
            return None
        # The snapshot triggers a StatusNotification at `at`: its reply (the first status
        # after `at`) is the value for this snapshot. A later spontaneous status in the
        # window belongs to the next state change, so it must not win.
        reply = [m for m in sts if at is not None and m["t"] >= at]
        pick = reply[0] if reply else sts[-1]
        p = pick.get("payload") or {}
        if path == "status":
            return p.get("status")
        err = p.get("errorCode")
        return [] if err in (None, "", "NoError") else [str(err)]
    if path.startswith("meter."):
        want = path[6:]
        mvs = [m for m in msgs if m.get("action") == "MeterValues" and m["t"] <= limit]
        for m in reversed(mvs):
            for mv in (m.get("payload") or {}).get("meterValue") or []:
                for sv in mv.get("sampledValue") or []:
                    if (sv.get("measurand") or "Energy.Active.Import.Register") == want \
                            and sv.get("phase") in (None, "", "L1", "L1-N"):
                        v = _num(sv.get("value"))
                        if v is not None and want.startswith("Energy") and (sv.get("unit") or "Wh") == "Wh":
                            v = round(v / 1000.0, 4)
                        return v
        return None
    return None


def _rms_value(path: str, rms: dict[str, Any], packet: dict[str, Any] | None = None) -> Any:
    if path == "topic:client_id":
        return rms.get("client_id") or None
    if path == "topic:online":
        return bool(rms.get("online")) if rms.get("subscribed") else None
    msg_type, _, key = path.partition(":")
    if packet is None:
        pkts = [p for p in rms.get("packets") or [] if p.get("dir") == "dev" and p.get("type") == msg_type]
        packet = pkts[-1] if pkts else None
    if packet is None:
        return None
    f = packet.get("fields") or {}
    if key == "alarms":
        from .ble_items import alarm_names
        lo, hi = f.get("51.3.1"), f.get("51.3.2")
        if lo is None and hi is None:
            return None
        return alarm_names((int(_num(hi) or 0) << 32) | int(_num(lo) or 0))
    return f.get(key)


def _iso(text: Any) -> float | None:
    if not text:
        return None
    try:
        return dt.datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


# ---------------------------------------------------------------------------- build
def build(data: dict[str, Any], smap: dict[str, Any] | None = None) -> dict[str, Any]:
    """data = {connect, config, ref, ble, snaps, ocpp: {messages, conn}, rms: {packets, client_id,
    subscribed, online}, events: {ble_start_t, ble_stop_t}} -> the comparison."""
    smap = smap or load_map()
    sess_cfg = smap.get("session") or {}
    ocpp = data.get("ocpp") or {}
    rms = data.get("rms") or {}
    connect = list(data.get("connect") or [])
    offline = {c["iface"] for c in connect if not c.get("ok") and c.get("iface") in ("ocpp", "rms")}
    # The PC could not watch a link itself (setup: e.g. the broker refused EVAC's own RMS login): its
    # values are unknown, not "the charger is offline", so they are never compared.
    if "rms" in {c["iface"] for c in connect if c.get("setup")}:
        rms = {}
    problems: list[dict[str, str]] = []

    # ---- identity / configuration
    identity = []
    end = data.get("end") or {}
    run_mode = ((data.get("network") or {}).get("mode") or "").lower()
    for spec in smap.get("identity") or []:
        if run_mode and spec.get("net_modes") and run_mode not in spec["net_modes"]:
            continue            # the other OCPP network (cfg.net_mode): not part of this run
        raw: dict[str, Any] = {}
        at_end = bool(spec.get("at_end") and end)
        if spec.get("ref") and not at_end:
            raw["ref"] = (data.get("ref") or {}).get(spec["ref"])
        if spec.get("ble"):
            src = end.get("ble") if at_end else data.get("ble")
            raw["ble"] = (src or {}).get(spec["ble"])
        if spec.get("ocpp"):
            if at_end and spec["ocpp"] == "conn.connected":
                raw["ocpp"] = end.get("ocpp_alive")
            else:
                raw["ocpp"] = _ocpp_value(spec["ocpp"], ocpp, None, None)
        if spec.get("rms"):
            raw["rms"] = _rms_value(spec["rms"], rms)
        row = compare(spec, raw, smap, offline)
        if at_end:
            row["label"] = f"{row['label']} (end of test)"
            row["values"].pop("ref", None)
        identity.append(row)

    # ---- state per sequence step
    snaps = sorted(data.get("snaps") or [], key=lambda s: s["t"])
    grace = float(sess_cfg.get("ocpp_status_grace_s") or 4.0)
    reply_s = float(sess_cfg.get("rms_reply_s") or 15.0)
    rms_status = [p for p in rms.get("packets") or [] if p.get("dir") == "dev" and p.get("type") == "status"]
    ocpp_lost: list[Any] = []
    state = []
    for i, snap in enumerate(snaps):
        nxt = snaps[i + 1]["t"] if i + 1 < len(snaps) else None
        # what each interface said by the end of this snapshot (the snapshot waits for its replies)
        t_end = snap.get("t_end")
        until = (t_end + 0.5) if t_end is not None else snap["t"] + grace
        if nxt is not None:
            until = min(until, nxt)
        req = snap.get("rms_req_t", snap["t"])
        end = (t_end + 0.5) if t_end is not None else req + reply_s
        if nxt is not None:
            end = min(end, nxt)
        # the reply to this snapshot's trig.stat; else the newest status before the end of the snapshot:
        # the charger publishes status on every change, so the last one sent is the current state
        # (bench 2026-12-10: the charger often did not answer trig.stat, but had just sent the change)
        pkt = next((p for p in rms_status if req <= p["t"] < end), None)
        rms_how = "reply" if pkt else ""
        if pkt is None:
            # never a packet from before this step's state change: it describes the previous state
            since = float(snap.get("changed_t") or 0.0)
            before = [p for p in rms_status if since <= p["t"] < end]
            pkt = before[-1] if before else None
            rms_how = "last sent" if pkt else ""
        snap["rms_packet_t"] = pkt["t"] if pkt else None
        # OCPP: a TriggerMessage the charger did not answer = its WebSocket is gone (the server may
        # not know yet): its last StatusNotification is stale, so OCPP counts as not linked here
        ocpp_dead = snap.get("ocpp_trigger") == "no_reply"
        if ocpp_dead:
            ocpp_lost.append(snap.get("n"))
        rows = []
        for spec in smap.get("state") or []:
            raw = {}
            if spec.get("ref"):
                raw["ref"] = (snap.get("ref") or {}).get(spec["ref"])
            if spec.get("ble"):
                raw["ble"] = (snap.get("ble") or {}).get(spec["ble"])
            if spec.get("ocpp"):
                raw["ocpp"] = None if ocpp_dead else _ocpp_value(spec["ocpp"], ocpp, snap["t"], until)
            if spec.get("rms"):
                raw["rms"] = _rms_value(spec["rms"], rms, pkt) if pkt else None
            row = compare(spec, raw, smap, offline | ({"ocpp"} if ocpp_dead else set())
                          | ({"rms"} if rms.get("subscribed") and not pkt and "rms" not in offline else set()))
            if ocpp_dead and "ocpp" in spec.get("expect", []) and row["result"] == NO_LINK:
                row["detail"] = "OCPP did not answer TriggerMessage (link lost)"
            if pkt is None and "rms" in spec.get("expect", []) and "rms" not in offline and row["result"] == NO_LINK:
                row.update(result=MISSING, detail="no RMS status packet after the status request")
                row["missing"] = ["rms"]
                row["no_link"] = []
            rows.append(row)
        state.append({"n": snap.get("n"), "label": snap.get("label"), "t": snap["t"], "rows": rows,
                      "rms_packet": bool(pkt), "rms_packet_how": rms_how,
                      "ocpp_trigger": snap.get("ocpp_trigger") or "", "settle": snap.get("settle")})

    # ---- session events
    session = _session(data, ocpp, rms, smap, offline | ({"ocpp"} if ocpp_lost else set()))

    # ---- problems (nature / cause / rectification)
    for c in connect:
        if not c.get("ok"):
            problems.append({"kind": "setup" if c.get("setup") else "comm",
                             "nature": c.get("nature") or f"{c.get('label')} did not come online.",
                             "cause": c.get("cause") or "", "fix": c.get("fix") or ""})
    if ocpp_lost:
        cell = None
        if rms_status:
            f = rms_status[-1].get("fields") or {}
            cell = (_bool(f.get("51.2.4")), _bool(f.get("51.2.3")))
        sim_mode = (data.get("network") or {}).get("mode") == "sim"
        on_cell = cell is not None and cell[0] and not cell[1] and not sim_mode
        problems.append({
            "kind": "comm",
            "nature": f"OCPP stopped answering at steps {', '.join(str(n) for n in ocpp_lost)}: no reply to "
                      "TriggerMessage, so OCPP values there were not compared."
                      + (" RMS reports cellular connected and Wi-Fi not connected." if on_cell else ""),
            "cause": ("Firmware: OCPP should stay on Wi-Fi while RMS uses the SIM, but when the SIM data link came "
                      "up the charger made cellular the active connection for OCPP too: it closed the Wi-Fi "
                      "WebSocket and reconnected over cellular, where the mock CSMS on the PC hotspot "
                      "(192.168.137.1) cannot be reached. Bench 2026-12-10, uart.log: 'NetworkArbiter: active "
                      "bearer none -> ppp0(gsm)' although WLAN_CONNECTED and OCPP was open over Wi-Fi, then "
                      "WebSocket reconnects ERROR_TIMEOUT and Wi-Fi status queries (AT+QSTAST) unanswered."
                      if on_cell else
                      ("The charger's OCPP WebSocket over cellular closed (signal or SIM data lost, the tunnel or "
                       "port forward to the PC stopped, or a charger reset) and it did not reconnect."
                       if sim_mode else
                       "The charger's OCPP WebSocket closed (Wi-Fi lost, network switch or charger reset) and it did "
                       "not reconnect to the mock CSMS.")),
            "fix": ("Report to firmware with uart.log ('Link is up (ppp0)', 'NetworkArbiter: active bearer', "
                    "'WebSocket: Gracefully Closed'): the network arbiter must count Wi-Fi as an active bearer and "
                    "keep OCPP on Wi-Fi when the SIM connects for RMS. Retest TC_02 on the fixed firmware."
                    if on_cell else
                    ("Check uart.log for 'WebSocket' and PPP lines at that time and tunnel.log in the run folder; "
                     "run again." if sim_mode else
                     "Check uart.log for 'WebSocket' lines at that time; keep the charger on the hotspot and run again."))})
    for row in identity:
        _row_problem(problems, row, "identity")
    for st in state:
        for row in st["rows"]:
            _row_problem(problems, row, f"step {st['n']} ({st['label']})")
    for row in session:
        _row_problem(problems, row, "session")
    for cfg in data.get("config") or []:
        if cfg.get("ok") is False:
            problems.append({"kind": "config", "nature": f"{cfg['label']}: wrote '{cfg.get('written')}', read back "
                                                         f"'{cfg.get('read')}'.",
                             "cause": "The charger did not store the value: the BLE command was rejected or is "
                                      "echo-only on this firmware, or the value is too long / out of range.",
                             "fix": f"Check the BLE log for the {cfg.get('item')} frames and the firmware's limits "
                                    "for this item; correct the value in the profile."})
    problems = _group(problems)
    counts = {"mismatch": sum(1 for p in problems if p["kind"] == "mismatch"),
              "missing": sum(1 for p in problems if p["kind"] == "missing"),
              "comm": sum(1 for p in problems if p["kind"] == "comm"),
              "config": sum(1 for p in problems if p["kind"] == "config"),
              "setup": sum(1 for p in problems if p["kind"] == "setup")}
    rows_all = identity + [r for st in state for r in st["rows"]] + session
    counts["match"] = sum(1 for r in rows_all if r["result"] == MATCH)
    counts["rows"] = len(rows_all)
    return {"connect": connect, "config": list(data.get("config") or []), "identity": identity, "state": state,
            "session": session, "problems": problems, "counts": counts,
            "client_id": rms.get("client_id"), "hotspot": data.get("hotspot") or {},
            "network": data.get("network") or {"mode": "wifi"}}


def _group(problems: list[dict[str, str]]) -> list[dict[str, str]]:
    """The same gap or mismatch at several steps -> one problem listing the steps."""
    out: list[dict[str, Any]] = []
    index: dict[tuple[str, str], dict[str, Any]] = {}
    for p in problems:
        key = (p["kind"], p.get("group") or "")
        if not p.get("group") or key not in index:
            q = dict(p)
            q["wheres"] = [p["where"]] if p.get("where") else []
            out.append(q)
            if p.get("group"):
                index[key] = q
            continue
        q = index[key]
        q["wheres"].append(p["where"])
        q["details"] = q.get("details", [q.get("first_detail", "")]) + [p.get("first_detail", "")]
    for q in out:
        if len(q.get("wheres") or []) > 1:
            steps = ", ".join(w.split(" (")[0].replace("step ", "") for w in q["wheres"])
            q["nature"] = f"{q['label']}: {q['summary']} at steps {steps}" + (
                f" ({'; '.join(d for d in q.get('details', []) if d)[:400]})." if q["kind"] == "mismatch" else ".")
        for k in ("group", "first_detail", "details", "summary", "label"):
            q.pop(k, None)
    return out


_CAUSES = {
    "fw": ("The interfaces report the version from different places (BootNotification is built from the module, "
           "main and meter versions) and one of them is stale or formatted differently.",
           "Report it to firmware with this table: all three should name the running version."),
    "serial": ("The serial number is stored once (0x4B) but one interface sends a cached or default value "
               "(for example 123456789012345 after a full reset).", "Write the serial again over BLE (0x4B) and check "
               "the identity sent in BootNotification and sysinfo.conf; report it to firmware if it still differs."),
    "status": ("The interfaces map the charger state to their own status at different moments, or one of them "
               "is not updated on this transition.", "Check the event timeline at this step: if one interface keeps "
               "the old status, report the transition to firmware with uart.log, ocpp.jsonl and rms.jsonl."),
}


def _row_problem(problems: list[dict[str, str]], row: dict[str, Any], where: str) -> None:
    label = row["label"]
    if row["result"] == MISMATCH:
        cause, fix = _CAUSES.get(row.get("key") or "", (
            "The interfaces disagree: one of them reports a stale, rounded or differently scaled value, or the "
            "values were sampled at different moments.",
            "Compare the raw values in ble.log, ocpp.jsonl and rms.jsonl at this time; if the difference is real, "
            "report it to firmware with this table. If it is only a scale or rounding difference, correct the map "
            "in config/sync_map.json."))
        problems.append({"kind": "mismatch", "where": where, "nature": f"{label} ({where}): {row['detail']}.",
                         "cause": cause, "fix": fix, "group": f"{row.get('key')}", "label": label,
                         "summary": "the interfaces disagree", "first_detail": row["detail"]})
    elif row["result"] == MISSING:
        srcs = ", ".join(SOURCE_LABEL[s] for s in row.get("missing") or []) or "one interface"
        problems.append({"kind": "missing", "where": where, "nature": f"{label} ({where}): no value from {srcs}.",
                         "group": f"{row.get('key')}|{srcs}", "label": label, "summary": f"no value from {srcs}",
                         "cause": (f"{srcs} did not send this value: the field is absent from the message, the "
                                   "request was not answered in time, or the message was never sent."),
                         "fix": (f"Check {srcs} traffic at this time (ble.log / ocpp.jsonl / rms.jsonl). If the field "
                                 "is not implemented, report it to firmware; if it uses another key, correct "
                                 "config/sync_map.json.")})


def _session(data: dict[str, Any], ocpp: dict[str, Any], rms: dict[str, Any], smap: dict[str, Any],
             offline: set[str]) -> list[dict[str, Any]]:
    cfg = smap.get("session") or {}
    ev = data.get("events") or {}
    msgs = [m for m in ocpp.get("messages") or [] if m.get("dir") == "in" and m.get("type") == 2]
    rows: list[dict[str, Any]] = []
    t_start, t_stop = ev.get("ble_start_t"), ev.get("ble_stop_t")
    pnp = ev.get("start_by") == "plug-in"          # plug & play: plug-in / unplug instead of BLE start / stop
    start_by, stop_by = ("plug-in", "unplug") if pnp else ("BLE start", "BLE stop")
    # only this session's transaction: a charger that was offline sends its stored transactions when it
    # connects (bench 2026-12-10: StartTransaction of 09:02:20 replayed at boot = '-305 s clock')
    slack = 2.0
    start = next((m for m in msgs if m.get("action") == "StartTransaction"
                  and (t_start is None or m["t"] >= t_start - slack)), None)
    stop = next((m for m in msgs if m.get("action") == "StopTransaction"
                 and (t_stop is None or m["t"] >= t_stop - slack)), None)
    replayed = [m for m in msgs if m.get("action") in ("StartTransaction", "StopTransaction")
                and t_start is not None and m["t"] < t_start - slack]
    rms_status = [p for p in rms.get("packets") or [] if p.get("dir") == "dev" and p.get("type") == "status"]
    charging = [p for p in rms_status if normalise("status", "rms", (p.get("fields") or {}).get("51.4.2.3.1"), smap) == "CHARGING"
                and (t_start is None or p["t"] >= t_start - slack)]

    def lat(t: float | None, t0: float | None) -> str | None:
        return None if t is None or t0 is None else f"{t - t0:+.1f} s"

    rows.append(compare({"key": "session_start", "label": f"Session start seen (after the {start_by})",
                         "expect": ["ocpp", "rms"], "norm": "bool"},
                        {"ble": t_start is not None, "ocpp": start is not None or None,
                         "rms": bool(charging) or None}, smap, offline))
    rows[-1]["values"] = {"ble": ("EV plugged in" if pnp else "start sent") if t_start is not None else "-",
                          "ocpp": f"StartTransaction {lat(start['t'], t_start) or ''}".strip() if start else "-",
                          "rms": f"status Charging {lat(charging[0]['t'], t_start) or ''}".strip() if charging else "-"}
    after_stop = [p for p in rms_status if t_stop is not None and p["t"] >= t_stop]
    rows.append(compare({"key": "session_stop", "label": f"Session stop seen (after the {stop_by})",
                         "expect": ["ocpp", "rms"], "norm": "bool"},
                        {"ble": t_stop is not None, "ocpp": stop is not None or None,
                         "rms": (bool(after_stop) and normalise("status", "rms", (after_stop[0].get("fields") or {}).get("51.4.2.3.1"), smap) != "CHARGING") or None},
                        smap, offline))
    rows[-1]["values"] = {"ble": ("EV unplugged" if pnp else "stop sent") if t_stop is not None else "-",
                          "ocpp": f"StopTransaction {lat(stop['t'], t_stop) or ''}".strip() if stop else "-",
                          "rms": f"status {(after_stop[0].get('fields') or {}).get('51.4.2.3.1')} {lat(after_stop[0]['t'], t_stop) or ''}".strip() if after_stop else "-"}
    # session values
    sp = (start or {}).get("payload") or {}
    tp = (stop or {}).get("payload") or {}
    # RMS session block 51.4.2.7 (.1 ongoing, .3 session energy, .4 start energy, .7 start time): the
    # first packet after the stop (the closed session), else the last one while it ran. The session ID
    # (.2) can be 0 on this firmware, so it is not used to find the session.
    last_sess = None
    in_sess = [p for p in rms_status if (t_start is None or p["t"] >= t_start - slack)
               and str((p.get("fields") or {}).get("51.4.2.7.7") or "")[:4] not in ("", "1900")]
    after = [p for p in in_sess if t_stop is not None and p["t"] >= t_stop]
    ongoing = [p for p in in_sess if _num((p.get("fields") or {}).get("51.4.2.7.1")) == 1]
    if after:
        last_sess = after[0].get("fields") or {}
    elif ongoing:
        last_sess = ongoing[-1].get("fields") or {}
    tol = {"tol_abs": float(cfg.get("energy_tol_kwh") or 0.02)}
    meter_start = _num(sp.get("meterStart"))
    meter_stop = _num(tp.get("meterStop"))
    rows.append(compare({"key": "meter_start", "label": "Energy register at start (kWh)", "norm": "num",
                         "expect": ["ocpp", "rms"], **tol},
                        {"ble": (data.get("events") or {}).get("ble_energy_at_start"),
                         "ocpp": None if meter_start is None else round(meter_start / 1000.0, 4),
                         "rms": (last_sess or {}).get("51.4.2.7.4")}, smap, offline))
    sess_ocpp = None if meter_start is None or meter_stop is None else round((meter_stop - meter_start) / 1000.0, 4)
    rows.append(compare({"key": "session_energy", "label": "Session energy (kWh)", "norm": "num",
                         "expect": ["ble", "ocpp", "rms"], **tol},
                        {"ble": (data.get("events") or {}).get("ble_session_energy"), "ocpp": sess_ocpp,
                         "rms": (last_sess or {}).get("51.4.2.7.3")}, smap, offline))
    if replayed:
        rows.append({"key": "ocpp_replayed", "label": "Earlier transactions sent at connect (not this session)",
                     "result": INFO, "detail": "stored while offline, sent when OCPP connected; not compared",
                     "values": {"ocpp": ", ".join(f"{m.get('action')} {((m.get('payload') or {}).get('timestamp') or '')}"
                                                  for m in replayed)},
                     "expect": [], "missing": [], "no_link": []})
    rows.append({"key": "session_id", "label": "Session / transaction ID", "result": INFO, "detail": "numbered separately",
                 "values": {"ocpp": _show(tp.get("transactionId")),
                            "rms": _show((last_sess or {}).get("51.4.2.7.2"))}, "expect": [], "missing": [], "no_link": []})
    # clocks: the charger's timestamps against the PC's receive time
    clock_tol = float(cfg.get("clock_tol_s") or 60)
    for name, src, msg, stamp in (("OCPP clock (StartTransaction.timestamp)", "ocpp", start, sp.get("timestamp")),
                                  ("RMS clock (status timestamp)", "rms", rms_status[-1] if rms_status else None,
                                   ((rms_status[-1].get("fields") or {}).get("timestamp") if rms_status else None))):
        ts = _iso(stamp)
        if msg is None or ts is None:
            rows.append({"key": f"clock_{src}", "label": name, "result": INFO if src in offline or msg is None else MISSING,
                         "detail": "no timestamp", "values": {src: "-"}, "expect": [src] if msg else [],
                         "missing": [src] if msg is not None and ts is None else [], "no_link": []})
            continue
        off = ts - float(msg.get("wall") or 0)
        ok = abs(off) <= clock_tol
        rows.append({"key": f"clock_{src}", "label": name, "result": MATCH if ok else MISMATCH,
                     "detail": "" if ok else f"charger clock {off:+.0f} s from the PC (allowed ±{clock_tol:g} s)",
                     "values": {"ref": "PC time", src: f"{off:+.1f} s"}, "expect": [src], "missing": [], "no_link": []})
    return rows
