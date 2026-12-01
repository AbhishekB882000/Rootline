"""UART log steps (log output only): capture, collect, wait, time_between, wait_state,
capture_alarm, track, watch_reboot, find."""
from __future__ import annotations

import re
from typing import Any

from ..core.errors import NotMeasured, StepFailed
from ..core.registry import step
from ..expr import Arg, parse
from ..util import as_number, coerce
from . import signals


def _parser(ctx: Any) -> Any:
    return ctx.drv("uart").parser


def _pattern(ctx: Any, arg: Arg) -> re.Pattern[str]:
    """A regex argument, or the name of a pattern in config/uart_patterns.json (rfid_uid...)."""
    p = _parser(ctx)
    text = arg.string
    if text is None:
        name = arg.text
        if name in p.patterns:
            return p.patterns[name]
        text = name
    try:
        return re.compile(text)
    except re.error as exc:
        raise NotMeasured(f"bad pattern {text!r}: {exc}") from None


def _since(ctx: Any) -> int:
    p = _parser(ctx)
    if ctx.uart_mark is not None:
        return ctx.uart_mark
    return p.last_boot()


def _timeout(ctx: Any, explicit: Any = None) -> float:
    if explicit is not None:
        return float(as_number(explicit))
    return float(ctx.param("step_timeout_s", 60))


def _value(m: re.Match[str]) -> Any:
    return coerce(m.group(1)) if m.groups() and m.group(1) is not None else m.group(0)


@step("uart.capture")
def capture(ctx: Any, var: Arg, pattern: Arg, timeout: Arg | None = None) -> None:
    """uart.capture(var, 'regex'): group 1 of the latest match since the last boot (or since the
    last mains switch / prompt in this test), waiting for it if needed."""
    p = _parser(ctx)
    rx = _pattern(ctx, pattern)
    since = _since(ctx)
    hit = p.search(rx, since, last=True)
    if hit is None:
        if not p.boots and ctx.uart_mark is None and not p.lines:
            raise NotMeasured("no UART log received yet")
        hit = p.wait_for(rx, since, _timeout(ctx, timeout.value(ctx) if timeout else None), stop=ctx.cancel,
                         check=ctx.check)
    if hit is None:
        if not p.boots and ctx.uart_mark is None:
            raise NotMeasured(f"/{rx.pattern}/ not in the log, and no boot was captured since the port opened "
                              "(power-cycle the charger)")
        raise StepFailed(f"the UART log never showed /{rx.pattern}/")
    name, _ = var.target(ctx)
    ctx.meta["capture_re"][name] = rx
    ctx.set(var, _value(hit[0]))


@step("uart.mark")
def uart_mark(ctx: Any) -> None:
    """uart.mark: later uart.wait / capture only look at lines from here on."""
    ctx.uart_mark = _parser(ctx).mark


@step("uart.find")
def find(ctx: Any, var: Arg, pattern: Arg) -> None:
    """uart.find(var, 'text'): var = whether the text appeared since the last boot."""
    p = _parser(ctx)
    if not p.boots and not p.lines:
        raise NotMeasured("no UART log received yet")
    rx = _pattern(ctx, pattern)
    if not p.boots:
        ctx.note("no boot captured since the port opened: searched the whole log")
    ctx.set(var, p.search(rx, p.last_boot(), last=True) is not None)


@step("uart.collect")
def collect(ctx: Any, var: Arg, pattern: Arg, window: Arg) -> None:
    """uart.collect(var, 'regex', seconds): every matching line within the window after the boot
    (or from now, if no boot is in the log)."""
    p = _parser(ctx)
    rx = _pattern(ctx, pattern)
    w = float(as_number(window.value(ctx)))
    since = _since(ctx)
    lines = [ln for ln in list(p.lines) if ln.idx >= since]
    t0 = lines[0].t if lines and p.boots else ctx.now()
    if not p.boots:
        since = p.mark
    end = t0 + w
    while ctx.now() < end:
        ctx.sleep(min(1.0, end - ctx.now()))
    found = [m.group(0) for m, ln in p.find_all(rx, since) if ln.t <= end + 1e-6]
    ctx.set(var, found)


@step("uart.time_between")
def time_between(ctx: Any, var: Arg, start: Arg, pattern: Arg) -> None:
    """uart.time_between(var, first_byte, 'regex'): seconds from the first byte after the power
    switch to the line matching the regex."""
    p = _parser(ctx)
    rx = _pattern(ctx, pattern)
    since = ctx.uart_mark if ctx.uart_mark is not None else p.last_boot()
    hit = p.wait_for(rx, since, float(ctx.param("boot_wait_s", 60)), stop=ctx.cancel, check=ctx.check, last=False)
    if hit is None:
        raise StepFailed(f"/{rx.pattern}/ did not appear after power-on")
    first = next((ln for ln in list(p.lines) if ln.idx >= since), None)
    if first is None:
        raise NotMeasured("no UART bytes after power-on")
    ctx.set(var, round(hit[1].t - first.t, 3))


@step("uart.wait")
def uart_wait(ctx: Any, pattern: Arg, timeout: Arg | None = None) -> None:
    """uart.wait('regex', seconds): wait until a line matches (since the last mains switch / prompt,
    or since the last boot)."""
    p = _parser(ctx)
    rx = _pattern(ctx, pattern)
    since = ctx.uart_mark if ctx.uart_mark is not None else p.last_boot()
    t = _timeout(ctx, timeout.value(ctx) if timeout else None)
    if p.wait_for(rx, since, t, stop=ctx.cancel, check=ctx.check, last=False) is None:
        raise StepFailed(f"/{rx.pattern}/ did not appear within {t:g} s")


@step("uart.wait_state")
def wait_state(ctx: Any, var: Arg, state: Arg, timeout: Arg | None = None) -> None:
    """uart.wait_state(var, NAME, seconds): wait for 'Gun State -> NAME'; var = the last state seen."""
    p = _parser(ctx)
    want = str(state.value(ctx))
    t = _timeout(ctx, timeout.value(ctx) if timeout else None)
    ctx.wait_until(lambda: p.state.get("gun_state") == want, t, 0.2)
    ctx.set(var, p.state.get("gun_state"))


@step("uart.capture_alarm")
def capture_alarm(ctx: Any, var: Arg, timeout: Arg | None = None) -> None:
    """uart.capture_alarm(var): the next alarm the charger logs (or the alarm still active)."""
    p = _parser(ctx)
    rx = p.patterns.get("alarm")
    clear = p.patterns.get("alarm_clear")
    if rx is None:
        raise NotMeasured("no 'alarm' pattern in config/uart_patterns.json")
    since = max(ctx.meta.get("alarm_mark", ctx.meta.get("test_mark", 0)), ctx.meta.get("test_mark", 0))
    t = float(as_number(timeout.value(ctx))) if timeout else float(ctx.param("alarm_wait_s", 15))
    hit = p.wait_for(rx, since, t, stop=ctx.cancel, check=ctx.check, last=False)
    name = None
    if hit is not None:
        name = hit[0].group(1)
        ctx.meta["alarm_mark"] = hit[1].idx + 1
    else:
        # nothing new: an alarm raised earlier in this test and not cleared still counts
        active: dict[str, int] = {}
        for m, ln in p.find_all(rx, ctx.meta.get("test_mark", 0)):
            active[m.group(1)] = ln.idx
        if clear is not None:
            for m, ln in p.find_all(clear, ctx.meta.get("test_mark", 0)):
                if active.get(m.group(1), -1) < ln.idx:
                    active.pop(m.group(1), None)
        if active:
            name = max(active, key=active.get)
            ctx.note(f"no new alarm line: '{name}' is still active")
    if name is None:
        raise StepFailed(f"no alarm within {t:g} s")
    ctx.alarms.append(name)
    ctx.run.alarms_run.append(name)
    ctx.set(var, name)


@step("uart.track")
def track(ctx: Any, source: Arg, fields: Arg, until: Arg | None = None, timeout: Arg | None = None) -> None:
    """uart.track(TRACK_TEMP, [fields], until='expr' | 'resumed', timeout=s): record the fields of each
    TRACK_TEMP line (plus the measured current) until the condition holds."""
    p = _parser(ctx)
    names = [f.text for f in fields.items()]
    cond = until.text if until is not None else ""
    limit_s = float(as_number(timeout.value(ctx))) if timeout is not None else float(ctx.param("step_timeout_s", 60))
    cond_expr = parse(cond) if cond and cond != "resumed" else None
    if cond == "resumed" and not ctx.run.session.charging(ctx):
        from .session_steps import ensure_session
        ensure_session(ctx)
    t0 = ctx.now()
    seen = len(p.track)
    stopped_at: float | None = None
    for n in names + ["i_measured"]:
        ctx.vars[n] = []
    interval = float(ctx.param("track_interval_s", 5.0))
    while True:
        ctx.check()
        new = p.track[seen:]
        seen = len(p.track)
        i_now = signals.sample(ctx, "i_measured")
        for t_line, values in new:
            row = {n: values.get(n) for n in names}
            row["i_measured"] = i_now
            if "I_RPH" in values:
                row["I_RPH"] = values["I_RPH"]       # the current at the line's own time
            signals.append(ctx, t_line - t0, row)
            for n in names + ["i_measured"]:
                ctx.vars[n].append(row[n])
        done = False
        if cond == "resumed":
            charging = (i_now or 0.0) > float(ctx.param("charging_threshold_a", 1.0))
            if not charging and stopped_at is None and ctx.now() - t0 > 1:
                stopped_at = ctx.now()
            if stopped_at is not None and charging:
                done = True
        elif cond_expr is not None and new:
            latest = {n: new[-1][1].get(n) for n in new[-1][1]}
            try:
                from ..expr import evaluate
                done = bool(evaluate(cond_expr.node, cond_expr, ctx, latest))
            except NotMeasured:
                done = False
        if done:
            tt = p.state.get("track_temp") or {}
            row = {n: tt.get(n) for n in names}
            row["i_measured"] = i_now                 # the moment the condition became true
            signals.append(ctx, ctx.now() - t0, row)
            for n in names + ["i_measured"]:
                ctx.vars[n].append(row[n])
            return
        if ctx.now() - t0 >= limit_s:
            raise StepFailed(f"'{cond}' not reached within {limit_s:g} s")
        ctx.sleep(interval)


@step("uart.watch_reboot")
def watch_reboot(ctx: Any, var: Arg, seconds: Arg) -> None:
    """uart.watch_reboot(var, s): var = whether the charger rebooted during this test (watching s more seconds)."""
    p = _parser(ctx)
    ctx.sleep(float(as_number(seconds.value(ctx))))
    start = ctx.meta.get("test_mark", 0)
    rebooted = any(b >= start for b in p.boots)
    ctx.set(var, rebooted)
