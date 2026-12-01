"""Charging tests (CHG) and helpers shared with OCPP / NET / HMI: response timing, start/stop
checks, DLB house load, LED/buzzer state driving, smart-charging duty tracking."""
from __future__ import annotations

from typing import Any

from evac.core.errors import MissingConfig, NotMeasured, StepFailed
from evac.core.registry import judge, step
from evac.expr import Arg, Symbol
from evac.steps.common import J, flatten
from evac.steps.session_steps import authorize, start_session, stop_session, tracker
from evac.steps.signals import sample
from evac.steps.values import Condition
from evac.util import as_number, fmt

UART_CONDITIONS = {"wifi_connected": "_wifi_set_t", "eth_ip": "_eth_set_t", "lte_registered": None}


def _t0(ctx: Any, key: str | None) -> float:
    cands = [ctx.vars.get("_prompt_end_t")]
    if key:
        cands.append(ctx.vars.get(key))
    cands = [c for c in cands if isinstance(c, (int, float))]
    return max(cands) if cands else ctx.started


@step("time_to")
def time_to(ctx: Any, var: Arg, condition: Arg) -> None:
    """time_to(var, duty_eq(i) | current_le(i) | wifi_connected | eth_ip | lte_registered): seconds
    from the last command (setpoint, Wi-Fi/Ethernet setting, prompt) until it is true."""
    cond = condition.value(ctx)
    limit_s = float(ctx.param("time_to_max_s", 300))
    w = ctx.world
    if isinstance(cond, Condition):
        t0 = ctx.vars.get("_setpoint_t", ctx.started)
        tol_d = float(ctx.limit("cp_duty_tol_abs_pct"))
        if cond.kind == "duty_eq":
            want = cond.value / 0.6
            if w is not None:
                w.update()
                prior = w.last("duty", -1e18)
                if prior is not None and prior[0] <= t0 and abs(prior[1] - want) <= tol_d:
                    hit = (t0, prior[1])           # already at the new setpoint
                else:
                    ctx.wait_until(lambda: w.first("duty", t0, lambda v: abs(v - want) <= tol_d) is not None, limit_s, 0.2)
                    hit = w.first("duty", t0, lambda v: abs(v - want) <= tol_d)
            else:
                ok = ctx.wait_until(lambda: abs((sample(ctx, "duty") or 0) - want) <= tol_d, limit_s, 0.1)
                hit = (ctx.now(), None) if ok else None
        else:
            want = cond.value
            tol_a = max(0.2, want * float(ctx.limit("mtr_i_tol_pct")) / 100.0)
            if w is not None:
                w.update()
                prior = w.last("current", -1e18)
                if prior is not None and prior[0] <= t0 and prior[1] <= want + tol_a and w.charging():
                    hit = (t0, prior[1])
                else:
                    ctx.wait_until(lambda: w.first("current", t0, lambda v: v <= want + tol_a) is not None, limit_s, 0.2)
                    hit = w.first("current", t0, lambda v: v <= want + tol_a)
            else:
                ok = ctx.wait_until(lambda: (sample(ctx, "i_measured") or 1e9) <= want + tol_a, limit_s, 0.2)
                hit = (ctx.now(), None) if ok else None
        if hit is None:
            ctx.set(var, float("inf"))
            ctx.note(f"{cond} not reached within {limit_s:g} s")
            return
        ctx.set(var, round(max(0.0, hit[0] - t0), 4))
        return
    name = str(cond)
    if name not in UART_CONDITIONS:
        raise MissingConfig(f"time_to: unknown condition '{name}'")
    p = ctx.drv("uart").parser
    rx = p.patterns.get(name)
    if rx is None:
        raise MissingConfig(f"no '{name}' pattern in config/uart_patterns.json")
    t0 = _t0(ctx, UART_CONDITIONS[name])
    since = ctx.uart_mark if ctx.uart_mark is not None else p.last_boot()
    if UART_CONDITIONS[name] is None and ctx.vars.get("_prompt_end_t") is None:
        # measured from the boot (e.g. LTE registration): the boot banner's time
        boot_line = next((ln for ln in list(p.lines) if ln.idx >= since), None)
        if boot_line is not None:
            t0 = boot_line.t
    hit = None
    end = ctx.now() + limit_s
    while ctx.now() < end:
        hits = [h for h in p.find_all(rx, since) if h[1].t >= t0 - 1e-6]
        if hits:
            hit = hits[0]
            break
        ctx.sleep(0.5)
    if hit is None:
        ctx.set(var, float("inf"))
        ctx.note(f"{name} not seen within {limit_s:g} s")
        return
    ctx.set(var, round(hit[1].t - t0, 3))


@step("check_charging")
def check_charging(ctx: Any, var: Arg) -> None:
    """check_charging(var): connect the EV if needed and record whether charging starts."""
    t = tracker(ctx)
    ev = ctx.drv("ev")
    if str(getattr(ev, "state", "A")) not in ("C",):
        if str(getattr(ev, "state", "A")) != "B":
            ev.set_state("B")
            ctx.sleep(1.0)
        ev.set_state("C")
        ctx.run.last_ev_change = ctx.now()
    if ctx.has("load"):
        ctx.drv("load").set_current(float(ctx.cfg("default_current_a")), follow=True)
    ok = ctx.wait_until(lambda: t.charging(ctx), float(ctx.param("charging_wait_s", 30)), 0.5)
    if ok and not t.active:
        t.begin(ctx, float(ctx.cfg("default_current_a")), ctx.vars.get("_auth_method", ""))
    if not ok:
        ctx.vars["_iter_ok"] = False
    ctx.set(var, bool(ok))


@step("check_stopped")
def check_stopped(ctx: Any, var: Arg) -> None:
    t = tracker(ctx)
    ok = ctx.wait_until(lambda: not t.charging(ctx), float(ctx.param("charging_wait_s", 30)), 0.5)
    if ok and t.active:
        t.end(ctx, "remote")
    ctx.set(var, bool(ok))


@step("capture_stop_reason")
def capture_stop_reason(ctx: Any, var: Arg) -> None:
    """capture_stop_reason(var): the reason of the session that just ended (UART / OCPP)."""
    last = tracker(ctx).last_dict(ctx)
    if not last or not last.get("reason"):
        raise NotMeasured("no stop reason was reported")
    ctx.set(var, last["reason"])


@step("set_house_load")
def set_house_load(ctx: Any, amps: Arg) -> None:
    """set_house_load(A): the non-charger load the DLB grid meter sees."""
    a = float(as_number(amps.value(ctx)))
    ctx.drv("io").house_load(a)
    ctx.vars["_house_a"] = a


STATE_DRIVE = {"idle": "A", "available": "A", "connected": "B", "preparing": "B", "charging": "C", "fault": "E",
               "error": "E", "finishing": "B"}


@step("drive_state")
def drive_state(ctx: Any, state: Arg) -> None:
    """drive_state(s): put the charger in a state for the LED check (cfg.led_states names)."""
    s = str(state.value(ctx)).lower()
    ev = ctx.drv("ev")
    t = tracker(ctx)
    if s == "charging":
        if not t.charging(ctx):
            start_session(ctx, None, require=False)
        return
    if s == "finishing" and t.charging(ctx):
        stop_session(ctx, None)
        return
    if t.charging(ctx) and s != "charging":
        stop_session(ctx, None)
    target = STATE_DRIVE.get(s)
    if target is None:
        ctx.ask("prompt", f"Put the charger in the '{s}' state, then press Done.")
        return
    ev.set_state(target)
    if s == "preparing":
        authorize(ctx, None)
    ctx.sleep(float(ctx.param("led_settle_s", 3)))


@step("trigger")
def trigger(ctx: Any, event: Arg) -> None:
    """trigger(card_tap | fault | start | stop): make the charger beep for the buzzer check."""
    e = str(event.value(ctx))
    w = ctx.world
    if e == "card_tap":
        if w is not None:
            w.rfid_tap(str(ctx.cfg("rfid_valid_uid", "")))
        else:
            ctx.ask("prompt", "Tap an RFID card on the reader, then press Done.")
    elif e == "fault":
        ctx.drv("ev").set_state("E")
        ctx.sleep(3)
        ctx.drv("ev").set_state("A")
    elif e == "start":
        start_session(ctx, None, require=False)
    elif e == "stop":
        stop_session(ctx, None)
    else:
        ctx.ask("prompt", f"Trigger '{e}', then press Done.")
    ctx.sleep(1)


@step("track_duty")
def track_duty(ctx: Any, which: Arg) -> None:
    """track_duty(schedule): check the PWM duty at each period of the TxProfile schedule just sent."""
    profiles = ctx.vars.get("_profiles") or []
    tx = [p for p in profiles if p["purpose"] == "TxProfile"]
    if not tx:
        raise NotMeasured("no TxProfile was sent")
    cap = min([p["periods"][0]["limit"] for p in profiles if p["purpose"] == "ChargePointMaxProfile"] or [1e9])
    i_max = float(ctx.run.flags.get("i_max_a", 32))
    t_install = tx[-1]["t"]
    delay = float(ctx.limit("pwm_update_max_s"))
    tol = float(ctx.limit("cp_duty_tol_abs_pct"))
    rows = []
    for per in tx[-1]["periods"]:
        at = t_install + float(per["startPeriod"]) + delay
        while ctx.now() < at:
            ctx.sleep(min(5.0, at - ctx.now()))
        expected_a = min(float(per["limit"]), cap, i_max)
        d = sample(ctx, "duty")
        exp_d = expected_a / 0.6
        rows.append({"key": per["startPeriod"], "measured": d, "expected": round(exp_d, 3), "limit_a": expected_a,
                     "ok": d is not None and abs(d - exp_d) <= tol})
    ctx.tables["track_duty"] = rows
    ctx.vars["_track_duty"] = rows
