"""Metering tests (MTR): calibration routine, energy accumulation, values reused from MTR-02."""
from __future__ import annotations

from typing import Any

from evac.core.errors import MissingConfig, NotMeasured, StepFailed
from evac.core.registry import step
from evac.expr import Arg
from evac.steps.common import flatten
from evac.steps.control import DERIVE
from evac.util import as_number


@step("calibrate")
def calibrate(ctx: Any, points: Arg | None = None) -> None:
    """calibrate(points=cfg.cal_points): at each load point read the charger (BLE) and the reference
    (EM4M); new gain = old gain x reference / reading, averaged over the points. The result is
    'new_constants' ({gain command: value}), written by the next step."""
    pts = points.value(ctx) if points is not None else ctx.cfg("cal_points")
    if not isinstance(pts, list) or not pts:
        raise MissingConfig("cfg.cal_points must be a list of load currents")
    ble, meter = ctx.drv("ble"), ctx.drv("modbus")
    old = ble.read("calibration")
    if not isinstance(old, dict):
        raise NotMeasured("the calibration gains could not be read")
    from evac.steps.session_steps import start_session, tracker
    if not tracker(ctx).charging(ctx):
        start_session(ctx, max(float(as_number(p)) for p in pts))
    ratios: dict[str, list[float]] = {"v": [], "i": [], "p": []}
    i_max = float(ctx.run.flags.get("i_max_a", 32))
    for p in pts:
        a = float(as_number(p))
        if a > i_max:
            continue
        ctx.drv("load").set_current(a, follow=False)
        ctx.sleep(float(ctx.param("cal_settle_s", 5)))
        v_d, v_r = flatten(ble.read("live_voltage")), flatten(meter.read("voltage"))
        i_d, i_r = flatten(ble.read("live_current")), flatten(meter.read("current"))
        try:
            p_d, p_r = flatten(ble.read("live_power")), flatten(meter.read("power"))
        except Exception:
            p_d, p_r = [], []
        for key, d, r in (("v", v_d, v_r), ("i", i_d, i_r), ("p", p_d, p_r)):
            if d and r and d[0] > 0.1 and r[0] > 0.1:
                ratios[key].append(r[0] / d[0])
    if not ratios["i"]:
        raise StepFailed("no usable calibration point (no current measured)")
    codes = {"v": "0x04", "i": "0x12", "p": "0xB6"}
    new = dict(old)
    for key, code in codes.items():
        k = next((k for k in old if str(k).lower() == code.lower()), None)
        if k is not None and ratios[key]:
            new[k] = round(float(old[k]) * sum(ratios[key]) / len(ratios[key]), 6)
    ctx.set("new_constants", new)
    ctx.tables["calibration"] = [{"key": k, "measured": old.get(k), "expected": new[k]} for k in new]


@step("run_until_energy")
def run_until_energy(ctx: Any, kwh: Arg) -> None:
    """run_until_energy(kWh): keep charging until the reference meter has counted this much."""
    target = float(as_number(kwh.value(ctx)))
    meter = ctx.drv("modbus")
    e0 = float(as_number(meter.read("energy")))
    if ctx.has("load"):
        ctx.drv("load").set_current(float(ctx.run.flags.get("i_max_a", 32)), follow=True)
    t0 = ctx.now()
    limit_s = float(ctx.param("energy_run_max_s", 14400))
    while True:
        ctx.check()
        e = float(as_number(meter.read("energy")))
        if e - e0 >= target:
            ctx.vars["_energy_run_s"] = ctx.now() - t0
            return
        if ctx.now() - t0 > limit_s:
            raise StepFailed(f"only {e - e0:.3f} of {target:g} kWh after {limit_s:g} s")
        ctx.sleep(float(ctx.param("energy_poll_s", 30)))


def _from_snap(snap_key: str) -> Any:
    def derive(ctx: Any, data: dict[str, Any]) -> Any:
        snap = data.get(snap_key)
        if not isinstance(snap, dict) or not snap:
            raise NotMeasured(f"the source test kept no {snap_key}")
        out = {k: v.get("power") for k, v in snap.items() if isinstance(v, dict) and v.get("power") is not None}
        if not out:
            raise NotMeasured("no power readings were kept with the current points")
        return out
    return derive


DERIVE["p_dut"] = _from_snap("_snap_ble")
DERIVE["p_ref"] = _from_snap("_snap_meter")
