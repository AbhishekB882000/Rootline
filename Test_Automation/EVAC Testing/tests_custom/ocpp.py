"""OCPP judges and steps that need the mock CSMS's message log."""
from __future__ import annotations

import logging
from typing import Any

from evac.core.errors import NotMeasured, StepFailed
from evac.core.registry import judge, step, value
from evac.expr import Arg
from evac.ocpp.csms import CALLERROR
from evac.steps.common import J, as_list, val
from evac.steps.csms_steps import collected, server
from evac.util import as_number, fmt

log = logging.getLogger(__name__)


def _flag(name: str, text: str) -> None:
    def fn(ctx: Any) -> Any:
        if name not in ctx.vars:
            raise NotMeasured(f"{name} was not determined (did its step run?)")
        v = ctx.vars[name]
        return J(v is True, v, text)
    fn.__doc__ = text
    judge(name)(fn)


for _n, _t in (("connected_with_correct_pw", "connects with the right password"),
               ("refused_with_wrong_pw", "refused with a wrong password"),
               ("connected_trusted", "connects to a server signed by the installed CA"),
               ("refused_untrusted", "refuses a server signed by another CA"),
               ("charging_continued_offline", "charging continued while the CSMS was offline"),
               ("connected", "connected to RMS"), ("telemetry_received", "RMS telemetry received"),
               ("wrong_pw_failed", "a wrong Wi-Fi password fails")):
    _flag(_n, _t)


@judge("intervals_respected")
def intervals_respected(ctx: Any, *expected: Arg, tol: Arg | None = None) -> Any:
    times = ctx.vars.get("_boot_times")
    if not times or len(times) < len(expected) + 1:
        raise NotMeasured(f"only {len(times or [])} BootNotifications recorded")
    want = [float(as_number(e.value(ctx))) for e in expected]
    t = float(as_number(tol.value(ctx))) if tol is not None else 3.0
    gaps = [round(b - a, 2) for a, b in zip(times, times[1:])]
    ok = all(abs(g - w) <= t for g, w in zip(gaps, want))
    return J(ok, gaps, f"{fmt(want)} ± {t:g} s", f"statuses {fmt(ctx.vars.get('_boot_statuses'))}")


@judge("intervals_tol")
def intervals_tol(ctx: Any, nominal: Arg, tol: Arg) -> Any:
    n, t = float(as_number(val(ctx, nominal))), float(as_number(val(ctx, tol)))
    store = ctx.vars.get("_collect") or {}
    action = "MeterValues" if "MeterValues" in store else "Heartbeat"
    msgs = collected(ctx, action)
    if action == "MeterValues" and len(msgs) < 3:
        msgs = server(ctx).calls("MeterValues", since=ctx.meta.get("csms_mark", 0))
    times = [m["t"] for m in msgs]
    if len(times) < 2:
        raise NotMeasured(f"fewer than two {action} messages")
    gaps = [round(b - a, 2) for a, b in zip(times, times[1:])]
    bad = [g for g in gaps if abs(g - n) > t]
    return J(not bad, gaps[:12], f"{n:g} ± {t:g} s", f"{action}: {len(bad)} of {len(gaps)} intervals out of tolerance")


def _statuses(ctx: Any, action: str, index: int = -1) -> list[str]:
    entries = (ctx.vars.get("_collect") or {}).get(action) or []
    if not entries:
        raise NotMeasured(f"{action} was not collected")
    msgs = collected(ctx, action, index)
    out = []
    start = entries[index].get("start_status")
    if start:
        out.append(start)
    for m in msgs:
        p = m.get("payload") or {}
        if action == "StatusNotification" and p.get("connectorId") != 1:
            continue
        s = p.get("status")
        if s and (not out or out[-1] != s):
            out.append(s)
    return out


@judge("sequence_eq")
def sequence_eq(ctx: Any, seq: Arg, expected: Arg) -> Any:
    want = [str(x) for x in as_list(expected.value(ctx))]
    if seq.ident == "status":
        store = ctx.vars.get("_collect") or {}
        if "StatusNotification" in store:
            got = _statuses(ctx, "StatusNotification")
        else:
            got = [str(s) for s in as_list(ctx.vars.get("status")) if s]
    else:
        got = [str(s) for s in as_list(val(ctx, seq)) if s]
    dedup: list[str] = []
    for s in got:
        if not dedup or dedup[-1] != s:
            dedup.append(s)
    return J(dedup == want, dedup, f"= {want}")


@value("good", bare=True)
def good(ctx: Any) -> list[str]:
    """OCPP-22: statuses of the first firmware update (the good image)."""
    return _statuses(ctx, "FirmwareStatusNotification", 0)


@value("corrupt_last", bare=True)
def corrupt_last(ctx: Any) -> str:
    """OCPP-22: the last status of the second firmware update (the corrupt image)."""
    s = _statuses(ctx, "FirmwareStatusNotification", 1) if len((ctx.vars.get("_collect") or {}).get("FirmwareStatusNotification") or []) > 1 else []
    if not s:
        raise NotMeasured("no status for the corrupt image")
    return s[-1]


@judge("fw_unchanged_after_corrupt")
def fw_unchanged_after_corrupt(ctx: Any) -> Any:
    boots = [e for e in ctx.vars.get("_expected", []) if e["action"] == "BootNotification" and e["ok"]]
    if not boots:
        raise NotMeasured("no BootNotification after the good update")
    good_v = boots[-1]["payload"].get("firmwareVersion")
    srv = server(ctx)
    later = srv.calls("BootNotification", since=ctx.meta.get("csms_consumed", {}).get("BootNotification", 0))
    now_v = later[-1]["payload"].get("firmwareVersion") if later else good_v
    if ctx.has("ble") and ctx.run.flags.get("ble"):
        try:
            now_v = ctx.drv("ble").read("fw_version")
        except Exception:
            log.debug("the BLE version read is optional here: the OCPP value decides", exc_info=True)  # reviewed
    # BootNotification carries 'B:<module>_M:<a.b.c.d>_EM1..' (D-33); BLE 0x52 just a.b.c.d
    same = str(now_v) == str(good_v) or (bool(now_v) and str(now_v) in str(good_v))
    return J(same, now_v, f"= {good_v}")


@judge("measurands_eq")
def measurands_eq(ctx: Any, want: Arg) -> Any:
    expected = sorted(str(x) for x in as_list(val(ctx, want)))
    msgs = server(ctx).calls("MeterValues", since=ctx.meta.get("csms_mark", 0))
    if not msgs:
        raise NotMeasured("no MeterValues received")
    seen = set()
    for m in msgs:
        for mv in (m.get("payload") or {}).get("meterValue") or []:
            for sv in mv.get("sampledValue") or []:
                seen.add(sv.get("measurand", "Energy.Active.Import.Register"))
    return J(sorted(seen) == expected, sorted(seen), f"= {expected}")


@judge("values_match_ref")
def values_match_ref(ctx: Any, pct: Arg) -> Any:
    tol = float(as_number(val(ctx, pct)))
    msgs = server(ctx).calls("MeterValues", since=ctx.meta.get("csms_mark", 0))
    t_series = ctx.series.get("time_s") or []
    ref = ctx.series.get("i_ph") or []
    t0 = ctx.vars.get("_record_t0")
    if not msgs or not ref or t0 is None:
        raise NotMeasured("no MeterValues or no reference current recorded during the session")
    errs = []
    for m in msgs:
        cur = [float(sv["value"]) for mv in (m["payload"] or {}).get("meterValue") or []
               for sv in mv.get("sampledValue") or [] if sv.get("measurand") == "Current.Import"]
        if not cur:
            continue
        rel = m["t"] - t0
        k = min(range(len(t_series)), key=lambda j: abs(t_series[j] - rel)) if t_series else None
        if k is None or ref[k] is None:
            continue
        r = ref[k] if isinstance(ref[k], list) else [ref[k]]
        for a, b in zip(cur, r):
            if abs(float(b)) > 1.0:
                errs.append((a - float(b)) / float(b) * 100)
    if not errs:
        raise NotMeasured("no MeterValues current could be paired with a reference reading")
    worst = max(errs, key=abs)
    return J(abs(worst) <= tol, round(worst, 3), f"± {tol:g} %", f"{len(errs)} readings")


@judge("stop_reason_eq")
def stop_reason_eq(ctx: Any, expected: Arg) -> Any:
    want = expected.value(ctx)
    got = {}
    for e in ctx.vars.get("_expected", []):
        if e["action"] == "StopTransaction" and e["ok"]:
            key = next(iter(e["loop"].values()), None) if e["loop"] else None
            got[str(key)] = (e["payload"] or {}).get("reason")
    if not got:
        raise NotMeasured("no StopTransaction was received")
    return J(all(str(got.get(str(k))) == str(v) for k, v in want.items()), got, f"= {fmt(want)}")


@judge("reconnected_each")
def reconnected_each(ctx: Any) -> Any:
    boots = [e for e in ctx.vars.get("_expected", []) if e["action"] == "BootNotification"]
    if not boots:
        raise NotMeasured("no reboot was waited for")
    return J(all(e["ok"] for e in boots), f"{sum(e['ok'] for e in boots)}/{len(boots)}", "BootNotification after each reset")


@judge("all_expected_received", "all_received")
def all_expected_received(ctx: Any) -> Any:
    exp = ctx.vars.get("_expected") or []
    if not exp:
        raise NotMeasured("nothing was expected")
    bad = [f"{e['action']}" for e in exp if not e["ok"]]
    return J(not bad, f"{len(exp) - len(bad)}/{len(exp)}", "every expected message", ", ".join(bad))


@judge("status_eq")
def status_eq(ctx: Any, expected: Arg) -> Any:
    want = str(val(ctx, expected))
    key = ctx.test.gen_key
    got = (ctx.vars.get("_cfg_status") or {}).get(key)
    if got is None:
        raise NotMeasured(f"no ChangeConfiguration reply for {key}")
    return J(got == want, got, f"= {want}")


def _conf_value(res: dict[str, Any], key: str) -> Any:
    for row in res.get("configurationKey") or []:
        if row.get("key") == key:
            return row.get("value")
    return None


@judge("persisted_if_accepted")
def persisted_if_accepted(ctx: Any) -> Any:
    key = ctx.test.gen_key
    conf = ctx.vars.get("_getconf") or []
    if len(conf) < 2:
        raise NotMeasured("GetConfiguration was not read before and after the power cycle")
    before, after = _conf_value(conf[0], key), _conf_value(conf[-1], key)
    status = (ctx.vars.get("_cfg_status") or {}).get(key)
    sent = next((r["payload"]["value"] for r in ctx.vars.get("_replies", []) if r["action"] == "ChangeConfiguration"), None)
    if status == "Accepted":
        return J(str(after) == str(sent), after, f"= {sent} (accepted, so kept after the power cycle)")
    return J(str(after) == str(before), after, f"= {before} (not accepted, so unchanged)")


@step("expect_status")
def expect_status(ctx: Any, status: Arg) -> None:
    """expect_status(Scheduled | Reserved | ...): the last reply, or the connector's status, is this."""
    want = status.text
    if want == "Scheduled":
        got = ctx.vars.get("availability_status")
        ok = got == want
        ctx.vars.setdefault("_expected", []).append({"action": f"status {want}", "ok": ok, "payload": got, "loop": {}})
        if not ok:
            raise StepFailed(f"expected {want}, got {got}")
        return
    srv = server(ctx)
    msg = srv.wait(lambda m: m["dir"] == "in" and m.get("action") == "StatusNotification"
                   and (m.get("payload") or {}).get("status") == want, float(ctx.param("ocpp_expect_s", 120)),
                   since=ctx.meta.get("csms_mark", 0), stop=ctx.cancel)
    ok = msg is not None
    ctx.vars.setdefault("_expected", []).append({"action": f"status {want}", "ok": ok, "payload": None, "loop": {}})
    if not ok:
        raise StepFailed(f"the charger never reported {want}")


@step("wait_expiry")
def wait_expiry(ctx: Any) -> None:
    """Make a new reservation (the earlier one was used or cancelled), let it expire, and check the
    connector is Available again."""
    from evac.steps.session_steps import stop_session, tracker
    srv = server(ctx)
    if tracker(ctx).charging(ctx) or tracker(ctx).authorized(ctx):
        stop_session(ctx, None)
    ctx.drv("ev").set_state("A")
    expiry = float(ctx.param("reservation_expiry_s", 60))
    from evac.steps.csms_steps import _iso_in
    seq = srv.last_seq()
    res = srv.send("ReserveNow", {"connectorId": 1, "expiryDate": _iso_in(ctx, expiry), "idTag": "A", "reservationId": 2})
    if res.get("status") != "Accepted":
        ctx.vars["available_after_expiry"] = False
        raise StepFailed(f"ReserveNow for the expiry check: {res.get('status')}")
    ctx.sleep(expiry + 10)
    msg = srv.wait(lambda m: m["dir"] == "in" and m.get("action") == "StatusNotification"
                   and (m.get("payload") or {}).get("status") == "Available", 30, since=seq, stop=ctx.cancel)
    ctx.vars["available_after_expiry"] = msg is not None


@judge("B_refused")
def b_refused(ctx: Any) -> Any:
    sb = ctx.vars.get("_start_by") or {}
    if "B" not in sb:
        raise NotMeasured("the start with idTag B was not tried")
    return J(sb["B"] is False, "refused" if sb["B"] is False else "started", "refused")


@judge("A_allowed")
def a_allowed(ctx: Any) -> Any:
    sb = ctx.vars.get("_start_by") or {}
    if "A" not in sb:
        raise NotMeasured("the start with idTag A was not tried")
    return J(sb["A"] is True, "started" if sb["A"] else "refused", "started")


@judge("cancel_accepted")
def cancel_accepted(ctx: Any) -> Any:
    v = ctx.vars.get("cancel_status")
    if v is None:
        raise NotMeasured("CancelReservation was not sent")
    return J(v == "Accepted", v, "Accepted")


@judge("available_after_expiry")
def available_after_expiry(ctx: Any) -> Any:
    v = ctx.vars.get("available_after_expiry")
    if v is None:
        raise NotMeasured("the expiry was not waited for")
    return J(v is True, v, "Available after the reservation expired")


@judge("duty_follows_min_limit")
def duty_follows_min_limit(ctx: Any, delay: Arg) -> Any:
    tol = float(ctx.limit("cp_duty_tol_abs_pct"))
    profiles = ctx.vars.get("_profiles") or []
    cap = min([p["periods"][0]["limit"] for p in profiles if p["purpose"] in ("ChargePointMaxProfile", "TxDefaultProfile")] or [1e9])
    d = ctx.vars.get("duty")
    rows = ctx.vars.get("_track_duty") or []
    problems = []
    if d is None:
        raise NotMeasured("the duty was not measured")
    if abs(float(d) - cap / 0.6) > tol:
        problems.append(f"duty {d:.2f} % vs {cap / 0.6:.2f} %")
    problems += [f"period {r['key']} s: {r['measured']} vs {r['expected']} %" for r in rows if not r["ok"]]
    return J(not problems, {"duty": d, "schedule": [r["measured"] for r in rows]},
             f"min(profile limits)/0.6 ± {tol:g} % within {fmt(val(ctx, delay))} s", "; ".join(problems))


@judge("composite_correct")
def composite_correct(ctx: Any) -> Any:
    comp = ctx.vars.get("_composite")
    if not comp:
        raise NotMeasured("GetCompositeSchedule was not answered")
    periods = ((comp.get("chargingSchedule") or {}).get("chargingSchedulePeriod")) or []
    profiles = ctx.vars.get("_profiles") or []
    cap = min([p["periods"][0]["limit"] for p in profiles if p["purpose"] == "ChargePointMaxProfile"] or [1e9])
    tx = [p for p in profiles if p["purpose"] == "TxProfile"]
    if not tx:
        raise NotMeasured("no TxProfile was sent")
    now = ctx.now()
    elapsed = now - tx[-1]["t"]
    remaining = [p for p in tx[-1]["periods"] if float(p["startPeriod"]) + 60 >= elapsed] or tx[-1]["periods"][-1:]
    want = []
    for p in remaining:
        lim = min(float(p["limit"]), cap)
        if not want or want[-1] != lim:
            want.append(lim)
    got = []
    for p in periods:
        lim = float(p["limit"])
        if not got or got[-1] != lim:
            got.append(lim)
    ok = got[: len(want)] == want or got[-len(want):] == want
    return J(ok, got, f"limits {want}")


@judge("cleared_restores_default")
def cleared_restores_default(ctx: Any) -> Any:
    from evac.steps.signals import sample
    ctx.sleep(float(ctx.limit("pwm_update_max_s")) + 1)
    d = sample(ctx, "duty")
    i_max = float(ctx.run.flags.get("i_max_a", 32))
    want = i_max / 0.6
    tol = float(ctx.limit("cp_duty_tol_abs_pct"))
    if d is None:
        raise NotMeasured("the duty could not be read")
    return J(abs(d - want) <= tol, d, f"{want:.2f} ± {tol:g} % (no profile)")


@judge("queued_messages_in_order")
def queued_messages_in_order(ctx: Any) -> Any:
    seq = ctx.vars.get("_online_seq")
    if seq is None:
        raise NotMeasured("the CSMS never came back online")
    msgs = [m for m in server(ctx).calls(None, since=seq) if m["action"] in ("MeterValues", "StopTransaction", "StartTransaction")]
    if not msgs:
        raise NotMeasured("nothing was sent after the CSMS came back")
    stamps = []
    for m in msgs:
        p = m.get("payload") or {}
        ts = p.get("timestamp") or ((p.get("meterValue") or [{}])[0].get("timestamp"))
        stamps.append(str(ts))
    in_order = stamps == sorted(stamps)
    return J(in_order, [m["action"] for m in msgs][:10], "queued messages in time order")


@judge("stop_received")
def stop_received(ctx: Any) -> Any:
    seq = ctx.vars.get("_online_seq") or ctx.meta.get("csms_mark", 0)
    got = server(ctx).calls("StopTransaction", since=seq)
    return J(bool(got), len(got), "StopTransaction received")


@judge("all_reconnected")
def all_reconnected(ctx: Any) -> Any:
    r = ctx.vars.get("_reconnects")
    if not r:
        raise NotMeasured("no reconnection was waited for")
    return J(all(r), f"{sum(r)}/{len(r)}", "reconnected every time")


@judge("backoff_non_decreasing")
def backoff_non_decreasing(ctx: Any, times: Arg) -> Any:
    t = val(ctx, times)
    vals = [v for _, v in sorted(t.items())] if isinstance(t, dict) else as_list(t)
    vals = [float(v) for v in vals if v is not None]
    if len(vals) < 2:
        raise NotMeasured("fewer than two reconnections")
    slack = float(ctx.param("backoff_slack_s", 1.0))
    ok = all(b >= a - slack for a, b in zip(vals, vals[1:]))
    return J(ok, [round(v, 2) for v in vals], "each reconnect delay >= the previous")


@judge("file_received")
def file_received(ctx: Any) -> Any:
    srv = server(ctx)
    t0 = ctx.started
    got = [u for u in srv.uploads if u["t"] >= t0]
    return J(bool(got), f"{len(got)} file(s), {sum(u['bytes'] for u in got)} bytes", "diagnostics uploaded")


@judge("callerror_for_each")
def callerror_for_each(ctx: Any) -> Any:
    rows = ctx.vars.get("_raw")
    if not rows:
        raise NotMeasured("no malformed frame was sent")
    bad = [r["frame"] for r in rows if r["reply_type"] != CALLERROR]
    return J(not bad, f"{len(rows) - len(bad)}/{len(rows)} CallError", "a CallError for every malformed frame",
             "no CallError for: " + " | ".join(bad[:4]) if bad else "")
