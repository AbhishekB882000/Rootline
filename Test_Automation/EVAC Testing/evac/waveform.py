"""CP waveform snapshots: the parameters measured at each step of a sequence, the raw record saved
as CSV, and a reduced copy (min/max per bucket, so edges and peaks survive) for the report.

A snapshot is a plain dict, the same for the Keysight, simulated and manual scope drivers::

    {"top", "base", "vpp", "mean" (V), "frequency" (Hz), "duty" (%), "rise_us", "fall_us",
     "pwidth_us", "nwidth_us", "pwm" (bool), "csv" (path or ""), "png" (path or ""),
     "wave": {"t_ms": [...], "v": [...]}, "points": n, "simulated": bool}

A parameter the scope cannot measure (duty, frequency, edges and widths of a DC level) is None,
never 0, so a judge on it is an ERROR line rather than a false PASS."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Sequence

#: parameter -> (label, unit) in report order
PARAMS: list[tuple[str, str, str]] = [
    ("top", "Top", "V"), ("base", "Base", "V"), ("vpp", "Vpp", "V"), ("mean", "Mean", "V"),
    ("duty", "Duty", "%"), ("frequency", "Freq", "Hz"), ("rise_us", "Rise", "us"), ("fall_us", "Fall", "us"),
    ("pwidth_us", "+Width", "us"), ("nwidth_us", "-Width", "us"),
]
#: PWM is present when the CP swings at least this much (DC levels: well under 1 V of noise)
PWM_MIN_VPP = 4.0
REPORT_POINTS = 600


def clean(value: Any) -> float | None:
    """Scope numbers: 9.9E37 (Keysight 'no value'), NaN and inf become None."""
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v) or abs(v) > 9e36:
        return None
    return v


def pwm_present(vpp: float | None, frequency: float | None) -> bool:
    """PWM = the CP has a frequency and swings. A DC level has no frequency. vpp None (the scope
    gives no Vpp, e.g. a clipped trace) is decided on the frequency alone."""
    if frequency is None or frequency <= 0:
        return False
    return vpp is None or vpp >= PWM_MIN_VPP


def decimate(t0: float, dt: float, volts: Sequence[float], points: int = REPORT_POINTS) -> dict[str, list[float]]:
    """At most ``points`` (t ms, V) pairs: the min and max of each bucket, in time order."""
    n = len(volts)
    if n == 0 or dt <= 0:
        return {"t_ms": [], "v": []}
    if n <= points:
        return {"t_ms": [round((t0 + i * dt) * 1e3, 6) for i in range(n)], "v": [round(float(v), 4) for v in volts]}
    buckets = max(1, points // 2)
    size = n / buckets
    ts: list[float] = []
    vs: list[float] = []
    for b in range(buckets):
        lo_i, hi_i = int(b * size), max(int(b * size) + 1, int((b + 1) * size))
        chunk = volts[lo_i:hi_i]
        i_min = min(range(len(chunk)), key=chunk.__getitem__)
        i_max = max(range(len(chunk)), key=chunk.__getitem__)
        for i in sorted({i_min, i_max}):
            ts.append(round((t0 + (lo_i + i) * dt) * 1e3, 6))
            vs.append(round(float(chunk[i]), 4))
    return {"t_ms": ts, "v": vs}


def write_csv(path: Path, t0: float, dt: float, volts: Sequence[float], header: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"# {line}" for line in header.splitlines() if line] + ["time_s,cp_v"]
    lines += [f"{t0 + i * dt:.9g},{v:.5g}" for i, v in enumerate(volts)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def snapshot(values: dict[str, Any], *, t0: float = 0.0, dt: float = 0.0, volts: Sequence[float] = (),
             csv: Path | None = None, png: Path | None = None, simulated: bool = False) -> dict[str, Any]:
    """Assemble a snapshot dict from measured values and (optionally) the record."""
    snap: dict[str, Any] = {k: clean(values.get(k)) for k, _l, _u in PARAMS}
    swing = snap["vpp"] if snap["vpp"] is not None else (max(volts) - min(volts) if volts else None)
    snap["pwm"] = pwm_present(swing, snap["frequency"])
    snap["clipped"] = bool(values.get("clipped"))
    if not snap["pwm"]:                       # a DC level has no duty / edges / widths: never report 0 or 100
        for k in ("duty", "frequency", "rise_us", "fall_us", "pwidth_us", "nwidth_us"):
            snap[k] = None
        # a flat line has no top/base for the scope (Keysight VTOP/VBASe give 9.9E37 on DC): the level is
        # the mean, so state A/B/C levels are still judged (bench run 2026-12-10: 11.76 / 8.72 / 5.81 V)
        if snap["mean"] is not None and not snap.get("clipped"):
            for k in ("top", "base"):
                if snap[k] is None:
                    snap[k] = snap["mean"]
    snap["csv"] = str(csv) if csv else ""
    snap["png"] = str(png) if png else ""
    snap["wave"] = decimate(t0, dt, volts)
    snap["points"] = len(volts)
    snap["simulated"] = simulated
    return snap
