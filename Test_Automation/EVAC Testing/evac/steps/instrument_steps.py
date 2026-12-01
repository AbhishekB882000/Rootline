"""Steps that drive one instrument: mains, ev, scope, meter, load, leak, io, acsrc, prog, manual, rms."""
from __future__ import annotations

from typing import Any

from .. import paths
from ..core.errors import MissingConfig, NotMeasured, StepFailed
from ..core.registry import step
from ..expr import Arg
from ..util import as_number


def _mark_uart(ctx: Any) -> None:
    if ctx.has("uart"):
        ctx.uart_mark = ctx.drv("uart").parser.mark


def _wait_boot(ctx: Any) -> None:
    if ctx.has("uart"):
        p = ctx.drv("uart").parser
        rx = p.patterns.get("main_app")
        if rx is not None and ctx.uart_mark is not None:
            p.wait_for(rx, ctx.uart_mark, float(ctx.param("boot_wait_s", 60)), stop=ctx.cancel, check=ctx.check)
            ctx.sleep(1.0)
            return
    ctx.sleep(float(ctx.param("boot_settle_s", 20)))


# ----------------------------------------------------------------------------- mains
@step("mains.cut")
def mains_cut(ctx: Any) -> None:
    """Switch the charger's mains off (links may drop: the watchdog expects it)."""
    ctx.run.expect_outage(float(ctx.param("boot_wait_s", 60)) + 30)
    ctx.drv("mains").cut()
    ctx.vars["_mains_cut_t"] = ctx.now()


@step("mains.restore")
def mains_restore(ctx: Any) -> None:
    """Switch the mains back on (does not wait for the boot)."""
    ctx.run.expect_outage(float(ctx.param("boot_wait_s", 60)) + 30)
    _mark_uart(ctx)
    ctx.drv("mains").restore()


@step("mains.cycle")
def mains_cycle(ctx: Any) -> None:
    """Power-cycle the charger and wait for 'Entering Task : Main_App'."""
    drv = ctx.drv("mains")
    off_s = float(drv.settings.get("off_s") or ctx.param("mains_off_s", 5))
    ctx.run.expect_outage(off_s + float(ctx.param("boot_wait_s", 60)) + 30)
    if drv.manual:
        _mark_uart(ctx)
        drv.cycle(off_s)
    else:
        drv.cut()
        ctx.sleep(off_s)
        _mark_uart(ctx)
        drv.restore()
    _wait_boot(ctx)


@step("charger.restart")
def charger_restart(ctx: Any) -> None:
    """Restart the charger to clear an alarm that stays until restart (PWM_FAULT, OUTPUT_CURRENT_HIGH,
    TEMPERATURE_HIGH, EARTH_DETECT, a 2nd RCD trip, WELD_DETECTION_FAULT): BLE soft reset (0x3B) when
    BLE is there, otherwise a mains cycle."""
    if ctx.has("ble") and ctx.run.flags.get("ble"):
        try:
            ctx.run.expect_outage(float(ctx.param("boot_wait_s", 60)) + 30)
            _mark_uart(ctx)
            ctx.drv("ble").action("soft_reset")
            ctx.sleep(2.0)
            _wait_boot(ctx)
            from .ble_steps import ble_reconnect
            ble_reconnect(ctx)
            return
        except Exception as exc:                      # fall back to the mains
            ctx.note(f"BLE soft reset failed ({exc}); power-cycling instead")
    if ctx.has("mains"):
        mains_cycle(ctx)
        return
    ctx.ask("prompt", "Restart the charger (switch it off and on), wait for it to boot, then press Done.")


# ----------------------------------------------------------------------------- EV simulator
@step("ev.set_state")
def ev_set_state(ctx: Any, state: Arg) -> None:
    """ev.set_state(A|B|C|D|E|NO_DIODE)."""
    s = state.text
    ctx.drv("ev").set_state(s)
    ctx.run.last_ev_change = ctx.now()
    ctx.vars["_ev_state"] = s


@step("ev.sequence")
def ev_sequence(ctx: Any, states: Arg) -> None:
    """ev.sequence([A, B, C, ...]): walk the EV through the states (authorising the session at C)."""
    from .session_steps import authorize
    dwell = float(ctx.param("ev_sequence_dwell_s", 10))
    for item in states.items():
        s = item.text
        ctx.drv("ev").set_state(s)
        ctx.run.last_ev_change = ctx.now()
        if s == "C" and not ctx.run.session.authorized(ctx):
            authorize(ctx, None)
            if ctx.has("load"):
                ctx.drv("load").set_current(float(ctx.cfg("default_current_a", 16)), follow=True)
        ctx.sleep(dwell)


# ----------------------------------------------------------------------------- scope
@step("scope.measure")
def scope_measure(ctx: Any, var: Arg, channel: Arg, kind: Arg) -> None:
    """scope.measure(var, cp, mean|top|base|frequency|duty|rise_10_90|fall_10_90)."""
    ctx.set(var, ctx.drv("scope").measure(channel.text, kind.text))


@step("scope.capture")
def scope_capture(ctx: Any, var: Arg) -> None:
    """scope.capture(name): save the screen / waveform into the run folder."""
    name, _ = var.target(ctx)
    folder = (ctx.run.run_dir or paths.RESULTS_DIR) / "scope"
    path = ctx.drv("scope").capture(folder, f"{ctx.test.id}_{name}")
    ctx.set(var, str(path))


@step("scope.arm")
def scope_arm(ctx: Any, trigger: Arg | None = None, ch2: Arg | None = None) -> None:
    """scope.arm(trigger=cp_level_6v, ch2=output_voltage): single-shot trigger for a timing measurement."""
    ctx.drv("scope").arm(trigger.text if trigger else "", ch2.text if ch2 else "")


@step("scope.delta")
def scope_delta(ctx: Any, var: Arg, start: Arg, end: Arg) -> None:
    """scope.delta(var, cp_edge|epo_edge, vout_present|vout_absent): seconds from the trigger to the output change."""
    ctx.set(var, ctx.drv("scope").delta(start.text, end.text))


# ----------------------------------------------------------------------------- meter
@step("meter.read")
def meter_read(ctx: Any, var: Arg, quantity: Arg) -> None:
    """meter.read(var, voltage|current|power|energy): the reference meter (Selec EM4M)."""
    q = quantity.text
    drv = ctx.drv("modbus")
    v = drv.read(q)
    ctx.set(var, v)
    name, key = var.target(ctx)
    if key is not None:
        snap = ctx.vars.setdefault("_snap_meter", {})
        try:
            snap[key] = {"current": v if q == "current" else None, "power": drv.read("power")}
        except Exception:
            snap[key] = {"current": v if q == "current" else None}


@step("meter.live")
def meter_live(ctx: Any) -> None:
    ctx.vars["meter.live"] = ctx.drv("modbus").live()


# ----------------------------------------------------------------------------- load
@step("load.set_current")
def load_set_current(ctx: Any, amps: Arg) -> None:
    """load.set_current(A): hold this current (constant-current sink, not following the PWM)."""
    a = float(as_number(amps.value(ctx)))
    wd = float(ctx.run.limits.get("wd_current_abs_max_a") or 0)
    if wd and a >= wd:
        raise StepFailed(f"{a:g} A is at or above the watchdog limit {wd:g} A: not applied")
    ctx.drv("load").set_current(a, follow=False)
    ctx.vars["_setpoint"] = a
    ctx.vars["_load_t"] = ctx.now()


@step("load.off")
def load_off(ctx: Any) -> None:
    """Load to 0 A (cleanup)."""
    ctx.drv("load").off()
    ctx.vars["_setpoint"] = 0.0


# ----------------------------------------------------------------------------- leakage / IO
@step("leak.inject")
def leak_inject(ctx: Any, kind: Arg, ma: Arg) -> None:
    """leak.inject(dc|ac, mA): residual-current injection on the RCD test circuit."""
    ctx.drv("leak").inject(kind.text, float(as_number(ma.value(ctx))))
    ctx.vars["_leak_t"] = ctx.now()


@step("leak.off")
def leak_off(ctx: Any) -> None:
    ctx.drv("leak").off()


@step("io.disconnect")
def io_disconnect(ctx: Any, what: Arg) -> None:
    ctx.drv("io").disconnect(what.text)
    ctx.vars.setdefault("_faults", []).append(f"{what.text}_disconnected")


@step("io.restore")
def io_restore(ctx: Any) -> None:
    """Restore all fault wiring (cleanup)."""
    ctx.drv("io").restore()


@step("io.ntc")
def io_ntc(ctx: Any, mode: Arg) -> None:
    ctx.drv("io").ntc(mode.text)


@step("io.aux_short")
def io_aux_short(ctx: Any, state: Arg) -> None:
    ctx.drv("io").aux_short(state.text in ("on", "true", "1"))


@step("io.pe")
def io_pe(ctx: Any, state: Arg) -> None:
    ctx.drv("io").pe(state.text)


@step("io.rcd_line")
def io_rcd_line(ctx: Any, level: Arg) -> None:
    ctx.drv("io").rcd_line(level.text)


# ----------------------------------------------------------------------------- AC source
def _ramp(ctx: Any, direction: str, until: Arg | None) -> None:
    target = until.text if until is not None else "trip"
    v = ctx.drv("acsrc").ramp(direction, target)
    ctx.vars["_acsrc_v"] = v
    ctx.vars[f"_acsrc_{target}"] = v


@step("acsrc.ramp_up")
def acsrc_up(ctx: Any, until: Arg | None = None) -> None:
    """acsrc.ramp_up(until=trip|recover): raise the supply voltage slowly."""
    _ramp(ctx, "up", until)


@step("acsrc.ramp_down")
def acsrc_down(ctx: Any, until: Arg | None = None) -> None:
    """acsrc.ramp_down(until=trip|recover): lower the supply voltage slowly."""
    _ramp(ctx, "down", until)


# ----------------------------------------------------------------------------- programmer
def _prog(ctx: Any, op: str, *args: Any) -> None:
    drv = ctx.drv("prog")
    code = getattr(drv, op)(*args)
    ctx.vars.setdefault("_prog_codes", []).append(int(code if code is not None else 1))
    ctx.log(f"prog.{op}: exit {code}")


@step("prog.erase")
def prog_erase(ctx: Any) -> None:
    """STM32_Programmer_CLI mass erase."""
    _prog(ctx, "erase")


@step("prog.write")
def prog_write(ctx: Any, path: Arg, addr: Arg) -> None:
    """prog.write(file, address): flash and verify one image."""
    p = str(path.value(ctx))
    if paths.resolve(p) is None:
        raise MissingConfig(f"no firmware file for {path.src}")
    _prog(ctx, "write", p, str(addr.value(ctx)))


@step("prog.verify")
def prog_verify(ctx: Any) -> None:
    _prog(ctx, "verify")


@step("prog.reset")
def prog_reset(ctx: Any) -> None:
    _mark_uart(ctx)
    _prog(ctx, "reset")


# ----------------------------------------------------------------------------- manual entry
@step("manual.enter")
def manual_enter(ctx: Any, var: Arg, unit: Arg, text: Arg) -> None:
    """manual.enter(var, unit, 'instruction'): the engineer types a reading."""
    name, _ = var.target(ctx)
    ctx.set(var, ctx.drv("manual").enter(name, unit.text, ctx.render(text.text)))


@step("manual.enter_table")
def manual_enter_table(ctx: Any, var: Arg, fields: Arg, unit: Arg) -> None:
    """manual.enter_table(var, [names], unit): several readings at once."""
    name, _ = var.target(ctx)
    names = fields.value(ctx) if not fields.is_list else [f.text for f in fields.items()]
    if isinstance(names, dict):
        names = list(names)
    ctx.set(var, ctx.drv("manual").enter_table(name, [str(n) for n in names], unit.text,
                                                f"{ctx.test.name}: enter {name} ({unit.text})"))


@step("manual.confirm")
def manual_confirm(ctx: Any, var: Arg, text: Arg) -> None:
    """manual.confirm(var, 'question'): Yes / No from the engineer."""
    t = text.value(ctx) if text.string is None else text.text
    ctx.set(var, ctx.drv("manual").confirm(var.target(ctx)[0], ctx.render(str(t))))


# ----------------------------------------------------------------------------- RMS
@step("rms.wait_connected")
def rms_wait_connected(ctx: Any, seconds: Arg) -> None:
    ctx.vars["connected"] = bool(ctx.drv("rms").wait_connected(float(as_number(seconds.value(ctx)))))


@step("rms.wait_telemetry")
def rms_wait_telemetry(ctx: Any, seconds: Arg) -> None:
    ctx.vars["telemetry_received"] = bool(ctx.drv("rms").wait_telemetry(float(as_number(seconds.value(ctx)))))


@step("rms.fota")
def rms_fota(ctx: Any, path: Arg) -> None:
    """rms.fota(url | file): firmware update through RMS (D-84: ctrl.req type 5 with an ftp:// URL);
    results kept per file."""
    p = str(path.value(ctx))
    res = ctx.drv("rms").fota(p if "://" in p else str(paths.resolve(p)))
    ctx.vars.setdefault("_rms_fota", []).append({"file": p, **res})
