"""Charging-session steps: session.start / start_by / authorize / stop / stop_by / try_start / run /
stop_if_active, and the SessionTracker that keeps each session's energy from every source
(reference meter, BLE, UART 'SESSION END' line, OCPP StopTransaction) for MTR-06 / CHG-09."""
from __future__ import annotations

import logging
from typing import Any

from ..core.errors import InstrumentUnavailable, LinkError, NotMeasured, NotSupported, Rejected, StepFailed
from ..core.registry import prop, step
from ..expr import Arg, Symbol
from ..util import as_number

log = logging.getLogger(__name__)


def _try(fn: Any, default: Any = None) -> Any:
    try:
        return fn()
    except (InstrumentUnavailable, NotSupported, NotMeasured, LinkError, Rejected, KeyError, TypeError, ValueError):
        return default


class SessionTracker:
    def __init__(self, run: Any) -> None:
        self.run = run
        self.active = False
        self.current: dict[str, Any] | None = None
        self.sessions: list[dict[str, Any]] = []

    # ---- state ------------------------------------------------------------
    def charging(self, ctx: Any) -> bool:
        w = self.run.world
        if w is not None:
            return w.charging()
        from .signals import sample
        i = sample(ctx, "i_measured")
        return i is not None and i > float(ctx.param("charging_threshold_a", 1.0))

    def authorized(self, ctx: Any) -> bool:
        w = self.run.world
        if w is not None:
            w.update()
            return bool(w.authorized)
        return self.active

    def baseline(self, ctx: Any) -> dict[str, Any]:
        """Energy counters and log positions read BEFORE the session is authorised."""
        p = ctx.drv("uart").parser if ctx.has("uart") else None
        csms = ctx.drv("csms").server if ctx.has("csms") and ctx.drv("csms").server else None
        return {"e_ref0": _try(lambda: ctx.drv("modbus").read("energy")) if ctx.has("modbus") else None,
                "e_ble0": _try(lambda: float(ctx.drv("ble").read("session_energy")))
                if ctx.has("ble") and ctx.run.flags.get("ble") else None,
                "uart_mark": p.mark if p else None, "csms_seq": csms.last_seq() if csms else None}

    def begin(self, ctx: Any, current: float, method: str, base: dict[str, Any] | None = None) -> None:
        self.current = {"start": ctx.now(), "method": method, "current_a": current, "test": ctx.test.id,
                        **(base if base is not None else self.baseline(ctx))}
        self.active = True

    def end(self, ctx: Any, method: str, reason: str = "") -> dict[str, Any]:
        cur = self.current or {"start": None, "method": "", "test": ctx.test.id}
        cur["stop"] = ctx.now()
        cur["stop_method"] = method
        if ctx.has("modbus"):
            e1 = _try(lambda: ctx.drv("modbus").read("energy"))
            cur["e_ref1"] = e1
            if e1 is not None and cur.get("e_ref0") is not None:
                cur["energy_ref_kwh"] = round(float(e1) - float(cur["e_ref0"]), 5)
        if ctx.has("ble") and ctx.run.flags.get("ble"):
            # 0x35 is the energy of the current / last session: it restarts at each session start
            # and keeps its value after the stop (D-54), so the reading after the stop is the session.
            e_end = _try(lambda: float(ctx.drv("ble").read("session_energy")))
            if e_end is not None:
                cur["e_ble"] = round(e_end, 5)
        if ctx.has("uart"):
            # The UART prints 'Billing the Session' but no energy or reason (D-73).
            p = ctx.drv("uart").parser
            rx = p.patterns.get("session_end")
            if rx is not None:
                cur["billed_on_uart"] = p.wait_for(rx, cur.get("uart_mark") or 0, 5.0, stop=ctx.cancel) is not None
        if ctx.has("csms") and ctx.drv("csms").server is not None:
            srv = ctx.drv("csms").server
            msg = srv.wait(lambda m: m["dir"] == "in" and m.get("action") == "StopTransaction" and m["type"] == 2,
                           float(ctx.param("ocpp_stop_wait_s", 15)), since=cur.get("csms_seq") or 0)
            if msg is not None:
                stop = msg["payload"] or {}
                tx = stop.get("transactionId")
                start = (srv.transactions.get(tx) or {}).get("start") or {}
                if "meterStop" in stop and "meterStart" in start:
                    cur["e_ocpp_stop"] = round((float(stop["meterStop"]) - float(start["meterStart"])) / 1000.0, 5)
                cur.setdefault("reason", stop.get("reason"))
        cur.setdefault("reason", reason)
        cur["closed"] = True
        self.sessions.append(cur)
        self.current = None
        self.active = False
        return cur

    def last_dict(self, ctx: Any) -> dict[str, Any] | None:
        return dict(self.sessions[-1]) if self.sessions else None


def tracker(ctx: Any) -> SessionTracker:
    if ctx.run.session is None:
        ctx.run.session = SessionTracker(ctx.run)
    return ctx.run.session


# ----------------------------------------------------------------------------- building blocks
def default_method(ctx: Any) -> str:
    if ctx.run.flags.get("ble") and ctx.has("ble"):
        return "ble"
    if ctx.run.flags.get("ocpp") and ctx.has("csms") and ctx.drv("csms").connected():
        return "remote"
    return "plug"


def authorize(ctx: Any, method: str | None, id_tag: str | None = None) -> None:
    m = method or default_method(ctx)
    w = ctx.world
    if m == "ble":
        if not tracker(ctx).authorized(ctx):
            ctx.drv("ble").action("start")          # 0x3C + BLE password (0x3A does nothing)
    elif m in ("remote", "rfid_or_remote"):
        from .csms_steps import remote_start, server
        if m == "rfid_or_remote" and not ctx.vars.get("_auth_remote_set"):
            # make the charger ask the CSMS (Authorize) before a remote start, so the scripted
            # Authorize reply decides, as it would for a card
            res = server(ctx).send("ChangeConfiguration", {"key": "AuthorizeRemoteTxRequests", "value": "true"})
            ctx.vars["_auth_remote_set"] = res.get("status")
        remote_start(ctx, id_tag or str(ctx.cfg("id_tag", "EVACTEST")))
    elif m in ("rfid", "rfid_listed"):
        uid = id_tag or str(ctx.cfg("rfid_valid_uid", ""))
        if w is not None:
            w.rfid_tap(uid)
        else:
            ctx.ask("prompt", f"Tap the {'listed ' if m == 'rfid_listed' else ''}RFID card ({uid}) on the reader, then press Done.")
    elif m == "plug":
        pass
    else:
        raise NotSupported(f"unknown start method '{m}'")
    ctx.vars["_auth_method"] = m


def start_session(ctx: Any, current: Any = None, method: str | None = None, require: bool = True,
                  id_tag: str | None = None, wait: bool = True) -> bool:
    i = float(as_number(current)) if current is not None else float(ctx.cfg("default_current_a"))
    t = tracker(ctx)
    if ctx.run.flags.get("ble") and ctx.has("ble"):
        try:
            from .ble_steps import _backup
            _backup(ctx, "set_current")
            ctx.drv("ble").write("set_current", max(6.0, min(i, float(ctx.run.flags.get("i_max_a", 32)))))
        except (Rejected, NotSupported) as exc:
            ctx.note(f"set_current {i:g} A: {exc}")
    ev = ctx.drv("ev")
    if t.active and not t.charging(ctx):
        t.end(ctx, "ended")                    # the previous session ended by itself (unplug, trip...)
    base = t.baseline(ctx)
    if str(getattr(ev, "state", "A")) not in ("B", "C"):
        ev.set_state("B")
        ctx.run.last_ev_change = ctx.now()
        ctx.sleep(1.0)
    authorize(ctx, method, id_tag)
    ev.set_state("C")
    ctx.run.last_ev_change = ctx.now()
    if ctx.has("load"):
        ctx.drv("load").set_current(i, follow=True)
        ctx.vars["_setpoint"] = i
    ok = ctx.wait_until(lambda: t.charging(ctx), float(ctx.param("charging_wait_s", 30)) if wait else 0.0, 0.5)
    if (ok or not wait) and not (t.active and t.current is not None):
        t.begin(ctx, i, method or ctx.vars.get("_auth_method", ""), base)
    elif t.current is not None:
        t.current["current_a"] = i             # same session, new current: keep the first baseline
    if not ok and require:
        raise StepFailed(f"charging did not start ({method or ctx.vars.get('_auth_method')}, {i:g} A){_why(ctx)}")
    return ok


def _why(ctx: Any) -> str:
    """What the charger reports when a start fails (alarms, state)."""
    w = ctx.world
    if w is not None:
        w.update()
        return (f": state {w.gun_state()}, EV {w.ev}, alarms {sorted(w.alarms) or 'none'}, offered {w.offered:g} A, "
                f"NTC {w.ntc_reading():.1f} C, authorised {w.authorized}")
    parts = []
    if ctx.has("uart"):
        st = ctx.drv("uart").parser.state
        parts.append(f"UART state {st.get('gun_state')} / {st.get('gun_pwm_state')}, last alarm {st.get('last_alarm')}")
    return (": " + "; ".join(parts)) if parts else ""


def stop_session(ctx: Any, method: str | None = None) -> None:
    t = tracker(ctx)
    m = method or ("ble" if ctx.run.flags.get("ble") and ctx.has("ble") else "unplug")
    w = ctx.world
    if m == "ble":
        if t.charging(ctx) or t.authorized(ctx):
            ctx.drv("ble").action("stop")
    elif m == "remote":
        from .csms_steps import remote_stop
        remote_stop(ctx)
    elif m == "rfid":
        uid = str(ctx.cfg("rfid_valid_uid", ""))
        if w is not None:
            w.rfid_last = (-1e9, "")
            w.rfid_tap(uid)
        else:
            ctx.ask("prompt", f"Tap the RFID card ({uid}) to stop charging, then press Done.")
    elif m == "unplug":
        ctx.drv("ev").set_state("A")
        ctx.run.last_ev_change = ctx.now()
    else:
        raise NotSupported(f"unknown stop method '{m}'")
    ctx.wait_until(lambda: not t.charging(ctx), 10.0, 0.5)
    if t.active:
        t.end(ctx, m)


def ensure_session(ctx: Any, wait: bool = True) -> None:
    """A charge attempt for steps that observe charging behaviour when none is active (the
    previous test's cleanup has already ended its session)."""
    t = tracker(ctx)
    if t.charging(ctx) or t.active:
        return
    i = t.sessions[-1]["current_a"] if t.sessions and t.sessions[-1].get("current_a") else ctx.cfg("default_current_a")
    ctx.note("started a charge attempt to observe (none was active)")
    start_session(ctx, i, require=False, wait=wait)


# ----------------------------------------------------------------------------- steps
@step("session.start")
def session_start(ctx: Any, current: Arg | None = None) -> None:
    """session.start(A): plug in (B), authorise, state C, load follows the PWM; waits for charging."""
    start_session(ctx, current.value(ctx) if current is not None else None)


@step("session.start_by")
def session_start_by(ctx: Any, method: Arg | None = None, idTag: Arg | None = None) -> None:  # noqa: N803
    """session.start_by(ble | rfid | remote | plug | rfid_or_remote | rfid_listed | idTag=X)."""
    m = str(method.value(ctx)) if method is not None else "remote"      # may be a loop variable (CHG-04)
    tag = None
    if idTag is not None:
        tag = str(idTag.value(ctx))
        m = "remote"
    t = tracker(ctx)
    if t.charging(ctx) or t.authorized(ctx):
        stop_session(ctx)
    try:
        ok = start_session(ctx, None, method=m, require=False, id_tag=tag)
    except (StepFailed, Rejected) as exc:
        ctx.note(f"start by {tag or m}: {exc}")
        ok = False
    ctx.vars.setdefault("_start_by", {})[tag or m] = ok
    if m == "rfid_listed":
        ctx.vars["offline_start_ok"] = ok
    if not ok:
        ctx.vars["_iter_ok"] = False           # record(...) in a loop sees the refusal
        ctx.note(f"start by {tag or m}: charging did not start")


@step("session.authorize")
def session_authorize(ctx: Any) -> None:
    """Authorise a session with the default method (BLE start, remote start, or plug & charge)."""
    authorize(ctx, None)


@step("session.stop")
def session_stop(ctx: Any) -> None:
    """Stop the session (BLE start/stop, or unplug on variants without a command path)."""
    stop_session(ctx, None)


@step("session.stop_by")
def session_stop_by(ctx: Any, method: Arg) -> None:
    """session.stop_by(ble | rfid | remote | unplug)."""
    m = str(method.value(ctx))
    ctx.vars["_stop_method"] = m
    stop_session(ctx, m)


@step("session.stop_if_active")
def session_stop_if_active(ctx: Any) -> None:
    """Cleanup: stop any session still running. A plug & play charger (cfg.session_mode) has no stop
    command to send: the session ends when the EV is unplugged (the cleanup sets the EV to A first),
    so BLE is not used (some of these chargers do not answer the session reads, e.g. 0xA7)."""
    t = tracker(ctx)
    from .cp_sequence import session_mode
    try:
        pnp = session_mode(ctx) == "plug_and_play"
    except Exception:
        pnp = False
    if pnp:
        unplugged = ctx.vars.get("_ev_state") in (None, "A")
        ctx.log("plug & play: no BLE stop in cleanup; " + ("the EV is unplugged (A), so the session has ended"
                                                          if unplugged else f"EV state {ctx.vars.get('_ev_state')}"))
        if not unplugged:
            ctx.note("cleanup: plug & play charger with the EV still plugged in "
                     f"({ctx.vars.get('_ev_state')}): the session is still running; unplug the EV")
        if t.active:
            t.end(ctx, "cleanup")
        return
    if t.charging(ctx) or t.authorized(ctx) or t.active:
        try:
            stop_session(ctx, None)
        except Exception as exc:
            ctx.note(f"stop_if_active: {exc}")
            if t.active:
                t.end(ctx, "cleanup")


@step("session.try_start")
def session_try_start(ctx: Any) -> None:
    """Try to start (for fault tests): never fails; 'started' = whether charging began."""
    try:
        ok = start_session(ctx, None, require=False)
    except (StepFailed, Rejected) as exc:
        ctx.note(f"start refused: {exc}")
        ok = False
    ctx.vars["started"] = ok


@step("session.run")
def session_run(ctx: Any, seconds: Arg) -> None:
    """session.run(s): start at cfg.default_current_a, charge for s seconds, stop."""
    start_session(ctx, None)
    from .control import record
    from ..expr import parse
    p = parse("[i_ph, p, e]")
    record(ctx, seconds, Arg(p.node, p))
    stop_session(ctx, None)


@prop("session.ended")
def session_ended(ctx: Any) -> bool:
    t = tracker(ctx)
    if ctx.world is not None:
        ctx.world.update()
        return not t.charging(ctx) and ctx.world.session is None
    return not t.charging(ctx)


@prop("session.still_charging")
def session_still_charging(ctx: Any) -> bool:
    return tracker(ctx).charging(ctx)
