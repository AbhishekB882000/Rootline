"""CP sequence steps: capture the CP waveform and its parameters at each state change / PWM on-off,
and wait for the PWM to start or stop. Used by TC_01_Start_Stop_Session; any test can use them.

Every capture is appended to the result's ``tables['cp_sequence']`` (one row per step, with the
measured parameters, the files and a reduced waveform); the report draws them in the
"CP Sequence" section.

Two kinds of charger (cfg.session_mode):

* ``start_stop`` (default)  the session needs a start (BLE / RFID / OCPP): the PWM appears only after
                            the start command and stops after the stop command.
* ``plug_and_play``         the charger is always authorised: the PWM appears as soon as the EV is
                            plugged in (9 V, state B) and stops when it is unplugged (12 V, state A)."""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from .. import paths
from ..core.errors import EvacError, MissingConfig
from ..core.registry import step, value
from ..expr import Arg
from ..util import as_number, safe_name

SEQ_TABLE = "cp_sequence"

#: cfg.session_mode spellings -> the mode
SESSION_MODES = {"start_stop": "start_stop", "start/stop": "start_stop", "startstop": "start_stop",
                 "plug_and_play": "plug_and_play", "plug_play": "plug_and_play", "plug&play": "plug_and_play",
                 "plugandplay": "plug_and_play", "pnp": "plug_and_play", "autostart": "plug_and_play"}
SESSION_MODE_LABEL = {"start_stop": "start / stop", "plug_and_play": "plug & play"}


#: BLE 0xAD (item start_mode) D7 -> the mode
CHARGER_START_MODES = {0: "plug_and_play", 1: "start_stop"}


def cfg_session_mode(ctx: Any) -> str | None:
    """cfg.session_mode as set in the profile ('auto' / empty = None: ask the charger)."""
    raw = ctx.run.cfg.get("session_mode")
    if raw is None or str(raw).strip().lower() in ("", "auto", "detect"):
        return None
    mode = SESSION_MODES.get(str(raw).strip().lower().replace(" ", "_").replace("-", "_"))
    if mode is None:
        raise MissingConfig(f"cfg.session_mode '{raw}' is not 'auto', 'start_stop' or 'plug_and_play'")
    return mode


def detect_session_mode(ctx: Any) -> str | None:
    """Ask the charger over BLE: GET 10 AC AD 00 -> D7 0 = plug & play, 1 = start / stop.
    None when BLE is not available or the reply is not 0 / 1."""
    if not ctx.has("ble"):
        return None
    try:
        v = ctx.drv("ble").read("start_mode")
    except Exception as exc:
        ctx.note(f"BLE 0xAD (start mode) could not be read: {exc}")
        return None
    mode = CHARGER_START_MODES.get(int(v)) if isinstance(v, (int, float)) else None
    if mode is None:
        ctx.note(f"BLE 0xAD (start mode) answered {v!r}, not 0 (plug & play) or 1 (start / stop)")
    return mode


def session_mode(ctx: Any) -> str:
    """The charger's session mode: 'start_stop' (a start and a stop are sent) or 'plug_and_play'
    (the PWM comes as soon as the EV is plugged in). Read from the charger over BLE (0xAD) once per
    test; cfg.session_mode is used only when BLE cannot tell (default start_stop)."""
    known = ctx.vars.get("_session_mode")
    if known:
        return known
    configured = cfg_session_mode(ctx)
    detected = detect_session_mode(ctx)
    if detected:
        if configured and configured != detected:
            ctx.note(f"cfg.session_mode is {SESSION_MODE_LABEL[configured]}, but the charger reports "
                     f"{SESSION_MODE_LABEL[detected]} (BLE 0xAD): the charger's mode is used")
        mode, src = detected, "charger, BLE 0xAD"
    else:
        mode, src = configured or "start_stop", ("cfg.session_mode" if configured else "default")
    ctx.vars["_session_mode"] = mode
    ctx.vars["_session_mode_src"] = src
    return mode


@step("session_mode", steps_args=(0, 1))
def session_mode_step(ctx: Any, start_stop: Arg, plug_and_play: Arg) -> None:
    """session_mode([start / stop steps], [plug & play steps]): run the steps for cfg.session_mode."""
    mode = session_mode(ctx)
    ctx.log(f"session mode: {SESSION_MODE_LABEL[mode]} ({ctx.vars.get('_session_mode_src')})")
    for call in (plug_and_play if mode == "plug_and_play" else start_stop).steps():
        ctx.run_call(call)


@step("scope.setup_cp")
def scope_setup_cp(ctx: Any) -> None:
    """scope.setup_cp: put the CP on screen (DC, 5 V/div, 200 us/div, trigger 0 V, AUTO sweep)."""
    ctx.drv("scope").setup_cp()


@step("scope.cp_capture")
def scope_cp_capture(ctx: Any, var: Arg, label: Arg | None = None) -> None:
    """scope.cp_capture(var, 'what just happened'): acquire the CP once and store its parameters
    (top, base, vpp, mean, duty, frequency, rise_us, fall_us, pwidth_us, nwidth_us, pwm) in var;
    the record is saved as scope/<test>_<n>_<var>.csv (+ .png on a real scope)."""
    name, _ = var.target(ctx)
    rows = ctx.tables.setdefault(SEQ_TABLE, [])
    n = len(rows) + 1
    folder = (ctx.run.run_dir or paths.RESULTS_DIR) / "scope"
    file_name = safe_name(f"{ctx.test.id}_{n:02d}_{name}")
    snap = ctx.drv("scope").cp_snapshot(folder, file_name)
    ev_state = ctx.vars.get("_ev_state", "")
    row = {"n": n, "var": name, "label": label.text if label is not None else name, "ev_state": ev_state,
           "t_s": round(ctx.now() - ctx.started, 3), "at": dt.datetime.now().isoformat(timespec="seconds"), **snap}
    for key in ("csv", "png"):
        if row.get(key):
            try:
                if ctx.run.run_dir:
                    row[key] = str(Path(row[key]).relative_to(ctx.run.run_dir)).replace("\\", "/")
            except ValueError:
                pass
    rows.append(row)
    ctx.set(var, {k: v for k, v in snap.items() if k not in ("wave", "csv", "png")})
    pwm = "PWM on" if snap["pwm"] else "DC (PWM off)"
    duty = f", duty {_f(snap['duty'])} %, {_f(snap['frequency'])} Hz" if snap["pwm"] else ""
    ctx.log(f"CP capture {n} ({row['label']}): EV {ev_state or '-'}, {pwm}, top {_f(snap['top'])} V, "
            f"base {_f(snap['base'])} V{duty}")
    from .net_steps import snapshot as sync_snapshot     # TC_02: BLE / OCPP / RMS at the same moment
    sync_snapshot(ctx, n, row["label"], {**row, **{k: snap.get(k) for k in ("duty", "pwm", "top", "base")}})
    if snap.get("clipped"):
        probe = (ctx.run.profile.get("instruments") or {}).get("scope", {}).get("probe")
        raise EvacError(
            f"scope: the CP trace is clipped (runs off the screen) in capture {n}, so the CP levels, Vpp and "
            f"edges cannot be measured. The profile sets the probe to {probe}:1: check it matches the probe "
            f"(its x1/x10 switch), on the Instruments tab, Oscilloscope card. Raw record: scope/{file_name}.csv",
            cause=f"The CP signal goes beyond the scope screen. Most often the probe's x1/x10 switch does not match "
                  f"the profile ({probe}:1), so the scope scales the trace wrongly. It can also mean the CP channel "
                  f"vertical scale or offset was changed by hand, or a CP level beyond ±12 V.",
            fix=f"Set the probe switch and the profile probe ratio (Instruments tab, Oscilloscope card) to the same "
                f"value, then rerun. If they already match, check scope/{file_name}.png and the CP wiring.")


def _f(v: Any) -> str:
    return "-" if v is None else f"{v:.3g}"


@step("scope.wait_pwm")
def scope_wait_pwm(ctx: Any, var: Arg, state: Arg, timeout_s: Arg, after: Arg | None = None) -> None:
    """scope.wait_pwm(var, on|off, seconds[, start|stop|plug|unplug]): wait until the CP PWM is on / off;
    var = the time it took in s, or inf if it never happened within the time-out (the sequence goes on,
    the judge fails). 'after' says what should cause it: the start / stop command (default), or, on a
    plug & play charger, the EV plugged in (plug) / unplugged (unplug); plug / unplug also mark the
    session start / stop for the TC_02 comparison."""
    want = state.text.lower() in ("on", "true", "1", "yes")
    cause = after.text.lower() if after is not None else ("start" if want else "stop")
    if cause not in ("start", "stop", "plug", "unplug"):
        raise MissingConfig(f"scope.wait_pwm: '{cause}' is not start, stop, plug or unplug")
    limit = float(as_number(timeout_s.value(ctx)))
    drv = ctx.drv("scope")
    t0 = ctx.now()
    if cause in ("plug", "unplug"):
        # plug & play: the EV state change is the session start / stop (TC_02 compares OCPP / RMS to it)
        ctx.vars["_session_start_t" if cause == "plug" else "_session_stop_t"] = ctx.run.last_ev_change or t0
    if getattr(drv, "manual", False):
        ok = drv.pwm_present() == want
    else:
        ok = ctx.wait_until(lambda: drv.pwm_present() == want, limit, poll_s=0.5)
    took = round(ctx.now() - t0, 3) if ok else float("inf")
    ctx.set(var, took)
    if not ok and cause == "plug":
        ctx.observe(f"The CP PWM did not turn on within {limit:g} s of the EV being plugged in (9 V, state B).",
                    f"The session mode is plug & play ({ctx.vars.get('_session_mode_src') or 'cfg.session_mode'}), "
                    "but the charger did not start by itself: an alarm or interlock is active, the EV state was not "
                    "B, or the charger's 0xAD answer does not match how it behaves.",
                    "Check the UART log for alarms or state messages at this time and the BLE 0xAD reply in "
                    "ble.log, then rerun.")
    elif not ok and cause == "unplug":
        ctx.observe(f"The CP PWM did not turn off within {limit:g} s of the EV being unplugged (12 V, state A).",
                    "The charger did not see the unplug, or the firmware keeps the PWM on in state A.",
                    "Check the IO card state, the scope capture and the UART log for the state change; report it "
                    "to firmware with uart.log and the scope captures if the CP read 12 V.")
    elif not ok:
        if want:
            ctx.observe(f"The CP PWM did not turn on within {limit:g} s of the start command.",
                        "The charger did not accept or act on the start: the BLE start was rejected, an alarm or "
                        "interlock is active, the EV state was not B/C, or the charger is waiting for authorisation.",
                        "Check the BLE log for the start reply and the UART log for alarms or state messages at "
                        "this time. Clear the alarm or authorisation, then rerun.")
        else:
            ctx.observe(f"The CP PWM did not turn off within {limit:g} s of the stop command.",
                        "The charger did not end the session: the BLE stop was rejected or not received, or the "
                        "firmware keeps the PWM on after a stop.",
                        "Check the BLE log for the stop reply and the UART log for the session state. If the stop "
                        "was accepted, report it to firmware with uart.log and the scope captures.")


@value("iec_duty")
def iec_duty(ctx: Any, amps: Any) -> float:
    """iec_duty(I): the PWM duty (%) that advertises I amps (IEC 61851-1 Table A.8):
    6-51 A -> I / 0.6; 51-80 A -> I / 2.5 + 64."""
    i = float(as_number(amps))
    if i <= 51.0:
        return round(i / 0.6, 4)
    return round(i / 2.5 + 64.0, 4)
