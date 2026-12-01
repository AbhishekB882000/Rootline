"""Live signals sampled by record() / poll() / track(): currents, duty, temperature, power, energy.
Each comes from the best instrument available, in a fixed order (documented per signal)."""
from __future__ import annotations

from typing import Any

from ..core.errors import InstrumentUnavailable, NotMeasured, NotSupported


def _try(fn: Any) -> Any:
    try:
        return fn()
    except (InstrumentUnavailable, NotSupported, NotMeasured, KeyError):
        return None


def sample(ctx: Any, name: str) -> Any:
    """One reading of a named signal, or None when no instrument can give it."""
    if name in ("i_ph", "i_measured", "current"):
        v = None
        if ctx.has("modbus"):
            v = _try(lambda: ctx.drv("modbus").read("current"))
        if v is None and ctx.has("ble") and ctx.run.flags.get("ble"):
            v = _try(lambda: ctx.drv("ble").read("live_current"))
        if v is None:
            return None
        if name == "i_measured":
            vals = [float(x) for x in (v if isinstance(v, list) else [v])]
            return max(vals) if vals else 0.0
        return v
    if name in ("duty", "duty_a"):
        d = None
        if ctx.has("ble") and ctx.run.flags.get("ble"):
            d = _try(lambda: ctx.drv("ble").read("duty"))
        if d is None and ctx.world is not None:
            d = round(ctx.world.duty, 2)
        if d is None:
            return None
        return float(d) * 0.6 if name == "duty_a" else float(d)
    if name in ("ntc", "I_allowed"):
        tt = None
        st: dict[str, Any] = {}
        if ctx.has("uart"):
            st = ctx.drv("uart").parser.state
            tt = st.get("track_temp")
        if tt and name in tt:                      # single-phase LC/NAND: TRACK_TEMP / TRACK_DERATE lines
            return float(tt[name])
        if name == "ntc" and ctx.has("ble") and ctx.run.flags.get("ble"):
            return _try(lambda: float(ctx.drv("ble").read("ntc")))
        if name == "I_allowed" and st:
            # three-phase / HC: no I_allowed line; 'TEMP_DERATE ... derated to 16A' caps it (D-81)
            cap = st.get("i_allowed_cap")
            rated = float(ctx.vars.get("_setpoint") or ctx.run.flags.get("i_max_a", 32))
            return float(cap) if cap is not None else rated
        return None
    if name == "p":
        if ctx.has("modbus"):
            return _try(lambda: ctx.drv("modbus").read("power"))
        return None
    if name == "e":
        if ctx.has("modbus"):
            return _try(lambda: ctx.drv("modbus").read("energy"))
        return None
    if name == "setpoint":
        return ctx.vars.get("_setpoint")
    return None


def append(ctx: Any, t: float, values: dict[str, Any]) -> None:
    s = ctx.series
    s.setdefault("time_s", []).append(round(t, 3))
    n = len(s["time_s"])
    for k, v in values.items():
        col = s.setdefault(k, [])
        while len(col) < n - 1:
            col.append(None)
        col.append(v)
    ctx.run.publish("plot", {"test": ctx.test.id, "t": round(t, 3), **{k: v for k, v in values.items()}})
