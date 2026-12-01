"""Judges about the charger's state: alarms, CP/PWM state, charging, monitor results, module
presence, logs vs sessions, live values vs the reference, BLE fuzz rejection."""
from __future__ import annotations

from typing import Any

from ..core.errors import NotMeasured
from ..core.registry import judge, value
from ..expr import Arg, Symbol
from ..util import as_number, fmt
from .common import J, flatten, val


def _uart_alarms_in_test(ctx: Any) -> list[str]:
    if not ctx.has("uart"):
        return []
    p = ctx.drv("uart").parser
    rx = p.patterns.get("alarm")
    if rx is None:
        return []
    return [m.group(1) for m, _ in p.find_all(rx, ctx.meta.get("test_mark", 0))]


@judge("no_alarm")
def no_alarm(ctx: Any) -> Any:
    alarms = sorted(set(ctx.alarms) | set(_uart_alarms_in_test(ctx)))
    return J(not alarms, alarms or "none", "no alarm during the test")


@judge("uart_state_is")
def uart_state_is(ctx: Any, state: Arg) -> Any:
    want = state.text
    p = ctx.drv("uart").parser
    ctx.wait_until(lambda: p.uart_state == want, float(ctx.param("state_wait_s", 5)), 0.2)
    return J(p.uart_state == want, p.uart_state, f"UART CP state {want}")


@judge("pwm_off")
def pwm_off(ctx: Any) -> Any:
    w = ctx.world
    if w is not None:
        w.update()
        return J(not w.pwm_on, "on" if w.pwm_on else "off", "PWM off")
    p = ctx.drv("uart").parser
    letter, digit = p.state.get("gun_pwm_state"), p.state.get("gun_pwm_digit")
    off = letter == "A" or digit in (None, "1")
    return J(off, f"{letter}{digit or ''}", "PWM off (state x1)")


def _charging_now(ctx: Any) -> bool:
    t = ctx.run.session
    if t is None:
        from .session_steps import tracker
        t = tracker(ctx)
    return t.charging(ctx)


@judge("not_charging")
def not_charging(ctx: Any) -> Any:
    ctx.sleep(float(ctx.param("settle_s", 2)))
    c = _charging_now(ctx)
    return J(not c, "charging" if c else "not charging", "not charging")


@judge("not_charging_while")
def not_charging_while(ctx: Any, condition: Arg) -> Any:
    """No charging while the fault (rcd_disconnected, ntc_fault...) was present in this test."""
    w = ctx.world
    if w is not None:
        t0 = ctx.started
        relay_on = [t for t, k, v in w.history if t >= t0 and k == "relay" and v]
        faults = [t for t, k, v in w.history if t >= t0 and k in ("io", "power_on")]
        bad = [t for t in relay_on if faults and t >= min(faults)]
        return J(not bad, f"{len(bad)} relay closures during the fault", f"no charging while {condition.text}")
    started = ctx.vars.get("started")
    c = _charging_now(ctx)
    return J(not c and started is not True, "charging" if c or started else "not charging",
             f"no charging while {condition.text}")


@judge("always")
def always(ctx: Any, expr: Arg) -> Any:
    """Monitor judge (CP-13): the condition held at every sample the monitor took."""
    samples = ctx.run.__dict__.get("monitor_samples") or []
    if not samples:
        raise NotMeasured("the monitor took no samples (no CP/CHG test ran with it)")
    bad = [s for s in samples if not s["ok"]]
    ctx.tables["monitor"] = samples[-500:]
    return J(not bad, f"{len(samples) - len(bad)}/{len(samples)} samples agree", f"always {expr.src}",
             "; ".join(f"{s['test']} t={s['t']:.0f}s uart={s['uart']} ev={s['ev']}" for s in bad[:5]))


@judge("present_if_required")
def present_if_required(ctx: Any, variant: Arg | None = None) -> Any:
    flags = ctx.run.flags
    need = {"wlmac": flags.get("wifi") or flags.get("ble"), "bleaddr": flags.get("ble"), "modem": flags.get("lte"),
            "phy": flags.get("ethernet"), "rfid": flags.get("rfid"), "em": True}
    missing, seen = [], {}
    for k, required in need.items():
        v = ctx.vars.get(k)
        present = bool(v) and v is not False
        seen[k] = present
        if required and not present:
            missing.append(k)
    return J(not missing, seen, "every module the variant has is detected", f"missing: {', '.join(missing)}" if missing else "")


@judge("matches_session")
def matches_session(ctx: Any, log_arg: Arg, session_arg: Arg) -> Any:
    entry = val(ctx, log_arg)
    if not isinstance(entry, dict):
        raise NotMeasured(f"the session log entry could not be decoded: {fmt(entry)}")
    from .session_steps import tracker
    last = tracker(ctx).last_dict(ctx)
    if not last:
        raise NotMeasured("no session finished in this run")
    tol = float(ctx.limit("energy_agree_kwh"))
    ref = last.get("e_ble") if last.get("e_ble") is not None else last.get("energy_ref_kwh")
    e_log = entry.get("energy_kwh")
    problems = []
    if not entry.get("closed", False):
        problems.append("log entry not closed")
    if ref is None or e_log is None:
        problems.append("energy missing")
    elif abs(float(e_log) - float(ref)) > tol:
        problems.append(f"energy {e_log} vs {ref} kWh")
    return J(not problems, {"log_kwh": e_log, "session_kwh": ref, "reason": entry.get("reason")},
             f"closed, energy within {tol:g} kWh", "; ".join(problems))


@judge("track_tol")
def track_tol(ctx: Any, a: Arg, b: Arg, pct: Arg) -> Any:
    xs, rs = val(ctx, a), val(ctx, b)
    tl = float(as_number(val(ctx, pct)))
    if not isinstance(xs, list) or not isinstance(rs, list) or not xs:
        raise NotMeasured("no live samples")
    errs = []
    for x, r in zip(xs, rs):
        for xv, rv in zip(flatten(x), flatten(r)):
            if abs(rv) > 1.0:                       # skip near-zero reference readings
                errs.append((xv - rv) / rv * 100.0)
    if not errs:
        raise NotMeasured("the reference never read more than 1 A")
    worst = max(errs, key=abs)
    return J(abs(worst) <= tl, round(worst, 3), f"± {tl:g} %", f"{len(errs)} paired readings")


@judge("eq_state")
def eq_state(ctx: Any, a: Arg, b: Arg) -> Any:
    xs, ys = val(ctx, a), val(ctx, b)
    xs = xs if isinstance(xs, list) else [xs]
    ys = ys if isinstance(ys, list) else [ys]
    pairs = [(str(x)[:1], str(y)[:1]) for x, y in zip(xs, ys) if x is not None and y is not None]
    if not pairs:
        raise NotMeasured("no state samples")
    bad = [p for p in pairs if p[0] != p[1]]
    return J(not bad, f"{len(pairs) - len(bad)}/{len(pairs)} equal", "BLE state = UART state",
             fmt(bad[:5]) if bad else "")


@judge("all_rejected")
def all_rejected(ctx: Any) -> Any:
    rows = ctx.vars.get("_fuzz")
    if rows is None:
        raise NotMeasured("no fuzz data was sent")
    bad = [r["data"] for r in rows if not r.get("rejected") and r.get("value_changed")]
    accepted = [r["data"] for r in rows if not r.get("rejected")]
    return J(not bad, f"{len(rows) - len(accepted)}/{len(rows)} rejected", "every invalid value rejected or ignored",
             (f"changed the value: {', '.join(bad)}" if bad else "") + (f"; accepted but unchanged: {len(accepted)}" if accepted and not bad else ""))


@value("observed_behaviour", bare=True)
def observed_behaviour(ctx: Any) -> str:
    """CP-04: what the charger does in state D: 'charging' or 'stopped'."""
    i = ctx.vars.get("i_out")
    vals = flatten(i) if i is not None else []
    if not vals:
        raise NotMeasured("i_out was never measured")
    return "charging" if max(vals) > float(ctx.param("charging_threshold_a", 1.0)) else "stopped"


@value("charger_behaviour", bare=True)
def charger_behaviour(ctx: Any) -> str:
    """PWR-07: after the power returns, does charging resume by itself ('resumed') or not ('stopped')?"""
    from .session_steps import tracker
    t = tracker(ctx)
    ok = ctx.wait_until(lambda: t.charging(ctx), float(ctx.param("charging_wait_s", 30)), 0.5)
    return "resumed" if ok else "stopped"


@value("expected_reason", lazy=True, bare=True)
def expected_reason(ctx: Any, *args: Any, bind: dict[str, Any] | None = None) -> str:
    """The StopTransaction / session-log reason expected for a stop method (cfg.stop_reasons)."""
    table = ctx.run.cfg.get("stop_reasons") or {"ble": "Local", "rfid": "Local", "remote": "Remote",
                                                  "unplug": "EVDisconnected"}
    method = (bind or {}).get("m") or ctx.bind.get("m") or ctx.vars.get("_stop_method") or \
        ("ble" if ctx.run.flags.get("ble") else "unplug")
    if str(method) not in table:
        raise NotMeasured(f"no expected stop reason for method '{method}' (cfg.stop_reasons)")
    return str(table[str(method)])


@value("ref_energy_wh", bare=True)
def ref_energy_wh(ctx: Any) -> float:
    from .session_steps import tracker
    last = tracker(ctx).last_dict(ctx)
    if not last or last.get("energy_ref_kwh") is None:
        raise NotMeasured("the reference meter didn't measure the last session")
    return float(last["energy_ref_kwh"]) * 1000.0
