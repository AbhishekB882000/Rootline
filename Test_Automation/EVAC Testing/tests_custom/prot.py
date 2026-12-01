"""Protection tests (PROT): trip timing, no-trip holds, behaviour observation, temperature derating."""
from __future__ import annotations

from typing import Any

from evac.core.errors import NotMeasured, StepFailed
from evac.core.registry import judge, step
from evac.expr import Arg
from evac.steps.common import J, num, val
from evac.steps.session_steps import ensure_session, tracker
from evac.steps.signals import sample
from evac.util import as_number, fmt


def _origin(ctx: Any) -> float:
    """When the fault was applied: the latest leakage injection or load setpoint in this test."""
    times = [ctx.vars.get(k) for k in ("_leak_t", "_setpoint_t", "_load_t")]
    times = [t for t in times if isinstance(t, (int, float))]
    return max(times) if times else ctx.now()


@step("measure_trip")
def measure_trip(ctx: Any, var: Arg, max_s: Arg) -> None:
    """measure_trip(var, s): seconds from the fault (leakage / over-current) to the output switching
    off; inf if it didn't trip within s. Sim: exact relay time. Bench: current polled (~0.2 s)."""
    window = float(as_number(max_s.value(ctx)))
    t0 = _origin(ctx)
    w = ctx.world
    if w is not None:
        ok = ctx.wait_until(lambda: (w.update() or True) and w.first("relay", t0, lambda v: v is False) is not None,
                            max(0.0, t0 + window - ctx.now()) + 0.5, 0.2)
        hit = w.first("relay", t0, lambda v: v is False)
        ctx.set(var, round(hit[0] - t0, 4) if ok and hit else float("inf"))
        if not ok:
            ctx.note(f"no trip within {window:g} s")
        return
    thr = float(ctx.param("trip_threshold_a", 0.5))
    end = t0 + window
    while ctx.now() < end:
        ctx.check()
        i = sample(ctx, "i_measured")
        if i is not None and i < thr:
            ctx.set(var, round(ctx.now() - t0, 3))
            return
        ctx.sleep(float(ctx.param("trip_poll_s", 0.2)))
    ctx.note(f"no trip within {window:g} s")
    ctx.set(var, float("inf"))


@step("hold_no_trip")
def hold_no_trip(ctx: Any, var: Arg, seconds: Arg) -> None:
    """hold_no_trip(var, s): var = charging continued for the whole time."""
    s = float(as_number(seconds.value(ctx)))
    t = tracker(ctx)
    if not t.charging(ctx):
        ctx.wait_until(lambda: t.charging(ctx), 10.0, 0.5)
    t0 = ctx.now()
    w = ctx.world
    ok = True
    while ctx.now() - t0 < s:
        ctx.check()
        if not t.charging(ctx):
            ok = False
            break
        ctx.sleep(min(1.0, s - (ctx.now() - t0)))
    if w is not None and ok:
        ok = w.first("relay", t0, lambda v: v is False) is None
    ctx.set(var, ok)


@step("observe")
def observe(ctx: Any, var: Arg, seconds: Arg, start: Arg | None = None) -> None:
    """observe(var, s[, start=false]): watch the charger for s seconds and classify: 'continued'
    (charged throughout, no fault), 'resumed' (charging again at the end) or 'stopped' (not
    charging at the end). A charge attempt is made first if no session is active, unless
    start=false (to see whether the charger restarts by itself, e.g. after EPO or a phase loss)."""
    s = float(as_number(seconds.value(ctx)))
    t = tracker(ctx)
    if start is None or bool(start.value(ctx)):
        ensure_session(ctx, wait=False)
    samples: list[bool] = []
    t0 = ctx.now()
    while True:
        ctx.check()
        samples.append(bool(t.charging(ctx)))
        if ctx.now() - t0 >= s:
            break
        ctx.sleep(min(1.0, s - (ctx.now() - t0)))
    from evac.steps.state_judges import _uart_alarms_in_test
    fault = bool(ctx.alarms) or bool(_uart_alarms_in_test(ctx)) or \
        any(ctx.run.latest(d) and ctx.run.latest(d).alarms for d in ctx.test.depends_on)
    if not samples[-1]:
        result = "stopped"
    elif all(samples) and not fault:
        result = "continued"
    else:
        result = "resumed"
    ctx.tables[var.ident or "observe"] = [{"key": i, "measured": c} for i, c in enumerate(samples)]
    ctx.set(var, result)


@step("manual_or_auto")
def manual_or_auto(ctx: Any, var: Arg) -> None:
    """manual_or_auto(var): the voltage the AC source ramp stopped at, or typed by the engineer."""
    v = ctx.vars.pop("_acsrc_v", None)
    if v is None:
        v = ctx.drv("manual").enter(var.ident or "v", "V", f"Enter {var.ident} read on the AC source")
    ctx.set(var, float(v))


# ----------------------------------------------------------------------------- temperature (D-01..D-05)
# Two schemes (validation.md): 'track' = LC/NAND single-phase, a predicted track temperature sets an
# allowed current; 'ntc' = LC/NAND three-phase and HC, one step to 16 A after the NTC has been at the
# threshold for 1 min. Both stop charging later and stay stopped until a restart (TEMPERATURE_HIGH).

def track_allowed(ntc: float, t_limit: float, rated: float, a: float = 8.8, k: float = 0.0442,
                  c: float = -0.1525) -> float:
    """The firmware's allowed current: floor(sqrt((T_limit - NTC - A - C*(clamp(NTC,55,69) - 60)) / K))."""
    import math
    n_c = min(max(ntc, 55.0), 69.0)
    arg = (t_limit - ntc - a - c * (n_c - 60.0)) / k
    return min(float(rated), float(math.floor(math.sqrt(arg)))) if arg > 0 else 0.0


@step("temp.track")
def temp_track(ctx: Any, until: Arg, after: Arg | None = None, timeout: Arg | None = None) -> None:
    """temp.track(until=derated | stopped, after=s, timeout=s): sample ntc, I_allowed and the measured
    current every track_interval_s until the charger derates (or stops charging), then s seconds more."""
    cond = until.text
    extra = float(as_number(after.value(ctx))) if after is not None else 0.0
    limit_s = float(as_number(timeout.value(ctx))) if timeout is not None else 1800.0
    interval = float(ctx.param("track_interval_s", 5.0))
    thr = float(ctx.param("charging_threshold_a", 1.0))
    t0 = ctx.now()
    base: float | None = None
    hit_t: float | None = None
    for n in ("ntc", "I_allowed", "i_measured"):
        ctx.vars[n] = []
    while True:
        ctx.check()
        row = {"ntc": sample(ctx, "ntc"), "I_allowed": sample(ctx, "I_allowed"), "i_measured": sample(ctx, "i_measured")}
        signals_append(ctx, ctx.now() - t0, row)
        for k, v in row.items():
            ctx.vars[k].append(v)
        ia = row["I_allowed"]
        if base is None and ia is not None:
            base = float(ia)
        if hit_t is None:
            if cond == "derated" and ia is not None and base is not None and float(ia) < base - 0.5:
                hit_t = ctx.now()
            elif cond == "stopped" and ctx.now() - t0 > 2 and (row["i_measured"] or 0.0) <= thr:
                hit_t = ctx.now()
        if hit_t is not None and ctx.now() - hit_t >= extra:
            return
        if ctx.now() - t0 >= limit_s:
            raise StepFailed(f"'{cond}' not reached within {limit_s:g} s")
        ctx.sleep(interval)


def signals_append(ctx: Any, t: float, row: dict[str, Any]) -> None:
    from evac.steps.signals import append
    append(ctx, t, row)


@judge("derate_ok")
def derate_ok(ctx: Any, scheme: Arg) -> Any:
    """The derating matches the firmware's scheme (cfg.temp_scheme = 'ntc' or 'track')."""
    sch = str(val(ctx, scheme)).lower()
    temps = _series(ctx, "ntc")
    amps = _series(ctx, "I_allowed")
    times = list(ctx.series.get("time_s") or range(len(amps)))
    base = next((float(a) for a in amps if a is not None), None)
    if base is None:
        raise NotMeasured("no I_allowed values")
    drop = next((i for i, a in enumerate(amps) if a is not None and float(a) < base - 0.5), None)
    if drop is None:
        return J(False, "no derating seen", f"scheme {sch}", f"I_allowed stayed at {base:g} A")
    if sch == "ntc":
        thr = float(ctx.limit("temp_derate_c"))
        hold = float(ctx.limit("temp_derate_hold_s"))
        tol = float(ctx.limit("temp_hold_tol_s"))
        cap = float(ctx.cfg("expected_min_current_hot", 16))
        reach = next((i for i, n in enumerate(temps) if n is not None and float(n) >= thr), None)
        if reach is None or reach > drop:
            return J(False, f"derated at {temps[drop]} °C", f"only after NTC >= {fmt(thr)} °C for {fmt(hold)} s")
        held = float(times[drop]) - float(times[reach])
        ok = abs(held - hold) <= tol and abs(float(amps[drop]) - cap) <= 0.5
        return J(ok, {"held_s": round(held, 1), "derated_to_a": amps[drop]},
                 f"NTC >= {fmt(thr)} °C held {fmt(hold)} ± {fmt(tol)} s, then {fmt(cap)} A")
    if sch == "track":
        model = ctx.cfg("track_model", {}) or {}
        t_limit = float(ctx.cfg("track_t_limit_c"))
        rated = float(ctx.run.flags.get("i_max_a", 32))
        bad, checked = [], 0
        for i in range(drop, len(amps)):
            if amps[i] is None or temps[i] is None or (i > drop and amps[i] == amps[i - 1]):
                continue                                   # only the decisions (the value changed)
            want = track_allowed(float(temps[i]), t_limit, rated, float(model.get("A", 8.8)),
                                 float(model.get("K", 0.0442)), float(model.get("C", -0.1525)))
            checked += 1
            if abs(float(amps[i]) - want) > 1.0:
                bad.append(f"ntc {temps[i]} °C: {amps[i]} A vs model {want:g} A")
        return J(not bad and checked > 0, f"{checked - len(bad)}/{checked} decisions match",
                 f"track model (T_limit {fmt(t_limit)} °C) ± 1 A", "; ".join(bad[:4]))
    raise NotMeasured(f"cfg.temp_scheme must be 'ntc' or 'track', not '{sch}'")


# ----------------------------------------------------------------------------- temperature judges
def _series(ctx: Any, name: str) -> list[Any]:
    s = ctx.series.get(name) or ctx.vars.get(name)
    if not s:
        raise NotMeasured(f"no {name} samples were recorded")
    return list(s)


def _current_series(ctx: Any) -> list[float | None]:
    """Per row: the current on the TRACK_TEMP line itself (I_RPH), else the measured current."""
    line = ctx.series.get("I_RPH") or []
    meas = ctx.series.get("i_measured") or []
    n = max(len(line), len(meas))
    out: list[float | None] = []
    for i in range(n):
        a = line[i] if i < len(line) else None
        b = meas[i] if i < len(meas) else None
        out.append(a if a is not None else b)
    if not any(v is not None for v in out):
        raise NotMeasured("no current samples were recorded")
    return out


@judge("derate_starts_at")
def derate_starts_at(ctx: Any, ntc: Arg, allowed: Arg, start_c: Arg, tol: Arg) -> Any:
    temps = _series(ctx, ntc.ident or "ntc")
    amps = _series(ctx, allowed.ident or "I_allowed")
    d, tl = num(ctx, start_c), num(ctx, tol)
    base = next((a for a in amps if a is not None), None)
    if base is None:
        raise NotMeasured("no I_allowed values")
    for i, a in enumerate(amps):
        if a is not None and a < base - 0.5 and temps[i] is not None:
            prev = temps[i - 1] if i > 0 and temps[i - 1] is not None else temps[i]
            at = (float(prev) + float(temps[i])) / 2.0
            return J(abs(at - d) <= tl, round(at, 2), f"{fmt(d)} ± {fmt(tl)} °C", f"I_allowed {base:g} -> {a:g} A")
    return J(False, "no derating seen", f"{fmt(d)} ± {fmt(tl)} °C", f"I_allowed stayed at {base:g} A")


def _stop_index(cur: list[float | None], thr: float) -> int | None:
    was_on = False
    for i, c in enumerate(cur):
        if c is None:
            continue
        if c > thr:
            was_on = True
        elif was_on:
            return i
    return None


@judge("stop_at")
def stop_at(ctx: Any, ntc: Arg, max_c: Arg, tol: Arg) -> Any:
    temps = _series(ctx, ntc.ident or "ntc")
    cur = _current_series(ctx)
    m, tl = num(ctx, max_c), num(ctx, tol)
    i = _stop_index(cur, float(ctx.param("charging_threshold_a", 1.0)))
    if i is None:
        return J(False, "charging never stopped", f"{fmt(m)} ± {fmt(tl)} °C")
    prev = temps[i - 1] if i > 0 and temps[i - 1] is not None else temps[i]
    at = (float(prev) + float(temps[i])) / 2.0
    return J(abs(at - m) <= tl, round(at, 2), f"{fmt(m)} ± {fmt(tl)} °C")


@judge("resume_below")
def resume_below(ctx: Any, ntc: Arg, below_c: Arg) -> Any:
    temps = _series(ctx, ntc.ident or "ntc")
    cur = _current_series(ctx)
    b = num(ctx, below_c)
    tl = float(ctx.limit("ntc_tol_c"))
    thr = float(ctx.param("charging_threshold_a", 1.0))
    i = _stop_index(cur, thr)
    if i is None:
        return J(False, "charging never stopped", f"resume at <= {fmt(b)} °C")
    for k in range(i, len(cur)):
        if cur[k] is not None and cur[k] > thr and temps[k] is not None:
            at = float(temps[k])
            return J(at <= b + tl, round(at, 2), f"<= {fmt(b)} °C (+{fmt(tl)})")
    return J(False, "charging did not resume", f"resume at <= {fmt(b)} °C")
