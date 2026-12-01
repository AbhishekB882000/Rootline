"""Control-flow and generic steps: wait, repeat, for_each, run, prompt, record, poll, same_as,
reuse, trigger_fault, config.restore."""
from __future__ import annotations

import logging
from typing import Any, Callable

from ..core.errors import (InstrumentUnavailable, LinkError, MissingConfig, NotMeasured, Rejected,
                           StepFailed)
from ..core.model import Verdict
from ..core.registry import step
from ..expr import Arg, Call, Symbol, TestRef
from ..util import as_number, fmt
from . import signals

log = logging.getLogger(__name__)

#: errors that fail one loop iteration but let the loop go on
ITERATION_ERRORS = (LinkError, Rejected, NotMeasured, StepFailed)


@step("wait")
def wait(ctx: Any, seconds: Arg) -> None:
    """wait(s): pause for s seconds (run clock)."""
    ctx.sleep(as_number(seconds.value(ctx)))


def _iteration(ctx: Any, calls: list[Call]) -> bool:
    """Run one loop body; a step error fails the iteration but the remaining steps still run,
    so a later record(ok) can record the failure."""
    ok = True
    ctx.vars["_iter_ok"] = True
    for call in calls:
        try:
            ctx.run_call(call)
        except ITERATION_ERRORS as exc:
            ok = False
            ctx.vars["_iter_ok"] = False
            ctx.note(f"{call.src}: {exc}")
    return ok and ctx.vars.get("_iter_ok", True)


@step("repeat", steps_args=(1,))
def repeat(ctx: Any, count: Arg, body: Arg) -> None:
    """repeat(n, [steps]): run the steps n times; i = iteration index. 'repeat' = per-iteration pass list."""
    n = int(as_number(count.value(ctx)))
    calls = body.steps()
    results: list[bool] = []
    ctx.vars["repeat"] = results
    for i in range(n):
        ctx.check()
        ctx.vars["_iter_subfail"] = False
        ctx.bind["i"] = i
        ctx.loop_stack.append("i")
        try:
            ok = _iteration(ctx, calls)
        finally:
            ctx.loop_stack.pop()
        sub_ok = not ctx.vars.get("_iter_subfail")
        ctx.vars["_iter_subfail"] = False
        results.append(bool(ok and sub_ok))
        ctx.run.publish("step", {"test": ctx.test.id, "repeat": f"{i + 1}/{n}", "ok": results[-1]})
    ctx.bind.pop("i", None)


@step("for_each", steps_args=(-1,))
def for_each(ctx: Any, var: Arg, items: Arg, *rest: Arg) -> None:
    """for_each(x, list, [filter], [steps]): run the steps for each x. Filter le_variant_imax skips
    values above the variant's maximum current."""
    name = var.ident or var.text
    values = items.value(ctx)
    values = list(values) if isinstance(values, (list, tuple)) else [values]
    body = rest[-1]
    filt = rest[0].text if len(rest) > 1 else ""
    if filt == "le_variant_imax":
        i_max = float(ctx.run.flags.get("i_max_a", 32))
        skipped = [v for v in values if as_number(v) > i_max]
        values = [v for v in values if as_number(v) <= i_max]
        if skipped:
            ctx.note(f"skipped {fmt(skipped)}: above the variant's {i_max:g} A")
    elif filt:
        raise MissingConfig(f"unknown for_each filter '{filt}'")
    calls = body.steps()
    ctx.vars.setdefault("_for_each", {})[name] = values
    for v in values:
        ctx.check()
        ctx.bind[name] = str(v) if isinstance(v, Symbol) else v
        ctx.loop_stack.append(name)
        try:
            _iteration(ctx, calls)
        finally:
            ctx.loop_stack.pop()
    ctx.bind.pop(name, None)


@step("run")
def run_test(ctx: Any, ref: Arg) -> None:
    """run(TEST-ID): run another test's pre + steps + judges here (its variables join this test's)."""
    tr = ref.value(ctx)
    tid = tr.id if isinstance(tr, TestRef) else str(tr)
    from ..core.runner import run_subtest
    verdict = run_subtest(ctx, tid, judge=True)
    if verdict != Verdict.PASS:
        ctx.vars["_iter_subfail"] = True
        ctx.vars["_iter_ok"] = False


@step("same_as")
def same_as(ctx: Any, ref: Arg, **params: Arg) -> None:
    """same_as(TEST-ID, k=v): run another test's steps (not its judges) with parameters (phases=3)."""
    tr = ref.value(ctx)
    tid = tr.id if isinstance(tr, TestRef) else str(tr)
    for k, a in params.items():
        ctx.params[k] = a.value(ctx)
    if "phases" in ctx.params and ctx.has("load"):
        ctx.drv("load").set_phases(int(ctx.params["phases"]))
    from ..core.runner import run_subtest
    run_subtest(ctx, tid, judge=False)


@step("trigger_fault")
def trigger_fault(ctx: Any, ref: Arg) -> None:
    """trigger_fault(TEST-ID): inject the fault another test creates (its steps, without judging)."""
    tr = ref.value(ctx)
    tid = tr.id if isinstance(tr, TestRef) else str(tr)
    from ..core.runner import run_subtest
    run_subtest(ctx, tid, judge=False)
    ctx.sleep(5)


@step("prompt")
def prompt(ctx: Any, text: Arg) -> None:
    """prompt('text'): ask the engineer to do something (Done / Skip / Abort). UART searches after a
    prompt look only at lines logged from the prompt on."""
    if ctx.has("uart"):
        ctx.uart_mark = ctx.drv("uart").parser.mark
    ctx.ask("prompt", text.text)
    ctx.vars["_prompt_end_t"] = ctx.now()


@step("record")
def record(ctx: Any, a: Arg, b: Arg | None = None) -> None:
    """record(target): store whether the loop iteration has succeeded so far.
    record(seconds, [signals]): sample signals for the duration (series for judges and plots)."""
    if b is None:
        ok = bool(ctx.vars.get("_iter_ok", True))
        name, key = a.target(ctx)
        if key is None and ctx.loop_stack:
            key = ctx.bind.get(ctx.loop_stack[-1])
        if key is None:
            lst = ctx.vars.get(name)
            if not isinstance(lst, list):
                lst = []
                ctx.vars[name] = lst
            lst.append(ok)
        else:
            d = ctx.vars.get(name)
            if not isinstance(d, dict):
                d = {}
                ctx.vars[name] = d
            d[key] = ok
            if ctx.loop_stack:
                ctx.meta["loopvar"][name] = ctx.loop_stack[-1]
        return
    duration = as_number(a.value(ctx))
    names = [x.text for x in b.items()]
    interval = float(ctx.param("record_interval_s", 5.0))
    t0 = ctx.now()
    ctx.vars["_record_t0"] = t0
    for n in names:
        ctx.vars[n] = []
    while True:
        ctx.check()
        t = ctx.now() - t0
        row = {n: signals.sample(ctx, n) for n in names}
        signals.append(ctx, t, row)
        for n in names:
            if row[n] is not None:
                ctx.vars[n].append(row[n])
        if t >= duration:
            break
        ctx.sleep(min(interval, max(0.0, duration - t)))


@step("poll")
def poll(ctx: Any, duration: Arg, interval: Arg, what: Arg) -> None:
    """poll(seconds, interval, [ble.live, uart.live, meter.live]): sample live values side by side."""
    d, iv = as_number(duration.value(ctx)), as_number(interval.value(ctx))
    names = [x.text for x in what.items()]
    for n in names:
        ctx.vars[n] = []
    ctx.vars["ble.state_series"] = []
    t0 = ctx.now()
    while ctx.now() - t0 <= d:
        ctx.check()
        row: dict[str, Any] = {}
        for n in names:
            v = None
            if n == "ble.live":
                v = signals._try(lambda: ctx.drv("ble").read("live_current"))
                st = signals._try(lambda: ctx.drv("ble").read("cp_state"))
                ctx.vars["ble.state_series"].append(st)
            elif n == "meter.live":
                v = signals._try(lambda: ctx.drv("modbus").read("current"))
            elif n == "uart.live":
                v = ctx.drv("uart").parser.uart_state
            ctx.vars[n].append(v)
            row[n.replace(".", "_")] = v if not isinstance(v, list) else (max(v) if v else None)
        signals.append(ctx, ctx.now() - t0, row)
        ctx.sleep(iv)


#: derivations for reuse(): name -> fn(ctx, source vars) (tests_custom adds to this)
DERIVE: dict[str, Callable[[Any, dict[str, Any]], Any]] = {}


@step("reuse")
def reuse(ctx: Any, src: Arg, names: Arg) -> None:
    """reuse(TEST-ID | last_session, [names]): copy values another test (or the last session) measured."""
    source = src.value(ctx)
    wanted = [x.ident or x.text for x in names.items()]
    if isinstance(source, TestRef):
        res = ctx.run.latest(source.id)
        if res is None:
            raise NotMeasured(f"{source.id} has not run")
        data = dict(res.vars)
        data["_tables"] = res.tables
        label = source.id
    else:
        tracker = ctx.run.session
        last = tracker.last_dict(ctx) if tracker is not None else None
        if not last:
            raise NotMeasured("no charging session has finished in this run")
        data, label = dict(last), "the last session"
    for n in wanted:
        if n in data and data[n] is not None:
            ctx.vars[n] = data[n]
        elif n in DERIVE:
            ctx.vars[n] = DERIVE[n](ctx, data)
        else:
            raise NotMeasured(f"{label} has no '{n}'")


@step("config.restore")
def config_restore(ctx: Any) -> None:
    """Cleanup: write back every BLE setting this test changed."""
    backup = ctx.run.config_backup
    if not backup:
        return
    if not ctx.has("ble"):
        ctx.note("config.restore: BLE not available, settings not restored: " + ", ".join(backup))
        return
    ble = ctx.drv("ble")
    for item, original in list(backup.items()):
        try:
            ble.write(item, original)
            backup.pop(item, None)
        except Exception as exc:              # keep the rest going
            ctx.note(f"config.restore {item}: {exc}")
