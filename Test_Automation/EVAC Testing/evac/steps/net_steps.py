"""TC_02: the charger online on BLE, OCPP and RMS at once, and the data compared across them.

Two network modes (cfg.net_mode):

* ``wifi`` (default)  the charger joins this PC's mobile hotspot; OCPP goes to the mock CSMS on the
                      hotspot address; RMS goes to the internet through the hotspot (or the SIM).
* ``sim``             the charger stays on its SIM (no hotspot, its Wi-Fi is not touched); the mock
                      CSMS gets a public address (cfg.ocpp_public_url, else a Cloudflare quick tunnel)
                      and OCPP and RMS both go over cellular.

Flow (each is one catalogue step):

* ``net.prepare``       wifi: ``net.hotspot_on`` (PC mobile hotspot on, profile SSID / passphrase / band,
                        else the PC's own; the mock CSMS advertises the hotspot address).
                        sim: the mock CSMS's public address (tunnel or cfg.ocpp_public_url)
* ``net.identify``      serial, RMS client ID (serial|MAC), firmware, bootloader, rated current over BLE
* ``rms.subscribe``     the PC subscribes to the charger's RMS topics (client ID from BLE)
* ``csms.start(ws)``    (existing) the mock CSMS; points OCPP server / port / path over BLE
* ``net.configure``     Wi-Fi SSID + password (the hotspot's), CPID, RMS broker URL + port, RMS enable,
                        each read back
* ``rms.install_certs`` the three RMS certificates over BLE (key, client cert, root CA last: reboot)
* ``net.wait_online``   Wi-Fi, then OCPP (BootNotification; triggered if the charger reconnects without one) and RMS (packets, sysinfo, cfg); times kept
* ``sync.begin``        from here every ``scope.cp_capture`` also takes a BLE / OCPP / RMS snapshot
* ``use(TC_01_...)``    the TC_01 sequence, unchanged
* ``sync.compare``      build the comparison (evac.sync), write sync.json, record every gap

The collected data lives in ``ctx.vars['_sync']``; the comparison is pure (evac.sync.build)."""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

from .. import netmode, sync as syncmod
from ..core.errors import EvacError, LinkError, MissingConfig
from ..core.registry import step
from ..expr import Arg
from ..util import as_number, atomic_write_text

log = logging.getLogger(__name__)

SNAP_ITEMS = ("charger_state", "cp_state", "duty", "live_voltage", "live_current", "total_energy",
              "session_energy", "alarms")


def _sync(ctx: Any) -> dict[str, Any]:
    return ctx.vars.setdefault("_sync", {"ref": {}, "ble": {}, "config": [], "connect": [], "snaps": [],
                                         "hotspot": {}, "certs": []})


def _try_read(ctx: Any, item: str) -> Any:
    try:
        return ctx.drv("ble").read(item)
    except Exception as exc:
        ctx.note(f"BLE {item} could not be read: {exc}")
        return None


def _seconds(ctx: Any, arg: Arg | None, default: float) -> float:
    return float(as_number(arg.value(ctx))) if arg is not None else default


def net_mode(ctx: Any) -> str:
    """cfg.net_mode: 'wifi' (PC hotspot, the default) or 'sim' (the charger on its SIM only)."""
    return netmode.net_mode(ctx.run.cfg)


def _other_link(ctx: Any) -> str:
    """The BLE link item of the network NOT under test: never read in this run."""
    return netmode.LINK_ITEMS[netmode.other(net_mode(ctx))][0]


def _allow_charger(ctx: Any, *ids: Any) -> None:
    """Only the charger under test may connect to the mock CSMS: add its serial / charge point ID [B5-003]."""
    if ctx.has("csms"):
        srv = getattr(ctx.drv("csms"), "server", None)
        if srv is not None and srv.allowed_ids is not None:
            srv.allow(*ids)


# ----------------------------------------------------------------------------- network mode
@step("net.prepare")
def net_prepare(ctx: Any) -> None:
    """net.prepare: cfg.net_mode wifi -> net.hotspot_on; sim -> give the mock CSMS a public address
    (cfg.ocpp_public_url, else a Cloudflare quick tunnel) so the charger reaches it over its SIM."""
    s = _sync(ctx)
    mode = net_mode(ctx)
    s["network"] = {"mode": mode}
    if mode == "wifi":
        net_hotspot_on(ctx)
        return
    if not ctx.has("csms"):
        ctx.log("net_mode sim: no CSMS instrument; OCPP is not checked")
        return
    csms = ctx.drv("csms")
    if getattr(csms, "simulated", False):
        ctx.log(f"net_mode sim (simulated): the charger uses its SIM; mock CSMS {csms.server.url if csms.server else ''}")
        s["network"].update(ocpp_url=csms.server.url if csms.server else "", via="simulated")
        return
    url = str(ctx.run.cfg.get("ocpp_public_url") or "").strip()
    if url:
        from urllib.parse import urlparse
        u = urlparse(url)
        if u.scheme not in ("ws", "wss") or not u.hostname:
            raise MissingConfig(f"cfg.ocpp_public_url '{url}' is not a ws:// or wss:// address")
        if not u.path.strip("/"):
            url = url.rstrip("/") + "/ocpp"
        csms.advertise(url)
        via = "cfg.ocpp_public_url"
    else:
        ctx.log(f"net_mode sim: starting a Cloudflare quick tunnel to the mock CSMS (port {csms.port})")
        url = csms.open_tunnel()
        via = "Cloudflare quick tunnel"
    if len(url.split("/")[2]) + 6 > 64:
        ctx.note(f"the OCPP server '{url}' is longer than 0x64 holds (64 characters with 'wss://')")
    s["network"].update(ocpp_url=url, via=via)
    s["ref"]["ocpp_host"] = urlparse_host(url)
    ctx.log(f"net_mode sim: the charger stays on its SIM; OCPP goes to {url} ({via}) -> mock CSMS on this PC "
            f"port {csms.port}")


def urlparse_host(url: str) -> str:
    from urllib.parse import urlparse
    return urlparse(url).hostname or ""


# ----------------------------------------------------------------------------- hotspot
@step("net.hotspot_on")
def net_hotspot_on(ctx: Any) -> None:
    """net.hotspot_on: turn the PC's mobile hotspot on (cfg.hotspot_ssid / hotspot_password /
    hotspot_band when set, otherwise the PC's own settings); the mock CSMS advertises its address."""
    if net_mode(ctx) == "sim":
        ctx.log("net_mode sim: the PC hotspot is not used (Wi-Fi is skipped in this run)")
        return
    cfg = ctx.run.cfg
    st = ctx.drv("net").start(str(cfg.get("hotspot_ssid") or ""), str(cfg.get("hotspot_password") or ""),
                              str(cfg.get("hotspot_band") or ""))
    if not st.get("ssid") or not st.get("password"):
        raise EvacError("PC hotspot: no SSID or passphrase to give the charger",
                        cause="The profile sets no hotspot SSID / passphrase and Windows returned none.",
                        fix="Set cfg.hotspot_ssid and cfg.hotspot_password (Configure > Run settings), or set them "
                            "once in Settings > Network & internet > Mobile hotspot.")
    s = _sync(ctx)
    s["hotspot"] = {k: st.get(k) for k in ("ssid", "band", "ip", "uplink", "state")}
    ctx.vars["_hotspot_pw"] = st["password"]
    s["ref"]["ocpp_host"] = st["ip"]
    if ctx.has("csms") and not getattr(ctx.drv("csms"), "simulated", False):
        csms = ctx.drv("csms")
        csms.settings["public_host"] = st["ip"]
        if getattr(csms, "server", None) is not None:
            csms.server.public_host = st["ip"]
    ctx.log(f"PC hotspot on: SSID '{st['ssid']}', band {st.get('band') or '?'}, PC address {st['ip']}, "
            f"sharing '{st.get('uplink', '')}'")


# ----------------------------------------------------------------------------- identity
@step("net.identify")
def net_identify(ctx: Any) -> None:
    """net.identify: read the charger's identity over BLE (serial, RMS client ID, MAC, firmware,
    bootloader, rated current)."""
    s = _sync(ctx)
    ble = s["ble"]
    for item in ("serial_no", "client_id", "fw_version", "bl_version", "rated_current"):
        ble[item] = _try_read(ctx, item)
    cid = str(ble.get("client_id") or "")
    if "|" not in cid:
        raise EvacError(f"BLE: the RMS client ID could not be read (0xE1 returned {cid!r})",
                        cause="The charger did not answer 0xE1, or its serial number / MAC is empty, so the "
                              "RMS topics cannot be named.",
                        fix="Check the BLE log for the 0xE1 reply; write the system serial number over BLE (0x4B) if "
                            "it is empty, then run again.")
    serial, _, mac = cid.partition("|")
    ble["mac"] = mac
    s["ref"]["client_id"] = cid
    ctx.vars["client_id"] = cid
    ctx.log(f"charger {serial}, MAC {mac}, firmware {ble.get('fw_version')}, RMS client ID {cid}")
    _allow_charger(ctx, serial, ble.get("serial_no"))


@step("rms.subscribe")
def rms_subscribe(ctx: Any) -> None:
    """rms.subscribe: the PC subscribes to the charger's RMS topics (client ID read by net.identify)."""
    s = _sync(ctx)
    cid = str(s["ble"].get("client_id") or ctx.vars.get("client_id") or "")
    if "|" not in cid:
        raise MissingConfig("rms.subscribe needs the client ID: run net.identify first")
    s["rms_client_id"] = cid
    ctx.log(f"RMS: client ID {cid}; the PC starts listening on rms/+/ac/{cid}/# once the charger reports "
            "RMS connected (the charger logs in to the broker first)")


def _rms_listen(ctx: Any) -> bool:
    """Start the PC's RMS listener (after the charger is connected). True when it started."""
    s = _sync(ctx)
    if s.get("rms_subscribed"):
        return True
    cid = str(s.get("rms_client_id") or s["ble"].get("client_id") or "")
    if "|" not in cid:
        return False
    serial, _, mac = cid.partition("|")
    try:
        got = ctx.drv("rms").subscribe(serial, mac)
    except Exception as exc:
        ctx.note(f"RMS: the PC's listener did not start: {exc}")
        return False
    s["rms_subscribed"] = True
    drv = ctx.drv("rms")
    if hasattr(drv, "wait_ready") and not drv.wait_ready(20.0):
        ctx.note("RMS: MQTTX did not confirm the subscription within 20 s; requests may be lost")
    ctx.log(f"RMS: the charger is connected; the PC now listens on rms/+/ac/{got}/#")
    return True


# ---- RMS certificates: sent to a charger the first time only
CERT_STATE_KEY = "rms_certs_installed"


def _cert_fingerprint(files: dict[str, Any]) -> str:
    import hashlib
    h = hashlib.sha256()
    for key in ("key_path", "cert_path", "ca_path"):
        h.update(key.encode())
        h.update(open(files[key], "rb").read())
    return h.hexdigest()


def _cert_state() -> dict[str, Any]:
    """{client ID: {sha256, installed, files}}: config.json tools.EVAC.rms_certs_installed."""
    from rootline_common import config

    from .. import paths
    try:
        state = config.tool_settings(paths.CODE).get(CERT_STATE_KEY)
    except Exception:  # a damaged config.json: send the certificates again (logged)
        log.exception("could not read %s from config.json", CERT_STATE_KEY)
        return {}
    return state if isinstance(state, dict) else {}


def _cert_state_save(state: dict[str, Any]) -> None:
    from rootline_common import config

    from .. import paths
    settings = config.tool_settings(paths.CODE)
    settings[CERT_STATE_KEY] = state
    config.save_tool_settings(paths.CODE, settings)


# ----------------------------------------------------------------------------- configuration
def _write_check(ctx: Any, item: str, label: str, value: Any, secret: bool = False) -> dict[str, Any]:
    drv = ctx.drv("ble")
    row: dict[str, Any] = {"item": item, "label": label, "written": "***" if secret else value}
    try:
        drv.write(item, value)
    except Exception as exc:
        row.update(read=None, ok=False, error=str(exc))
        return row
    try:
        back = drv.read(item)
    except Exception as exc:
        row.update(read=None, ok=None, error=f"not read back: {exc}")
        return row
    same = str(back).strip() == str(value).strip()
    if not same:
        try:
            same = float(back) == float(value)
        except (TypeError, ValueError):
            pass
    row.update(read="***" if secret and same else back, ok=same)
    return row


def _read_retry(ctx: Any, item: str, wait_s: float) -> Any:
    """Read one item, reconnecting BLE while the charger is busy (it stalls BLE while it rejoins Wi-Fi)."""
    drv = ctx.drv("ble")
    end = time.monotonic() + wait_s
    while True:
        try:
            return drv.read(item)
        except Exception:
            if time.monotonic() >= end:
                raise
            time.sleep(3)


def _write_wifi(ctx: Any, ssid: str, password: str) -> list[dict[str, Any]]:
    """Wi-Fi last, password before SSID: after the SSID's last frame (0x63 sub 08) the charger rejoins
    Wi-Fi and its BLE can stall or drop for ~15 s (phone app log 2026-12-10). A lost echo on the SSID is
    not a failure: the values are read back once BLE answers again."""
    drv = ctx.drv("ble")
    rows: list[dict[str, Any]] = []
    for item, label, value, secret in (("wifi_password", "Wi-Fi password", password, True),
                                       ("wifi_ssid", "Wi-Fi SSID", ssid, False)):
        row: dict[str, Any] = {"item": item, "label": label, "written": "***" if secret else value}
        try:
            drv.write(item, value)
        except LinkError as exc:
            if item != "wifi_ssid":
                row.update(read=None, ok=False, error=str(exc))
            else:
                ctx.note(f"BLE went quiet after the Wi-Fi SSID (the charger rejoins Wi-Fi): {exc}")
        except Exception as exc:
            row.update(read=None, ok=False, error=str(exc))
        rows.append(row)
    for row, value, secret in ((rows[0], password, True), (rows[1], ssid, False)):
        if row.get("ok") is False:
            continue
        try:
            back = _read_retry(ctx, row["item"], 90.0)
        except Exception as exc:
            row.update(read=None, ok=None, error=f"not read back: {exc}")
            continue
        same = str(back).strip() == str(value).strip()
        row.update(read="***" if secret and same else back, ok=same)
    return rows


@step("net.configure")
def net_configure(ctx: Any) -> None:
    """net.configure: over BLE, set the charger's Wi-Fi to the PC hotspot, the OCPP charge point ID
    (cfg.ocpp_cpid, else the charger's own) and the RMS broker URL / port from the RMS instrument,
    then enable RMS. Every value is read back."""
    s = _sync(ctx)
    cfg = ctx.run.cfg
    sim = net_mode(ctx) == "sim"
    hs = s.get("hotspot") or {}
    if not sim and not hs.get("ssid"):
        raise MissingConfig("net.configure needs the hotspot: run net.prepare (net.hotspot_on) first")
    rows: list[dict[str, Any]] = []
    cpid = str(cfg.get("ocpp_cpid") or "").strip()
    if not cpid:
        cpid = str(_try_read(ctx, "ocpp_cpid") or "").strip() or str(s["ble"].get("serial_no") or "")
        ctx.note(f"cfg.ocpp_cpid is not set: the charge point ID stays '{cpid}'")
    _allow_charger(ctx, cpid)
    rows.append(_write_check(ctx, "ocpp_cpid", "OCPP charge point ID", cpid))
    rms_set = ctx.run.profile.get("instruments", {}).get("rms", {}) or {}
    url, port = str(rms_set.get("rms_url") or "").strip(), int(rms_set.get("rms_port") or 8883)
    if not url:
        raise EvacError("RMS broker URL is not set",
                        cause="The RMS instrument has no broker URL, so the charger cannot be pointed at RMS.",
                        fix="Configure > Instruments > RMS (MQTT): set Broker URL (production: charger-iot.spinrms.com) "
                            "and Port 8883, then Save.")
    rows.append(_write_check(ctx, "rms_url", "RMS broker URL", url))
    rows.append(_write_check(ctx, "rms_port", "RMS broker port", port))
    try:
        ctx.drv("ble").action("rms_enable")
        rows.append({"item": "rms_enable", "label": "RMS enable", "written": 1, "read": _try_read(ctx, "rms_enabled"), "ok": None})
        if rows[-1]["read"] is not None:
            rows[-1]["ok"] = bool(rows[-1]["read"])
    except Exception as exc:
        rows.append({"item": "rms_enable", "label": "RMS enable", "written": 1, "read": None, "ok": False, "error": str(exc)})
    if sim:
        ctx.log("net_mode sim: the charger's Wi-Fi settings are left as they are (it should use its SIM)")
    else:
        rows += _write_wifi(ctx, hs["ssid"], ctx.vars.get("_hotspot_pw") or "")
    s["config"] = rows
    s["ref"].update(ocpp_cpid=cpid, rms_url=url, rms_port=port, rms_enabled=True)
    bad = [r for r in rows if r.get("ok") is False]
    for r in bad:
        ctx.observe(f"{r['label']} was not stored: wrote '{r['written']}', read back '{r.get('read')}'"
                    + (f" ({r['error']})" if r.get("error") else ""),
                    "The charger rejected the BLE write, or the item is echo-only on this firmware, or the value "
                    "is too long for it.",
                    f"Check ble.log for the {r['item']} frames; correct the value (Configure) or report the item to firmware.")
    if any(r["item"] in ("wifi_ssid", "wifi_password") for r in bad):
        raise EvacError("the charger's Wi-Fi credentials could not be set over BLE",
                        cause="The SSID or password write (0x63 / 0x61) was rejected or not stored, so the charger "
                              "cannot join the PC hotspot.",
                        fix="Check ble.log for the 0x63 / 0x61 frames; an SSID and a password are each at most 32 "
                            "characters (8 frames of 4).")
    ctx.log("configured over BLE: " + ", ".join(f"{r['label']} {'OK' if r.get('ok') else 'NOT CONFIRMED' if r.get('ok') is None else 'FAILED'}"
                                                for r in rows))


# ----------------------------------------------------------------------------- certificates
@step("rms.install_certs")
def rms_install_certs(ctx: Any, wait_s: Arg | None = None) -> None:
    """rms.install_certs(reboot wait s): send the RMS client key, client certificate and root CA
    (the RMS instrument's files) over BLE; the root CA goes last and the charger reboots."""
    s = _sync(ctx)
    files = ctx.drv("rms").cert_files()
    ble = ctx.drv("ble")
    back_s = _seconds(ctx, wait_s, 180.0)
    cid = str(s.get("rms_client_id") or s["ble"].get("client_id") or "")
    fp = _cert_fingerprint(files)
    real = not getattr(ble, "simulated", False)
    force = str(ctx.run.cfg.get("rms_certs_reinstall") or "").strip().lower() in ("1", "true", "yes", "on")
    done = _cert_state().get(cid) if real and cid else None
    if done and done.get("sha256") == fp and not force:
        s["certs"].append({"label": "RMS certificates", "result": "skipped",
                           "file": ", ".join(p.name for p in files.values()),
                           "note": f"already installed on {cid} on {done.get('installed')}"})
        ctx.log(f"RMS certificates: already installed on {cid} ({done.get('installed')}), same files: not sent "
                "again (no reboot). Set cfg.rms_certs_reinstall to true to send them again.")
        return
    ctx.run.expect_outage(back_s + 120)
    for which, key, label in (("key", "key_path", "client key"), ("cert", "cert_path", "client certificate"),
                              ("ca", "ca_path", "root CA")):
        for attempt in (1, 2):
            res = ble.install_cert(which, str(files[key]))
            res["label"] = label
            res["attempt"] = attempt
            s["certs"].append(res)
            ctx.log(f"RMS {label} ({res.get('file')}, {res.get('bytes')} bytes): {res['result']}"
                    + (f" (attempt {attempt})" if attempt > 1 else ""))
            if res["result"] not in ("refused", "failed", "no_reply"):
                break
            if attempt == 1:
                # bench 2026-12-10: the charger reset by itself in the middle of the root CA (1280 of 1480
                # bytes stored, RSR=0, no fault message), leaving a partial file it then loads for TLS.
                # Wait for it to come back and send the whole file again.
                ctx.observe(f"The RMS {label} transfer stopped ({res['result']}: {res.get('error', '')}); "
                            "the charger may have reset during the transfer. Sent again.",
                            "The charger dropped the BLE link or reset while it stored the file (seen on the bench: a "
                            "reset at 1280 of 1480 bytes of the root CA, with the old file already deleted).",
                            "If the UART log shows a reboot (bootloader banner) during the transfer, report it to "
                            "firmware with the UART log: a partial certificate is left on the SD card until a "
                            "transfer completes.")
                if not ble.wait_back(back_s):
                    raise EvacError(f"BLE did not answer within {back_s:g} s after the RMS {label} transfer stopped",
                                    cause="The charger is still rebooting or busy, or it did not restart cleanly.",
                                    fix="Check the UART log for a reboot; power-cycle the charger if it is stuck, "
                                        "then run again (its certificate may be partial until a transfer completes).")
                continue
            causes = {"refused": "The charger answered EE EE: the CRC of the received file did not match (data lost "
                                 "on the way) and it deleted the file.",
                      "no_reply": "The charger did not confirm the file (no 24 24 24) after VERIFY.",
                      "failed": "The transfer stopped twice: the charger did not acknowledge a packet, refused the arm "
                                "frame (FF FF FF FF while charging), the BLE link dropped, or the charger reset "
                                "during the transfer."}
            raise EvacError(f"RMS {label} could not be installed over BLE ({res['result']}: {res.get('error', '')})".strip(),
                            cause=causes[res["result"]],
                            fix="Stop any charging session, keep the PC close to the charger, and run again; the BLE "
                                "log (ble.log) shows the last packet the charger acknowledged and the UART log any "
                                "reset. Until a transfer completes, the charger keeps a partial certificate and "
                                "cannot reach RMS.")
    # the root CA reboots the charger: wait for BLE to come back
    if not ble.wait_back(back_s):
        raise EvacError(f"BLE did not come back within {back_s:g} s after the certificates",
                        cause="The charger is still rebooting, or it did not restart cleanly after installing the root CA.",
                        fix="Check the UART log for the boot; power-cycle the charger if it is stuck, then run again.")
    s["certs_t"] = ctx.now()
    ctx.log("RMS certificates installed; the charger rebooted and BLE is back")
    if real and cid:
        from ..core.results import now_iso
        state = _cert_state()
        state[cid] = {"sha256": fp, "installed": now_iso(),
                      "files": {k: str(v) for k, v in files.items()}}
        _cert_state_save(state)


# ----------------------------------------------------------------------------- online
def _connect_row(iface: str, label: str, ok: bool, t_s: float | None, detail: str = "", nature: str = "",
                 cause: str = "", fix: str = "") -> dict[str, Any]:
    return {"iface": iface, "label": label, "ok": ok, "t_s": None if t_s is None else round(t_s, 1), "detail": detail,
            "nature": nature, "cause": cause, "fix": fix}


def _wait_wifi(ctx: Any, wifi_s: Arg | None, t0: float, ble: Any, net: Any, rows: list[dict[str, Any]],
               seen: dict[str, Any]) -> None:
    """net_mode wifi: the charger joins the PC hotspot; a failure stops the test."""
    s = _sync(ctx)

    def wifi_up() -> bool:
        try:
            seen["ble"] = ble.read("wifi_status")
        except Exception:
            seen["ble"] = None
        if seen.get("ble") == 1:
            return True
        clients = net.clients()
        seen["clients"] = clients
        return bool(clients)

    ok = ctx.wait_until(wifi_up, _seconds(ctx, wifi_s, 120.0), poll_s=3.0)
    t_wifi = ctx.now() - t0
    hs = s.get("hotspot") or {}
    if not ok:
        rows.append(_connect_row("wifi", "Wi-Fi (charger to PC hotspot)", False, None))
        raise EvacError(f"the charger did not join the PC hotspot '{hs.get('ssid')}' within {_seconds(ctx, wifi_s, 120.0):g} s",
                        cause="The charger cannot see or join the hotspot: the hotspot is on 5 GHz and the charger "
                              "has 2.4 GHz Wi-Fi only, the password was not stored, the PC is too far, or the charger "
                              "uses Ethernet / LTE first.",
                        fix="Set cfg.hotspot_band to 2.4 and run again; check the hotspot list in Settings > Mobile "
                            "hotspot; check the UART log for the Wi-Fi join lines.")
    clients = seen.get("clients") if "clients" in seen else net.clients()
    rows.append(_connect_row("wifi", "Wi-Fi (charger to PC hotspot)", True, t_wifi,
                             f"BLE Wi-Fi status {seen.get('ble')}, {len(clients or [])} hotspot client(s)"))
    s["ref"]["wifi_link"] = True



@step("net.wait_online")
def net_wait_online(ctx: Any, wifi_s: Arg | None = None, ocpp_s: Arg | None = None, rms_s: Arg | None = None) -> None:
    """net.wait_online(wifi s, ocpp s, rms s): wait for the charger on the hotspot, then on the mock
    CSMS (BootNotification) and on RMS (packets; sysinfo.conf and cfg.conf requested). A Wi-Fi
    failure stops the test; an OCPP or RMS failure is recorded and the sequence goes on."""
    s = _sync(ctx)
    t0 = float(s.get("certs_t") or ctx.now())
    ble = ctx.drv("ble")
    rows: list[dict[str, Any]] = []
    s["connect"] = rows

    sim = net_mode(ctx) == "sim"
    seen: dict[str, Any] = {}
    cell_pending = False
    if sim:
        # ---- cellular: 0x74 D7 (verified on the bench 2026-12-11), or OCPP reported over GSM (0x73 = 2)
        def cell_up() -> bool:
            for item, want in (("gsm_status", 1), ("ocpp_status", 2)):
                try:
                    seen[item] = ble.read(item)
                except Exception:
                    seen[item] = None
                if seen[item] == want:
                    return True
            return False
        ok_cell = ctx.wait_until(cell_up, _seconds(ctx, wifi_s, 120.0), poll_s=3.0)
        if ok_cell:
            rows.append(_connect_row("cell", "Cellular (charger SIM)", True, ctx.now() - t0,
                                     f"BLE GSM status {seen.get('gsm_status')}, OCPP status {seen.get('ocpp_status')}"))
        else:
            # decided after OCPP / RMS: if either comes up, the SIM link works and 0x74 D7 is what is wrong
            cell_pending = True
            ctx.note(f"BLE did not report the cellular link within {_seconds(ctx, wifi_s, 120.0):g} s "
                     f"(GSM status {seen.get('gsm_status')}); waiting for OCPP and RMS anyway")
        s["ref"]["cell_link"] = True
    else:
        _wait_wifi(ctx, wifi_s, t0, ble, ctx.drv("net"), rows, seen)

    # ---- OCPP
    srv = ctx.drv("csms").server if ctx.has("csms") else None
    since = 0

    # A charger that reconnects without rebooting (its OCPP server changed, the link came back) sends no
    # BootNotification: only StatusNotification / Heartbeat (bench 2026-12-11, SIM). Once it has talked
    # for TRIGGER_AFTER_S with no Boot, ask for one (sync compares the boot.* identity), once.
    TRIGGER_AFTER_S = 10.0
    trig: dict[str, Any] = {}

    def boot_seen() -> bool:
        return any(m["t"] >= t0 for m in srv.calls("BootNotification", since=since))

    def talked() -> list[dict[str, Any]]:
        return [m for m in srv.calls(None, since=since) if m["t"] >= t0]

    def ocpp_up() -> bool:
        if srv is None or not srv.connected:
            return False
        if boot_seen():
            return True
        heard = talked()
        if heard and "sent" not in trig and ctx.now() - heard[0]["t"] >= TRIGGER_AFTER_S:
            trig["sent"] = ctx.now()
            try:
                res = srv.send("TriggerMessage", {"requestedMessage": "BootNotification"}, timeout_s=10.0)
                trig["status"] = (res or {}).get("status")
            except Exception as exc:
                trig["status"] = f"{type(exc).__name__}: {exc}"
            ctx.log(f"OCPP connected without a BootNotification; TriggerMessage(BootNotification): {trig['status']}")
        return False

    ok_ocpp = bool(srv is not None) and ctx.wait_until(ocpp_up, _seconds(ctx, ocpp_s, 180.0), poll_s=1.0)
    url = getattr(srv, "url", "?") if srv else "?"
    no_boot = False
    if not ok_ocpp and srv is not None and srv.connected and talked():
        # it is online (it talks to the CSMS), only the Boot is missing: the boot.* rows of the comparison will be gaps
        ok_ocpp = no_boot = True
        ctx.note("OCPP is connected but the charger sent no BootNotification (not by itself, and not after "
                 f"TriggerMessage: {trig.get('status', 'not sent')}); the BootNotification identity is not compared")
    if ok_ocpp:
        how = ("no BootNotification (it sends other messages)" if no_boot else
               "BootNotification on TriggerMessage" if "sent" in trig else "BootNotification received")
        rows.append(_connect_row("ocpp", "OCPP (charger to mock CSMS)", True, ctx.now() - t0,
                                 f"connected as '{srv.cp_id}', {how}"))
    else:
        connected = bool(srv is not None and srv.connected)
        refusal = getattr(srv, "last_refusal", None) if not connected else None
        refused_note = (f" The mock CSMS refused the charger's connection {len(getattr(srv, 'refused', []) or [1])} "
                        f"time(s), last as '{refusal['cp']}': {refusal['reason']}." if refusal else "")
        rows.append(_connect_row(
            "ocpp", "OCPP (charger to mock CSMS)", False, None,
            "connected, no BootNotification" if connected else "no WebSocket connection",
            nature=f"The charger did not connect to the mock CSMS at {url} within {_seconds(ctx, ocpp_s, 180.0):g} s."
                   + refused_note,
            cause=(("The charger has no cellular data (no SIM data, no signal, APN), the public address does not "
                    "forward to this PC (tunnel stopped: tunnel.log; port forward wrong), the charger cannot open TLS "
                    "to it (wss: the server certificate is not trusted by the firmware), or the OCPP server / port / "
                    "path did not reach the charger.") if sim else
                   ("Windows Firewall blocks Python on the hotspot network (the hotspot is a Public network), the OCPP "
                    "server / port / path did not reach the charger, or the charger still uses another interface."))
                  if not connected else "The charger opened the WebSocket but sent no BootNotification.",
            fix=(("Check the UART log for the PPP link ('Link is up (ppp0)') and the WebSocket lines (TLS / DNS "
                  "errors); check tunnel.log in the run folder; check the OCPP rows of the configuration table. If "
                  "the firmware rejects the tunnel's TLS certificate, use cfg.ocpp_public_url with a ws:// port "
                  "forward instead.") if sim else
                 ("Allow Python (the EVAC .venv) through Windows Defender Firewall on Public networks for port "
                  f"{getattr(srv, 'port', 9000)}; check the OCPP rows of the configuration table and the UART log."))
                if not connected else "Check ocpp.jsonl and the UART log for the OCPP boot sequence."))
    s["ref"]["ocpp_link"] = ok_ocpp
    if ok_ocpp:
        # let OCPP settle before the session: right after connecting the charger sends its boot
        # statuses and any transactions it stored while offline (bench 2026-12-10: a stored
        # StartTransaction / StopTransaction pair arrived 1-2 s after BootNotification)
        sess = syncmod.load_map().get("session", {})
        quiet_s, quiet_max = float(sess.get("ocpp_quiet_s", 10)), float(sess.get("ocpp_quiet_max_s", 90))

        def ocpp_quiet() -> bool:
            ins = [m["t"] for m in srv.messages if m.get("dir") == "in"]
            return not ins or ctx.now() - max(ins) >= quiet_s
        if not ctx.wait_until(ocpp_quiet, quiet_max, poll_s=1.0):
            ctx.note(f"OCPP was still busy after {quiet_max:g} s; continuing")

    # ---- RMS
    rms = ctx.drv("rms")
    rms_wait = _seconds(ctx, rms_s, 180.0)

    def rms_up() -> bool:
        if rms.device_packets(since_t=t0):
            return True
        try:
            return ble.read("rms_online") == 1
        except Exception:
            return False

    ok_rms = ctx.wait_until(rms_up, rms_wait, poll_s=3.0)
    t_rms = ctx.now() - t0
    if ok_rms:
        _rms_listen(ctx)         # the charger is on the broker: now the PC listens
    if ok_rms and not rms.device_packets(since_t=t0):
        # BLE says online but nothing reached the PC yet: ask for a status packet
        req_t = ctx.now()
        _request(rms, "trig.stat")
        ok_rms = rms.wait_packet(None, req_t, 30.0) is not None
    replies = {}
    if ok_rms:
        reply_s = float(syncmod.load_map().get("session", {}).get("rms_reply_s", 15))
        for msg, reply, tries in (("sysinfo.req", "sysinfo.conf", 3), ("cfg.req", "cfg.conf", 2), ("trig.stat", "status", 1)):
            # the charger's own on-connect message counts (it is sent before the PC listens, so often missed)
            replies[reply] = rms.latest(reply) if reply != "status" else None
            for attempt in range(1, tries + 1):
                if replies[reply] is not None:
                    break
                req_t = ctx.now()
                _request(rms, msg)
                replies[reply] = rms.wait_packet(reply, req_t, reply_s)
                if replies[reply] is None and attempt < tries:
                    ctx.log(f"RMS: no {reply} within {reply_s:g} s after {msg}; asking again ({attempt + 1}/{tries})")
            if replies[reply] is None:
                ctx.note(f"RMS: no {reply} after {tries} request(s) of {msg}")
        rows.append(_connect_row("rms", "RMS (charger to MQTT broker)", True, t_rms,
                                 "replies: " + ", ".join(f"{k} {'yes' if v else 'no'}" for k, v in replies.items())))
    else:
        rms_on = _try_read(ctx, "rms_online")
        refused = [e for e in getattr(rms, "errors", []) if "quota" in e.lower() or "not authori" in e.lower()]
        if refused:
            # a test setup problem (EVAC's own login), not the charger's: the test becomes ERROR, not FAIL
            rows.append({**_connect_row(
                "rms", "RMS (charger to MQTT broker)", False, None,
                f"BLE RMS online = {rms_on}; the PC's MQTT client: {refused[-1]}",
                nature="The broker refused this PC's MQTT client, so EVAC could not see the charger's RMS packets "
                       f"(BLE says RMS online = {rms_on}).",
                cause="The PC and the charger log in with the same client certificate (instruments.rms cert_path / "
                      "key_path) and the broker allows one connection per certificate ('Quota exceeded'): whichever "
                      "connects first locks the other out.",
                fix="Give EVAC a monitoring certificate of its own (instruments.rms), different from the one "
                    "installed in the charger."), "setup": True})
            s["rms_refused"] = refused[-1]
        else:
            rows.append(_connect_row(
              "rms", "RMS (charger to MQTT broker)", False, None, f"BLE RMS online = {rms_on}",
              nature=f"No RMS packet from {rms.client_id} reached the broker within {rms_wait:g} s.",
              cause=("The charger cannot reach the broker (no cellular data, wrong broker URL / port), " if sim else
                     "The charger cannot reach the broker (no internet through the hotspot, wrong broker URL / port), ")
                    +
                    "the certificates were not accepted, or RMS is disabled.",
              fix="Check the PC has internet, the RMS rows of the configuration table, the certificate rows, and the "
                  "UART log lines starting 'MQTT'."))
    s["ref"]["rms_link"] = ok_rms
    s["rms_online"] = ok_rms
    if cell_pending:
        works = ok_ocpp or ok_rms
        rows.insert(0, _connect_row(
            "cell", "Cellular (charger SIM)", works, None,
            f"BLE GSM status {seen.get('gsm_status')}, OCPP status {seen.get('ocpp_status')}"
            + ("; the link works (OCPP / RMS online), so BLE 0x74 D7 does not report it" if works else ""),
            nature="" if works else "The charger did not come online over its SIM: BLE reports no cellular link and "
                                     "neither OCPP nor RMS connected.",
            cause="" if works else "No SIM data (SIM not inserted / not activated, no signal, APN), or the modem did "
                                   "not register.",
            fix="" if works else "Check the UART log for '+CREG' and 'Link is up (ppp0)'; check the SIM in a phone."))

    # ---- what BLE reports now (after the reboot: the stored values)
    for item in ("ocpp_status", "wifi_status", "gsm_status", "rms_online", "rms_enabled", "ocpp_server", "ocpp_port", "ocpp_path",
                 "ocpp_cpid", "rms_url", "rms_port"):
        if item != _other_link(ctx):
            s["ble"][item] = _try_read(ctx, item)
    if srv is not None:
        from urllib.parse import urlparse
        u = urlparse(srv.url)
        s["ref"].update(ocpp_host=u.hostname or srv.public_host, ocpp_port=u.port or (443 if u.scheme == "wss" else 80),
                        ocpp_path=(u.path or "/ocpp").strip("/"))
    ctx.log("online: " + "; ".join(f"{r['label']}: {'yes' if r['ok'] else 'NO'}"
                                    + (f" after {r['t_s']} s" if r.get('t_s') is not None else "") for r in rows))


def _request(rms: Any, msg: str) -> None:
    try:
        rms.request(msg, wait=False)
    except Exception:
        log.debug("fire-and-forget request: the step checks the answer", exc_info=True)  # reviewed


# ----------------------------------------------------------------------------- snapshots
@step("sync.begin")
def sync_begin(ctx: Any) -> None:
    """sync.begin: from now on every scope.cp_capture also takes a BLE / OCPP / RMS snapshot."""
    _sync(ctx)
    ctx.vars["_sync_on"] = True


def settle(ctx: Any) -> dict[str, Any] | None:
    """After a BLE start / stop: wait until the charger has acted on it before BLE, OCPP and RMS are
    read together, so all three report the same state. Done when the BLE charger state differs from
    before the command or OCPP sends a new StatusNotification, then 1 s more for the other interfaces;
    at most sync_map session.settle_max_s (8 s). Bench 2026-12-11: after the stop, BLE / OCPP still
    said Charging 0.1 s later and Finishing 1.8 s later, while the RMS reply already said Finishing."""
    pend = ctx.vars.pop("_settle", None)
    if not pend:
        return None
    cfg = syncmod.load_map().get("session", {})
    max_s = float(cfg.get("settle_max_s", 8.0))
    hold_s = float(cfg.get("finishing_hold_s", 5.0))
    srv = ctx.drv("csms").server if ctx.has("csms") else None
    t_cmd = pend["t"]

    def changed() -> tuple[str, bool] | None:
        """(what changed, is it Finishing) or None."""
        if srv is not None:
            new = [m for m in srv.messages if m.get("dir") == "in" and m.get("action") == "StatusNotification"
                   and m["t"] >= t_cmd and int((m.get("payload") or {}).get("connectorId") or 0) >= 1]
            if new:
                st = str(new[-1]["payload"].get("status"))
                return f"OCPP {st}", st == "Finishing"
        before = pend.get("ble_before")
        if before is not None:
            now = _try_read(ctx, "charger_state")
            if now is not None and now != before:
                return f"BLE {before} -> {now}", str(now).upper() == "FINISHING"
        return None

    end = t_cmd + max_s
    got = changed()
    while got is None and ctx.now() < end:
        ctx.sleep(0.5)
        got = changed()
    held = None
    if got is not None and got[1]:
        # Finishing (RMS 5) comes after a stop and holds ~5 s: compare the state after it (user, 2026-12-11)
        t_fin = ctx.now()
        end = t_fin + hold_s + 3.0
        while got is not None and got[1] and ctx.now() < end:
            ctx.sleep(0.5)
            got = changed()
        held = round(ctx.now() - t_fin, 1)
    if got is not None:
        ctx.sleep(1.0)
    took = round(ctx.now() - t_cmd, 1)
    res = {"cmd": pend["cmd"], "after_s": took, "by": got[0] if got else f"no change within {max_s:g} s"}
    if held is not None:
        res["finishing_s"] = held
    return res


def snapshot(ctx: Any, n: int, label: str, row: dict[str, Any]) -> None:
    """Called by scope.cp_capture after each capture while sync is on."""
    if not ctx.vars.get("_sync_on"):
        return
    s = _sync(ctx)
    settled = settle(ctx)
    # after the IO card changes the EV state, give every interface time to see it (user, 2026-12-11:
    # "data may come with some delay"): at least session.ev_settle_s after the change
    ev_t = float(getattr(ctx.run, "last_ev_change", 0.0) or 0.0)
    ev_settle = float(syncmod.load_map().get("session", {}).get("ev_settle_s", 3.0))
    if ev_t and ctx.now() < ev_t + ev_settle:
        ctx.sleep(ev_t + ev_settle - ctx.now())
    t = ctx.now()
    snap: dict[str, Any] = {"n": n, "label": label, "t": t, "rms_req_t": t, "settle": settled,
                            "changed_t": max(ev_t, (t - settled["after_s"]) if settled else 0.0),
                            "ref": {"ev_state": row.get("ev_state"),
                                    "scope_duty": row.get("duty") if row.get("pwm") else None,
                                    "scope_top": row.get("top"),
                                    "scope_base": row.get("base") if row.get("pwm") else None}}
    rms_on = bool(s.get("rms_subscribed") and s.get("rms_online") and ctx.has("rms"))
    if rms_on:
        _request(ctx.drv("rms"), "trig.stat")
    trig: threading.Thread | None = None
    if ctx.has("csms"):
        srv = ctx.drv("csms").server
        if srv is not None and srv.connected:
            def trigger() -> None:
                # TriggerMessage.conf comes first, then the message itself: wait for that (real time).
                # No reply = the charger's WebSocket is gone even if the server still shows it connected.
                for what in ("StatusNotification", "MeterValues"):
                    seq = srv.last_seq()
                    try:
                        res = srv.send("TriggerMessage", {"requestedMessage": what, "connectorId": 1}, timeout_s=5.0)
                    except Exception:
                        snap.setdefault("ocpp_trigger", "no_reply")
                        continue
                    snap["ocpp_trigger"] = "answered"
                    if (res or {}).get("status") not in (None, "Accepted"):
                        continue
                    end = time.monotonic() + 5.0
                    while time.monotonic() < end and not srv.calls(what, since=seq):
                        time.sleep(0.05)
            trig = threading.Thread(target=trigger, name="sync-ocpp-trigger", daemon=True)
            trig.start()
        else:
            snap["ocpp_trigger"] = "not_connected"
    ble: dict[str, Any] = {}
    for item in SNAP_ITEMS:
        ble[item] = _try_read(ctx, item)
    for item, key in (("live_voltage", "voltage_l1"), ("live_current", "current_l1")):
        v = ble.get(item)
        ble[key] = v[0] if isinstance(v, (list, tuple)) and v else v
    snap["ble"] = ble
    # the answers to this moment's requests, before the sequence moves on (so a later state's
    # message is never taken for this one)
    if trig is not None:
        trig.join(12.0)
    if rms_on:
        reply_s = float(syncmod.load_map().get("session", {}).get("rms_reply_s", 15))
        rms = ctx.drv("rms")
        if rms.wait_packet("status", snap["rms_req_t"], reply_s) is None:
            # the request can be lost: ask once more (the reply still belongs to this state)
            _request(rms, "trig.stat")
            if rms.wait_packet("status", snap["rms_req_t"], reply_s) is None:
                ctx.note(f"RMS: no status packet within {2 * reply_s:g} s of two trig.stat at capture {n}")
    snap["t_end"] = ctx.now()
    s["snaps"].append(snap)


# ----------------------------------------------------------------------------- compare
def _assemble(ctx: Any) -> dict[str, Any]:
    s = _sync(ctx)
    data: dict[str, Any] = {k: s.get(k) for k in ("ref", "ble", "config", "connect", "snaps", "hotspot", "network")}
    # events from the step log (TC_01's ble.cmd(start) / ble.cmd(stop))
    t_base = ctx.started
    ev: dict[str, Any] = {}
    for st in ctx.result.steps:
        if st.get("src") == "ble.cmd(start)" and st.get("ok"):
            ev["ble_start_t"] = t_base + st["t"]
        if st.get("src") == "ble.cmd(stop)" and st.get("ok"):
            ev["ble_stop_t"] = t_base + st["t"]
    # plug & play (cfg.session_mode): no start / stop command; the plug-in and the unplug are the
    # session start and stop (scope.wait_pwm(..., plug) / (..., unplug) mark them)
    ev["start_by"] = "BLE start"
    if ctx.vars.get("_session_mode") == "plug_and_play":
        ev["start_by"] = "plug-in"
        ev["ble_start_t"] = ctx.vars.get("_session_start_t")
        ev["ble_stop_t"] = ctx.vars.get("_session_stop_t")
    snaps = sorted(s.get("snaps") or [], key=lambda x: x["t"])
    if ev.get("ble_start_t") is not None:
        before = [x for x in snaps if x["t"] < ev["ble_start_t"]]
        if before:
            ev["ble_energy_at_start"] = (before[-1].get("ble") or {}).get("total_energy")
    if ev.get("ble_stop_t") is not None:
        after = [x for x in snaps if x["t"] > ev["ble_stop_t"]]
        if after:
            ev["ble_session_energy"] = (after[0].get("ble") or {}).get("session_energy")
    data["events"] = ev
    data["end"] = s.get("end") or {}
    srv = ctx.drv("csms").server if ctx.has("csms") else None
    if srv is not None:
        msgs = [dict(m) for m in srv.messages if m["t"] >= ctx.started]
        from urllib.parse import urlparse
        u = urlparse(srv.url)          # the address the charger was given (tunnel / public URL in SIM mode)
        data["ocpp"] = {"messages": msgs, "conn": {"cp_id": srv.cp_id if getattr(srv, "cp_id", None) else None,
                                                   "host": u.hostname or srv.public_host,
                                                   "port": u.port or (443 if u.scheme == "wss" else 80 if u.scheme == "ws" else srv.port),
                                                   "path": (u.path or "/ocpp").strip("/"),
                                                   "connected": bool(srv.connected) or None}}
    rms = ctx.drv("rms") if ctx.has("rms") else None
    if rms is not None:
        data["rms"] = {"packets": [p for p in rms.packets if p["t"] >= ctx.started], "client_id": rms.client_id,
                       "subscribed": bool(s.get("rms_subscribed")), "online": bool(s.get("rms_online"))}
    return data


def _end_links(ctx: Any) -> dict[str, Any]:
    """The link states once every interface had time to connect (they come up one after another:
    BLE, then Wi-Fi / OCPP, then RMS): BLE flags read now, OCPP proved by an answered TriggerMessage
    (Heartbeat), and a fresh RMS status (trig.stat)."""
    end: dict[str, Any] = {"t": ctx.now(), "ble": {}}
    for item in ("wifi_status", "gsm_status", "ocpp_status", "rms_online"):
        if item != _other_link(ctx):
            end["ble"][item] = _try_read(ctx, item)
    alive = None
    if ctx.has("csms"):
        srv = ctx.drv("csms").server
        alive = False
        if srv is not None and srv.connected:
            try:
                srv.send("TriggerMessage", {"requestedMessage": "Heartbeat"}, timeout_s=10.0)
                alive = True
            except Exception:
                ins = [m["t"] for m in srv.messages if m.get("dir") == "in"]
                recent = bool(ins) and ctx.now() - max(ins) <= 60.0 and srv.connected
                alive = recent
                if recent:
                    ctx.note("OCPP: the end-of-test TriggerMessage(Heartbeat) got no answer within 10 s, but the "
                             f"charger sent OCPP traffic {ctx.now() - max(ins):.0f} s before and is still connected: "
                             "counted as connected")
    end["ocpp_alive"] = alive
    s = _sync(ctx)
    if ctx.has("rms") and s.get("rms_subscribed"):
        t0 = ctx.now()
        _request(ctx.drv("rms"), "trig.stat")
        reply_s = float(syncmod.load_map().get("session", {}).get("rms_reply_s", 15))
        end["rms_status"] = ctx.drv("rms").wait_packet("status", t0, reply_s) is not None
    return end


@step("sync.compare")
def sync_compare(ctx: Any) -> None:
    """sync.compare: compare BLE, OCPP and RMS (config/sync_map.json), write sync.json, and record
    every mismatch, gap and communication failure with its cause and rectification.
    Sets sync_mismatches, sync_missing, sync_comm_failures, sync_config_errors."""
    ctx.vars["_sync_on"] = False
    _sync(ctx)["end"] = _end_links(ctx)
    data = _assemble(ctx)
    res = syncmod.build(data)
    res["test"] = ctx.test.id
    res["certs"] = _sync(ctx).get("certs") or []
    if ctx.run.run_dir:
        atomic_write_text(ctx.run.run_dir / "sync.json", json.dumps(res, indent=1, default=str))
    c = res["counts"]
    ctx.vars.update(sync_mismatches=c["mismatch"], sync_missing=c["missing"], sync_comm_failures=c["comm"],
                    sync_config_errors=c["config"],
                    sync_setup_problems=[p["nature"] for p in res["problems"] if p["kind"] == "setup"])
    for p in res["problems"]:
        ctx.observe(p["nature"], p["cause"], p["fix"])
    ctx.log(f"cross-interface comparison: {c['match']} of {c['rows']} rows match; {c['mismatch']} mismatch(es), "
            f"{c['missing']} gap(s), {c['comm']} communication failure(s), {c['config']} configuration error(s)"
            + (f", {c['setup']} test setup problem(s): not judged" if c.get("setup") else ""))
