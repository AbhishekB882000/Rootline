"""Value functions usable inside any step or judge expression, and namespace properties."""
from __future__ import annotations

import re
import struct
from pathlib import Path
from typing import Any

from .. import ble_items, paths
from ..core.errors import MissingConfig, NotMeasured
from ..core.registry import prop, value
from ..expr import Symbol, TestRef
from ..util import as_number, read_json
from .common import flatten


# ----------------------------------------------------------------------------- arithmetic helpers
@value("min")
def v_min(ctx: Any, *args: Any) -> float:
    nums = flatten(list(args))
    if not nums:
        raise NotMeasured("min() of nothing")
    return min(nums)


@value("max")
def v_max(ctx: Any, *args: Any) -> float:
    nums = flatten(list(args))
    if not nums:
        raise NotMeasured("max() of nothing")
    return max(nums)


@value("abs")
def v_abs(ctx: Any, x: Any) -> float:
    return abs(as_number(x))


@value("max_spread")
def max_spread(ctx: Any, values: Any) -> float:
    nums = flatten(values)
    if len(nums) < 2:
        raise NotMeasured("max_spread needs at least two values")
    return max(nums) - min(nums)


@value("phase_spread")
def phase_spread(ctx: Any, series: Any) -> float:
    """Largest difference between phases in any sample of a per-phase series."""
    worst = None
    for sample in series if isinstance(series, list) else [series]:
        nums = flatten(sample)
        if len(nums) >= 2:
            spread = max(nums) - min(nums)
            worst = spread if worst is None else max(worst, spread)
    if worst is None:
        raise NotMeasured("phase_spread: no per-phase samples (is the charger 3-phase?)")
    return worst


@value("ratio")
def ratio(ctx: Any, values: Any) -> float:
    vals = list(values.values()) if isinstance(values, dict) else list(values) if isinstance(values, list) else [values]
    if not vals:
        raise NotMeasured("ratio() of nothing")
    return sum(1 for v in vals if v is True or v == 1) / len(vals)


@value("floor_else")
def floor_else(ctx: Any, x: Any, floor: Any, otherwise: Any) -> float:
    """``X floor N else pause``: X when X >= N, else 0 A (the charger pauses)."""
    x, floor = as_number(x), as_number(floor)
    return x if x >= floor else 0.0


# ----------------------------------------------------------------------------- domain helpers
_VERSION = re.compile(r"(\d+\.\d+\.\d+\.\d+)")


@value("version_of")
def version_of(ctx: Any, path: Any) -> str:
    """Firmware version of an image: the 'EVACSIM GOOD x' header (sim files) or the a.b.c.d in its name."""
    p = paths.resolve(str(path))
    if p is not None and p.exists():
        head = p.read_bytes()[:64].decode("ascii", "replace")
        if head.startswith("EVACSIM GOOD") and len(head.split()) > 2:
            return head.split()[2]
    m = _VERSION.search(Path(str(path)).name)
    if not m:
        raise MissingConfig(f"no version (a.b.c.d) in the file name {Path(str(path)).name}")
    return m.group(1)


@value("pp_expected")
def pp_expected(ctx: Any, gun_a: Any) -> float:
    """Proximity-pilot resistor for a cable rating (limits gun_pp_20a_ohm / gun_pp_32a_ohm)."""
    rating = int(as_number(gun_a))
    if rating == 20:
        return float(ctx.limit("gun_pp_20a_ohm"))
    if rating == 32:
        return float(ctx.limit("gun_pp_32a_ohm"))
    raise MissingConfig(f"no PP resistor limit for a {rating} A cable in the catalogue")


@value("rating_from_pp")
def rating_from_pp(ctx: Any, r_pp: Any) -> int | None:
    r = as_number(r_pp)
    tol = float(ctx.limit("gun_pp_tol_pct")) / 100.0
    for rating, key in ((20, "gun_pp_20a_ohm"), (32, "gun_pp_32a_ohm")):
        nominal = float(ctx.limit(key))
        if abs(r - nominal) <= nominal * tol:
            return rating
    return None


def oc_margin(ctx: Any, i: float) -> float:
    if i <= 20:
        return float(ctx.limit("oc_margin_low_a"))
    return i * float(ctx.limit("oc_margin_high_pct")) / 100.0


@value("oc_level")
def oc_level(ctx: Any, i: Any) -> float:
    """A load current above the trip level: setpoint + IEC margin + cfg.oc_overshoot_a."""
    i = as_number(i)
    return round(i + oc_margin(ctx, i) + float(ctx.cfg("oc_overshoot_a", 0.5)), 2)


@value("tol_by_point")
def tol_by_point(ctx: Any, normal: Any, low: Any) -> Any:
    """Per-point tolerance: the low-current tolerance below 10 % of the variant's maximum current."""
    i_max = float(ctx.run.flags.get("i_max_a", 32))
    n, lo = as_number(normal), as_number(low)
    return lambda point: lo if as_number(point) < 0.1 * i_max else n


class Condition:
    def __init__(self, kind: str, value: Any = None) -> None:
        self.kind, self.value = kind, value

    def __repr__(self) -> str:
        return f"{self.kind}({self.value})"


@value("duty_eq")
def duty_eq(ctx: Any, i: Any) -> Condition:
    return Condition("duty_eq", as_number(i))


@value("current_le")
def current_le(ctx: Any, i: Any) -> Condition:
    return Condition("current_le", as_number(i))


def _methods(ctx: Any, key: str, defaults: list[tuple[str, str]]) -> list[str]:
    configured = ctx.run.cfg.get(key)
    flags = ctx.run.flags
    if isinstance(configured, list) and configured:
        return [str(m) for m in configured]
    return [m for m, flag in defaults if flag == "" or flags.get(flag) or (flag == "!ble" and not flags.get("ble"))]


@value("enabled_start_methods")
def enabled_start_methods(ctx: Any, variant: Any = None) -> list[str]:
    """Default: BLE, RFID and remote start where the variant has them; plug & charge only on variants
    without a command path (others need cfg.start_methods to include 'plug')."""
    return _methods(ctx, "start_methods", [("ble", "ble"), ("rfid", "rfid"), ("remote", "ocpp"), ("plug", "!ble")])


@value("enabled_stop_methods")
def enabled_stop_methods(ctx: Any, variant: Any = None) -> list[str]:
    return _methods(ctx, "stop_methods", [("ble", "ble"), ("rfid", "rfid"), ("remote", "ocpp"), ("unplug", "")])


@value("active_priority_list")
def active_priority_list(ctx: Any, variant: Any = None) -> list[str]:
    """Interfaces to disable one after another (NET-04): the variant's interfaces in priority order,
    without the last one (it has nothing to fail over to)."""
    order = ctx.cfg("interface_priority")
    flags = ctx.run.flags
    have = {"ethernet": flags.get("ethernet"), "wifi": flags.get("wifi"), "lte": flags.get("lte")}
    return [str(i) for i in order if have.get(str(i))][:-1]


def _resp(status: str):
    def fn(ctx: Any, **kw: Any) -> dict[str, Any]:
        return {"status": status, **kw}
    return fn


for _s in ("Pending", "Rejected", "Accepted", "Invalid", "Blocked", "Expired", "ConcurrentTx"):
    value(_s)(_resp(_s))


@value("T")
def test_ref(ctx: Any, test_id: Any) -> TestRef:
    return TestRef(str(test_id))


# ----------------------------------------------------------------------------- generated rows
@value("cmd")
def cmd(ctx: Any, command_id: Any) -> str:
    ble_items.command(str(command_id))           # raises MissingConfig if it doesn't exist
    return str(command_id)


@value("cmd_range")
def cmd_range(ctx: Any, command_id: Any) -> tuple[float, float] | None:
    return ble_items.range_of(ble_items.command(str(command_id)))


@value("test_value")
def test_value(ctx: Any, command_id: Any) -> Any:
    """A value to write for BLE-03: inside the sheet's range and different from the original.
    Override per command in config/ble_generation.json -> write.test_values."""
    cid = str(command_id)
    cached = ctx.vars.get("_test_value")
    if cached is not None:
        return cached
    overrides = ((read_json(paths.CONFIG_DIR / "ble_generation.json", {}) or {}).get("write", {}) or {}).get("test_values", {})
    if cid in overrides:
        ctx.vars["_test_value"] = overrides[cid]
        return overrides[cid]
    c = ble_items.command(cid)
    k = ble_items.kind(c)
    rng = ble_items.range_of(c)
    orig = ctx.vars.get("orig")
    try:
        o = as_number(orig)
    except TypeError:
        o = None
    if k == "float":
        if rng:
            lo, hi = rng
            v = lo + (hi - lo) * 0.5
            if o is not None and abs(v - o) < 1e-6:
                v = lo + (hi - lo) * 0.25
        elif o is not None and o != 0:
            v = round(o * 1.05, 4)
        else:
            v = 1.0
        out: Any = round(float(v), 4)
    elif k in ("uint8", "uint16", "uint32"):
        if rng:
            lo, hi = int(rng[0]), int(rng[1])
            v = (lo + hi) // 2
            if o is not None and v == o:
                v = lo if lo != o else hi
        else:
            v = 1 if (o in (None, 0)) else 0
        out = int(v)
    elif k == "ascii":
        out = "EVACTEST"
    else:
        out = 1
    ctx.vars["_test_value"] = out
    return out


@value("fuzz_set", bare=True)
def fuzz_set(ctx: Any) -> list[bytes]:
    """Invalid SET data for the current test's command: NaN/inf/huge floats, oversized integers,
    garbage in the padding bytes, and values just outside the sheet's range."""
    cid = ctx.test.gen_key or ctx.vars.get("_cmd")
    if not cid:
        raise MissingConfig("fuzz_set: no command for this test")
    c = ble_items.command(str(cid))
    k = ble_items.kind(c)
    rng = ble_items.range_of(c)
    out: list[bytes] = []
    if k == "float":
        out += [bytes.fromhex(h) for h in ("7FC00000", "7F800000", "FF800000", "7F7FFFFF", "FF7FFFFF")]
        if rng:
            span = rng[1] - rng[0] or 1.0
            out += [struct.pack(">f", rng[1] + span), struct.pack(">f", rng[0] - span)]
    elif k == "uint8":
        out += [bytes.fromhex(h) for h in ("FFFFFFFF", "00FF00FF", "12345678")]
    else:
        out += [bytes.fromhex(h) for h in ("FFFFFFFF", "80000000")]
        if rng:
            out.append(int(rng[1] + (rng[1] - rng[0]) + 1).to_bytes(4, "big"))
    return out


@value("fuzz_frames", bare=True)
def fuzz_frames(ctx: Any) -> list[str]:
    """Malformed OCPP-J frames (OCPP-24). Override with cfg.ocpp_fuzz_frames."""
    configured = ctx.run.cfg.get("ocpp_fuzz_frames")
    if isinstance(configured, list) and configured:
        return [str(f) for f in configured]
    return ['[2, "fz-1", "Heartbeat"]', '{"not": "an array"}', '[2, "fz-3", "Reset", "notanobject"]',
            '[2, "fz-4", "NoSuchAction", {}]', '[2, "fz-5", "Reset", {"type": 42}]', 'garbage{{{',
            '[9, "fz-7", "Heartbeat", {}]']


def _ocpp_key(key: str) -> dict[str, Any]:
    for row in (read_json(paths.CONFIG_DIR / "ocpp_config_keys.json", {}) or {}).get("keys", []):
        if row.get("key") == key:
            return row
    raise MissingConfig(f"OCPP config key {key} is not in config/ocpp_config_keys.json")


@value("cfg_test_value")
def cfg_test_value(ctx: Any, key: Any) -> str:
    return str(_ocpp_key(str(key)).get("test_value", ""))


@value("cfg_expected_status")
def cfg_expected_status(ctx: Any, key: Any) -> str:
    return str(_ocpp_key(str(key)).get("expected_status", "Accepted"))


# ----------------------------------------------------------------------------- state values
@value("uart_state", bare=True)
def uart_state(ctx: Any) -> str:
    st = ctx.drv("uart").parser.uart_state
    if st is None:
        raise NotMeasured("no 'Gun PWM State ->' line seen yet")
    return st


@value("alarms_raised_this_run", bare=True)
def alarms_raised(ctx: Any) -> list[str]:
    trig = ctx.vars.get("_trigger_alarms")
    if trig is not None:
        return list(trig)
    return list(dict.fromkeys(ctx.run.alarms_run))


@prop("ev.state")
def ev_state(ctx: Any) -> str:
    return str(ctx.drv("ev").state)


@prop("uart.state")
def uart_state_prop(ctx: Any) -> Any:
    series = ctx.vars.get("uart.live")
    if isinstance(series, list) and series:
        return series
    return uart_state(ctx)


@prop("ble.state")
def ble_state_prop(ctx: Any) -> Any:
    series = ctx.vars.get("ble.state_series")
    if isinstance(series, list) and series:
        return series
    return ctx.drv("ble").read("cp_state")


@prop("prog.exit_code")
def prog_exit(ctx: Any) -> Any:
    codes = ctx.vars.get("_prog_codes")
    if not codes:
        raise NotMeasured("the programmer was not run")
    return max(codes, key=lambda c: abs(c))


@prop("prog.verified")
def prog_verified(ctx: Any) -> bool:
    return bool(ctx.drv("prog").verified)


@prop("csms.url")
def csms_url(ctx: Any) -> str:
    return ctx.drv("csms").server.url


@prop("csms.upload_url")
def csms_upload(ctx: Any) -> str:
    return ctx.drv("csms").server.upload_url


@value("csms.http")
def csms_http(ctx: Any, path: Any) -> str:
    p = paths.resolve(str(path))
    if p is None or not p.exists():
        raise MissingConfig(f"firmware file not found: {path}")
    return ctx.drv("csms").server.serve_file(p)


@value("sym")
def sym(ctx: Any, name: Any) -> Symbol:
    return Symbol(str(name))
