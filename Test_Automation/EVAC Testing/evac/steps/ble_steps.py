"""BLE steps. Items are logical names from config/ble_items.json (serial_no, calibration,
live_current...) or command ids from the Bluetooth module's list ('0x1D')."""
from __future__ import annotations

import logging
import ast
from typing import Any
from urllib.parse import urlparse

from .. import ble_items
from ..core.errors import MissingConfig, NotMeasured, StepFailed
from ..core.registry import step
from ..expr import Arg
from ..util import as_number

log = logging.getLogger(__name__)

PROVISIONING = {"serial_no", "mac", "calibration"}      # deliberately written: never auto-restored
#: the charger's OCPP server address. Restoring it after each test (config.restore) sent the charger back
#: to its own CSMS between OCPP tests, so the next test's mock CSMS never saw it: it is kept for the run
#: and restored when the run ends.
OCPP_TARGET = ("ocpp_url", "ocpp_server", "ocpp_port", "ocpp_path")


def item_of(ctx: Any, arg: Arg) -> str:
    """The item an argument names: a bare name, a string, or cmd('0x..')."""
    if isinstance(arg.node, ast.Call):
        return str(arg.value(ctx))
    return arg.text


def _ble(ctx: Any) -> Any:
    return ctx.drv("ble")


def _backup(ctx: Any, item: str) -> None:
    """Remember the original value of a setting the first time a test changes it (config.restore)."""
    if item in PROVISIONING or item in ctx.run.config_backup:
        return
    spec = ble_items.items_table(ctx.run.profile.get("ble_items")).get(item) or {}
    if spec.get("restore") is False:
        return
    try:
        ctx.run.config_backup[item] = _ble(ctx).read(item)
    except Exception as exc:
        ctx.note(f"could not read {item} before changing it ({exc}); it will not be restored")


def _backup_run(ctx: Any, item: str) -> None:
    """Remember the charger's own value of a run-level setting (restored when the run ends)."""
    backup = ctx.run.run_config_backup
    if item in backup:
        return
    try:
        backup[item] = _ble(ctx).read(item)
    except Exception as exc:
        ctx.note(f"could not read {item} before changing it ({exc}); it will not be restored after the run")


@step("ble.read")
def ble_read(ctx: Any, var: Arg, item: Arg) -> None:
    """ble.read(var, item): read a value over BLE (resp_time = the reply time)."""
    name = item_of(ctx, item)
    drv = _ble(ctx)
    value = drv.read(name)
    ctx.vars["resp_time"] = round(float(getattr(drv, "last_resp_s", 0.0)), 4)
    ctx.set(var, value)
    _, key = var.target(ctx)
    if key is not None:
        snap = ctx.vars.setdefault("_snap_ble", {})
        try:
            snap[key] = {"power": drv.read("live_power") if name == "live_current" else None}
        except Exception:
            snap[key] = {}


SNAPSHOT_ITEMS = ["serial_no", "mac", "calibration", "user_config"]


@step("ble.snapshot")
def ble_snapshot(ctx: Any, var: Arg) -> None:
    """ble.snapshot(var): identity, calibration and user settings in one dict (cfg.snapshot_items
    overrides the list). Items without a BLE command are left out and noted."""
    drv = _ble(ctx)
    names = ctx.run.cfg.get("snapshot_items") or SNAPSHOT_ITEMS
    snap: dict[str, Any] = {}
    for name in names:
        try:
            snap[str(name)] = drv.read(str(name))
        except MissingConfig as exc:
            ctx.note(f"snapshot: {exc}")
    if not snap:
        raise NotMeasured("no snapshot item could be read")
    ctx.set(var, snap)


@step("ble.write")
def ble_write(ctx: Any, item: Arg, value: Arg) -> None:
    """ble.write(item, value): write a setting (the original comes back at cleanup)."""
    name = item_of(ctx, item)
    v = value.value(ctx)
    _backup(ctx, name)
    _ble(ctx).write(name, v)


@step("ble.set_bit")
def ble_set_bit(ctx: Any, item: Arg, bit: Arg) -> None:
    """ble.set_bit(alarm_enable_mask, 14): set one bit of a 64-bit mask (restored at cleanup)."""
    name = item_of(ctx, item)
    b = int(as_number(bit.value(ctx)))
    _backup(ctx, name)
    drv = _ble(ctx)
    word = int(drv.read(name))
    if not word >> b & 1:
        drv.write(name, word | (1 << b))


@step("ble.cmd")
def ble_cmd(ctx: Any, item: Arg) -> None:
    """ble.cmd(action): factory_reset, relay_on, relay_off, rms_enable, start_stop..."""
    name = item.text
    if name in ("factory_reset", "soft_reset"):
        ctx.run.expect_outage(float(ctx.param("boot_wait_s", 60)) + 30)
        if ctx.has("uart"):
            ctx.uart_mark = ctx.drv("uart").parser.mark
    before = None
    if name in ("start", "stop") and ctx.vars.get("_sync_on"):
        try:
            before = _ble(ctx).read("charger_state")
        except Exception:
            before = None
    _ble(ctx).action(name)
    if name in ("start", "stop"):
        # TC_02: the next snapshot waits for the charger to act on the command (see net_steps.settle)
        ctx.vars["_settle"] = {"cmd": name, "t": ctx.now(), "ble_before": before}
    if name == "rms_enable":
        ctx.run.config_backup.setdefault("rms_enable", 0)


@step("ble.connect")
def ble_connect(ctx: Any) -> None:
    _ble(ctx).connect()


@step("ble.disconnect")
def ble_disconnect(ctx: Any) -> None:
    ctx.run.expect_outage(5)
    _ble(ctx).disconnect()


@step("ble.reboot")
def ble_reboot(ctx: Any, wait_s: Arg | None = None) -> None:
    """ble.reboot(wait s): restart the charger with the BLE soft reset (0x3B, 10 AC 3B 01 01 00 00 00;
    never the factory reset) and wait until BLE answers again (and the UART shows the application
    start when the UART is connected). TC_02 starts with it, so every run begins from a fresh boot."""
    back_s = float(as_number(wait_s.value(ctx))) if wait_s is not None else 180.0
    ctx.run.expect_outage(back_s + 60)
    if ctx.has("uart"):
        ctx.uart_mark = ctx.drv("uart").parser.mark
    t0 = ctx.now()
    _ble(ctx).action("soft_reset")
    ctx.log("charger reboot: BLE soft reset (0x3B) sent; waiting for it to come back")
    if ctx.has("uart"):
        p = ctx.drv("uart").parser
        rx = p.patterns.get("main_app")
        if rx is not None:
            try:
                p.wait_for(rx, ctx.uart_mark, back_s, stop=ctx.cancel, check=ctx.check)
            except Exception as exc:
                ctx.note(f"charger reboot: no application start in the UART log within {back_s:g} s ({exc})")
    if not _ble(ctx).wait_back(back_s):
        raise StepFailed(f"the charger did not answer over BLE within {back_s:g} s after the soft reset")
    ctx.log(f"charger reboot: back after {ctx.now() - t0:.0f} s")


@step("ble.reconnect")
def ble_reconnect(ctx: Any) -> None:
    """Reconnect, waiting for the charger to (re)boot if needed."""
    drv = _ble(ctx)
    try:
        drv.disconnect()
    except Exception:
        log.debug("disconnect before a reboot: the link may already be down", exc_info=True)  # reviewed
    last: Exception | None = None
    end = ctx.now() + float(ctx.param("boot_wait_s", 60)) + 30
    while ctx.now() < end:
        try:
            drv.connect()
            return
        except Exception as exc:          # LinkError while the charger boots
            last = exc
            ctx.sleep(2.0)
    raise StepFailed(f"BLE reconnect failed: {last}")


@step("ble.set_current")
def ble_set_current(ctx: Any, amps: Arg) -> None:
    """ble.set_current(A): the charger's current limit (dynamic, not stored in EEPROM)."""
    a = float(as_number(amps.value(ctx)))
    _backup(ctx, "set_current")
    _ble(ctx).write("set_current", a)
    ctx.vars["_setpoint"] = a
    ctx.vars["_setpoint_t"] = ctx.now()
    ctx.vars.setdefault("_setpoints", []).append((ctx.now(), a))


@step("ble.scan")
def ble_scan(ctx: Any, var: Arg, name: Arg) -> None:
    """ble.scan(var, name): seconds until the charger is found advertising."""
    drv = _ble(ctx)
    try:
        drv.disconnect()
    except Exception:
        log.debug("disconnect before a reboot: the link may already be down", exc_info=True)  # reviewed
    adv = str(name.value(ctx)) if name.string is None else name.text
    t = drv.scan(adv, float(ctx.param("ble_scan_timeout_s", 30)))
    if t is None:
        raise StepFailed(f"'{adv}' was not found")
    ctx.set(var, t)


@step("ble.write_raw")
def ble_write_raw(ctx: Any, item: Arg, payloads: Arg) -> None:
    """ble.write_raw(cmd, fuzz_set): send invalid data; the original value is restored afterwards."""
    name = item_of(ctx, item)
    data = payloads.value(ctx)
    drv = _ble(ctx)
    try:
        orig = drv.read(name)
    except Exception as exc:
        raise NotMeasured(f"cannot read {name} before fuzzing: {exc}") from None
    results = drv.write_raw(name, list(data))
    try:
        after = drv.read(name)
    except Exception:
        after = None
    from .common import deep_eq
    changed = after is not None and not deep_eq(after, orig)
    for r in results:
        r["value_changed"] = changed
    if changed:
        try:
            drv.write(name, orig)
        except Exception as exc:
            ctx.note(f"could not restore {name} to {orig}: {exc}")
    ctx.vars["_fuzz"] = results
    ctx.vars["_fuzz_orig"] = orig


@step("ble.set_ocpp_url")
def ble_set_ocpp_url(ctx: Any, url: Arg) -> None:
    """ble.set_ocpp_url(csms.url): point the charger at the mock CSMS."""
    point_ocpp(ctx, str(url.value(ctx)))


def point_ocpp(ctx: Any, u: str) -> None:
    """Point the charger at OCPP server u, unless it already points there in this run."""
    if ctx.run.ocpp_pointed_url == u:
        ctx.log(f"the charger already points at {u}")
        return
    drv = _ble(ctx)
    ctx.run.ocpp_url_set = True
    if drv.simulated:
        _backup_run(ctx, "ocpp_url")
        drv.write("ocpp_url", u)
        ctx.run.ocpp_pointed_url = u
        return
    # D-64: 0x64 is a string (hostname allowed) whose prefix picks the scheme (wss:// = TLS),
    # 0x5E the port, 0x60 the handshake path.
    parsed = urlparse(u)
    host, port = parsed.hostname or "", parsed.port or (443 if parsed.scheme == "wss" else 80)
    if not host:
        raise MissingConfig(f"no server host in '{u}'")
    for item in ("ocpp_server", "ocpp_port", "ocpp_path"):
        _backup_run(ctx, item)
    # The charger being pointed at the mock CSMS is the one under test: allow its ID [B5-003].
    from .net_steps import _allow_charger, _try_read
    _allow_charger(ctx, _try_read(ctx, "ocpp_cpid"))
    drv.write("ocpp_server", f"{'wss' if parsed.scheme == 'wss' else 'ws'}://{host}")
    drv.write("ocpp_port", port)
    drv.write("ocpp_path", (parsed.path or "/").lstrip("/"))
    ctx.run.ocpp_pointed_url = u


@step("ble.set_ocpp_auth")
def ble_set_ocpp_auth(ctx: Any, password: Arg) -> None:
    """ble.set_ocpp_auth(password): the OCPP Basic-auth key (AuthorizationKey)."""
    pw = password.text if password.string is not None else str(password.value(ctx))
    ctx.vars["_ocpp_pw_set"] = pw
    _backup(ctx, "ocpp_auth_key")
    _ble(ctx).write("ocpp_auth_key", pw)


@step("ble.install_ca")
def ble_install_ca(ctx: Any, which: Arg) -> None:
    """ble.install_ca(test_ca): install the mock CSMS's test CA on the charger."""
    drv = _ble(ctx)
    if not drv.simulated:
        raise MissingConfig("no BLE command installs the OCPP CA (D-51): the charger takes it as the file CERT.TXT "
                            "through the FTP download path; install it that way, then run OCPP-03")
    pem = ctx.drv("csms").server.ca_pem(which.text)
    drv.write("ocpp_ca", pem)


@step("ble.set_wifi")
def ble_set_wifi(ctx: Any, ssid: Arg, password: Arg) -> None:
    """ble.set_wifi(ssid, password)."""
    s = str(ssid.value(ctx)) if ssid.string is None else ssid.text
    pw = password.text if password.string is not None or password.ident == "wrong" else str(password.value(ctx))
    drv = _ble(ctx)
    drv.write("wifi_ssid", s)
    drv.write("wifi_password", pw)
    ctx.vars["_wifi_set_t"] = ctx.now()
    ctx.vars["_wifi_pw_wrong"] = password.ident == "wrong"
    if ctx.has("uart"):
        ctx.uart_mark = ctx.drv("uart").parser.mark


@step("ble.set_eth")
def ble_set_eth(ctx: Any, mode: Arg, ip: Arg | None = None) -> None:
    """ble.set_eth(dhcp | static, ip)."""
    drv = _ble(ctx)
    m = mode.text
    _backup(ctx, "ip_mode")
    drv.write("ip_mode", m if drv.simulated else (0 if m == "dhcp" else 1))
    if ip is not None:
        addr = str(ip.value(ctx))
        drv.write("ip_addr", addr if drv.simulated else int.from_bytes(bytes(int(x) for x in addr.split(".")), "big"))
        ctx.vars["_static_ip"] = addr
    ctx.vars["_eth_set_t"] = ctx.now()
    if ctx.has("uart"):
        ctx.uart_mark = ctx.drv("uart").parser.mark


@step("ble.fota")
def ble_fota(ctx: Any, path: Arg, drop_link_at: Arg | None = None, background: Arg | None = None,
             bad_crc: Arg | None = None) -> None:
    """ble.fota(file, drop_link_at=50pct, background=true, bad_crc=true): firmware update over BLE.
    bad_crc sends the image with a wrong CRC-32 in the header: the charger must answer EE EE and
    keep its firmware (a corrupt image with a matching CRC would be flashed, see F3)."""
    from .. import paths
    p = str(path.value(ctx))
    full = paths.resolve(p)
    if full is None or not full.exists():
        raise MissingConfig(f"firmware file not found: {p}")
    drop = float(as_number(drop_link_at.value(ctx))) if drop_link_at is not None else None
    bg = bool(background.value(ctx)) if background is not None else False
    bad = bool(bad_crc.value(ctx)) if bad_crc is not None else False
    if ctx.has("uart"):
        ctx.uart_mark = ctx.drv("uart").parser.mark
    ctx.run.expect_outage(600)
    res = _ble(ctx).fota(str(full), drop_link_at=drop, background=bg, bad_crc=bad)
    ctx.vars.setdefault("_fota", []).append({"file": p, "drop_link_at": drop, "bad_crc": bad, **res})
