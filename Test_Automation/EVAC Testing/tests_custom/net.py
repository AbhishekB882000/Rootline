"""Network, RMS and FOTA tests (NET)."""
from __future__ import annotations

import logging
from typing import Any

from evac.core.errors import NotMeasured, StepFailed
from evac.core.registry import judge, step
from evac.expr import Arg
from evac.steps.common import J, as_list, val
from evac.steps.values import version_of
from evac.util import as_number

log = logging.getLogger(__name__)


@step("expect_fail")
def expect_fail(ctx: Any) -> None:
    """After a wrong Wi-Fi password: the connection must fail (and must not report connected)."""
    p = ctx.drv("uart").parser
    since = ctx.uart_mark if ctx.uart_mark is not None else p.mark
    window = float(ctx.limit("wifi_connect_max_s")) * 2
    fail_rx, ok_rx = p.patterns.get("wifi_failed"), p.patterns.get("wifi_connected")
    hit = p.wait_for(fail_rx, since, window, stop=ctx.cancel, check=ctx.check) if fail_rx is not None else None
    connected = ok_rx is not None and p.search(ok_rx, since) is not None
    ctx.vars["wrong_pw_failed"] = bool(hit is not None and not connected) or (hit is None and not connected)


@step("wait_progress")
def wait_progress(ctx: Any, pct: Arg) -> None:
    """wait_progress(50): wait until the background FOTA reaches this percentage."""
    want = float(as_number(pct.value(ctx)))
    drv = ctx.drv("ble")
    p = ctx.drv("uart").parser if ctx.has("uart") else None

    def reached() -> bool:
        try:
            st = drv.fota_status()
            if float(st.get("progress", 0)) >= want:
                return True
        except Exception:
            log.debug("status read failed: it is polled again until the timeout", exc_info=True)  # reviewed
        if p is not None:
            v = p.state.get("fota_progress")
            return v is not None and float(v) >= want
        return False
    if not ctx.wait_until(reached, float(ctx.param("fota_wait_s", 1800)), 1.0):
        raise StepFailed(f"FOTA did not reach {want:g} %")


@judge("static_ip_applied")
def static_ip_applied(ctx: Any) -> Any:
    ip = ctx.vars.get("_static_ip")
    if not ip:
        raise NotMeasured("no static IP was set")
    p = ctx.drv("uart").parser
    rx = p.patterns.get("eth_ip")
    since = ctx.uart_mark or 0
    hit = p.wait_for(rx, since, float(ctx.limit("eth_dhcp_max_s")) * 2, stop=ctx.cancel, check=ctx.check) if rx else None
    got = hit[0].group(1) if hit else None
    return J(got == ip, got, f"= {ip}")


def _fota(ctx: Any, key: str = "_fota") -> list[dict[str, Any]]:
    rows = ctx.vars.get(key)
    if not rows:
        raise NotMeasured("no firmware update ran")
    return rows


def _is_corrupt(ctx: Any, row: dict[str, Any]) -> bool:
    """The refusal attempt: a wrong header CRC (BLE), the truncated image (FTP / RMS), or the old
    fw_corrupt file."""
    cfg = ctx.run.cfg
    return bool(row.get("bad_crc")) or str(row.get("file")) in {str(cfg.get("fw_corrupt")), str(cfg.get("fw_short_url"))}


def _good_version(ctx: Any) -> str:
    """Firmware D-44: the version is compiled in, so it comes from cfg.fw_good_version."""
    v = ctx.run.cfg.get("fw_good_version")
    return str(v) if v else version_of(ctx, ctx.cfg("fw_good"))


@judge("corrupt_refused")
def corrupt_refused(ctx: Any) -> Any:
    rows = _fota(ctx, "_rms_fota" if ctx.vars.get("_rms_fota") else "_fota")
    corrupt = [r for r in rows if _is_corrupt(ctx, r)]
    if not corrupt:
        raise NotMeasured("the corrupt image was not sent")
    res = corrupt[-1].get("result")
    ok = res == "refused"
    if not ok and ctx.has("ble") and ctx.run.flags.get("ble"):
        try:
            ok = str(ctx.drv("ble").read("fw_version")) == _good_version(ctx)
        except Exception:
            ok = False
    return J(ok, res, "refused (firmware unchanged)")


@judge("good_installed")
def good_installed(ctx: Any) -> Any:
    rows = _fota(ctx, "_rms_fota")
    good = [r for r in rows if not _is_corrupt(ctx, r)]
    if not good:
        raise NotMeasured("the good image was not sent")
    want = _good_version(ctx)
    got = None
    if ctx.has("ble") and ctx.run.flags.get("ble"):
        try:
            got = ctx.drv("ble").read("fw_version")
        except Exception:
            got = None
    if got is None and ctx.has("uart"):
        got = ctx.drv("uart").parser.state.get("sw_version")
    return J(str(got) == want, got, f"= {want}", f"RMS result {good[-1].get('result')}")


@judge("recovered_after_drop")
def recovered_after_drop(ctx: Any) -> Any:
    rows = [r for r in _fota(ctx) if r.get("drop_link_at") is not None]
    if not rows:
        raise NotMeasured("the link-drop update was not run")
    r = rows[-1]
    # Firmware D-83: a dropped link aborts the transfer (no data 10 s -> EE AA, 60 s stall -> Available),
    # the old firmware keeps running; 'recovered' = a fresh update then completes.
    ok = r.get("result") == "installed" and (r.get("recovered") or not r.get("dropped"))
    return J(bool(ok), {"result": r.get("result"), "dropped": r.get("dropped"), "recovered": r.get("recovered")},
             "after the link drop, a new update completes")


@judge("boots_valid_fw")
def boots_valid_fw(ctx: Any) -> Any:
    p = ctx.drv("uart").parser
    since = ctx.uart_mark or 0
    rx = p.patterns.get("sw_version")
    hit = p.search(rx, since) if rx else None
    if hit is None:
        hit = p.search(rx, 0) if rx else None
    if hit is None:
        raise NotMeasured("no software version was printed after the power returned")
    v = hit[0].group(1)
    allowed = {_good_version(ctx)}
    old = (ctx.vars.get("_fota") or [{}])[0].get("old_version") or ctx.run.cfg.get("expected_fw")
    if old:
        allowed.add(str(old))
    return J(v in allowed, v, f"in {sorted(allowed)}")


@judge("order_eq")
def order_eq(ctx: Any, want: Arg) -> Any:
    """After disabling interfaces in priority order, the charger moved to the next one each time."""
    order = ctx.vars.get("_iface_order")
    flags = ctx.run.flags
    have = {"ethernet": flags.get("ethernet"), "wifi": flags.get("wifi"), "lte": flags.get("lte")}
    priority = [str(x) for x in as_list(val(ctx, want)) if have.get(str(x))]
    if not order:
        raise NotMeasured("the interface used after each failover was not recorded")
    expected = priority[1: len(order) + 1]
    return J(order == expected, order, f"= {expected}")


BEARERS = {"eth0": "ethernet", "wifi0": "wifi", "ppp0(gsm)": "lte", "ppp0": "lte", "none": ""}


@step("note_interface")
def note_interface(ctx: Any) -> None:
    """Record which interface the charger uses now. Sim: known. Bench: the last
    'NetworkArbiter: active bearer <old> -> <new>' line (D-31)."""
    w = ctx.world
    if w is not None:
        w.update()
        ctx.vars.setdefault("_iface_order", []).append(w.active_interface())
        return
    p = ctx.drv("uart").parser
    rx = p.patterns.get("net_bearer")
    hit = p.search(rx, ctx.meta.get("test_mark", 0), last=True) if rx is not None else None
    if hit is None:
        ctx.note("no 'NetworkArbiter: active bearer' line in this test (the FC41D Wi-Fi module is not in the arbiter)")
        return
    ctx.vars.setdefault("_iface_order", []).append(BEARERS.get(hit[0].group(2), hit[0].group(2)))
